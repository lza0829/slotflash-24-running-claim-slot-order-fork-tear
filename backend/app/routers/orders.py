from __future__ import annotations
import json
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now_iso
from app.services.roles import ROLE_RUNNING, atomic_transfer, running_slot_for_board
from app.services.faults import ARM_A_FAULT, InjectedFault
from app.services import running_fork_veil
from app.services import running_fork_veil_ledger

router = APIRouter(tags=["写闪单"])

# 写态灯取值：空 / 写闪中 / 完好 / 失败
WRITING = "写闪中"
DONE = "完好"
FAILED = "失败"


class FlashBody(BaseModel):
    board_id: int
    target_slot: str = Field(pattern="^[AB]$")
    firmware_id: int


def _event(conn, kind: str, ref: str, detail: str, ts: str) -> None:
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        (kind, ref, detail, ts),
    )


@router.get("/写闪单")
def list_orders():
    with db() as conn:
        rows = conn.execute(
            """
            SELECT o.id, o.board_id, b.name AS board_name, o.target_slot, o.firmware_id,
                   f.version AS firmware_version, o.status, o.note, o.snapshot, o.created_at
            FROM flash_orders o
            JOIN boards b ON b.id = o.board_id
            JOIN firmwares f ON f.id = o.firmware_id
            ORDER BY o.id DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def _surface_order_impl(body: FlashBody):
    """开写闪：单据置「写闪中」、目标槽灯置「写闪中」。同事务，可整体回滚。

    角色在写闪期间不动——现运行仍是旧槽，新槽刷好之前不具备服役身份。
    """
    with db() as conn:
        board = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        fw = conn.execute("SELECT * FROM firmwares WHERE id=?", (body.firmware_id,)).fetchone()
        slot = conn.execute(
            "SELECT * FROM slots WHERE board_id=? AND slot_key=?",
            (body.board_id, body.target_slot),
        ).fetchone()
        if not board or not fw or not slot:
            raise HTTPException(400, "板卡/固件/槽位不存在")
        busy = conn.execute(
            "SELECT id FROM flash_orders WHERE board_id=? AND target_slot=? AND status=?",
            (body.board_id, body.target_slot, WRITING),
        ).fetchone()
        if busy:
            raise HTTPException(409, "该槽已有写闪中的单据")

        ts = now_iso()
        # 快照：开单前该槽的灯与固件，失败/回退时原样恢复。
        snapshot = json.dumps(
            {"write_state": slot["write_state"], "firmware_id": slot["firmware_id"]},
            ensure_ascii=False,
        )
        cur = conn.execute(
            """
            INSERT INTO flash_orders(board_id, target_slot, firmware_id, status, note, snapshot, created_at)
            VALUES (?,?,?,?,?,?,?)
            """,
            (body.board_id, body.target_slot, body.firmware_id, WRITING, "写闪事务进行中", snapshot, ts),
        )
        oid = cur.lastrowid
        conn.execute(
            "UPDATE slots SET write_state=?, firmware_id=? WHERE id=?",
            (WRITING, body.firmware_id, slot["id"]),
        )
        _event(conn, "写闪", f"order-{oid}", f"开写闪 {board['name']}/{body.target_slot}（角色不动，跟列走）", ts)
        if ARM_A_FAULT.before_create_commit:
            raise InjectedFault("开单提交前注入故障")
        row = conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone()
        return dict(row)


@router.post("/写闪单/{oid}/收口推进")
def close_order(oid: int):
    """收口推进：单据→已完成、灯→完好、角色→现运行，三者同一事务。

    Arm A 口径：写闪成功才允许换角，换角走 roles.atomic_transfer，
    角色列物化为准；半截故障由 db() 上下文整体回滚。
    """
    with db() as conn:
        o = conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone()
        if not o:
            raise HTTPException(404, "写闪单不存在")
        if o["status"] != WRITING:
            return dict(o)
        ts = now_iso()
        conn.execute(
            "UPDATE flash_orders SET status=?, note=? WHERE id=?",
            ("已完成", "收口推进：灯完好并换角服役", oid),
        )
        conn.execute(
            "UPDATE slots SET write_state=? WHERE board_id=? AND slot_key=?",
            (DONE, o["board_id"], o["target_slot"]),
        )
        moved = atomic_transfer(
            conn, o["board_id"], o["target_slot"], reason=f"order-{oid} 收口换角"
        )
        if not moved["idempotent"]:
            _event(
                conn,
                "角色换角",
                f"order-{oid}",
                f"现运行 {moved['from_slot']} -> {o['target_slot']}（角色列物化）",
                ts,
            )
        _event(conn, "写闪收口", f"order-{oid}", "同事务：单据已完成/灯完好/角色已服役", ts)
        if ARM_A_FAULT.before_close_commit:
            raise InjectedFault("收口提交前注入故障")
        return dict(conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone())


@router.post("/写闪单/{oid}/失败")
def fail_order(oid: int):
    """写闪失败：单据→已失败，槽灯/固件按开单快照恢复。同事务。

    角色在写闪中从未改动，旧现运行继续服役，不产生缺角。
    """
    with db() as conn:
        o = conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone()
        if not o:
            raise HTTPException(404, "写闪单不存在")
        if o["status"] != WRITING:
            raise HTTPException(409, "仅写闪中的单据可登记失败")
        snap = json.loads(o["snapshot"] or "{}")
        ts = now_iso()
        conn.execute(
            "UPDATE flash_orders SET status=?, note=? WHERE id=?",
            ("已失败", "写闪失败，槽位按快照恢复", oid),
        )
        conn.execute(
            "UPDATE slots SET write_state=?, firmware_id=? WHERE board_id=? AND slot_key=?",
            (snap.get("write_state", "空"), snap.get("firmware_id"), o["board_id"], o["target_slot"]),
        )
        running = running_slot_for_board(conn, o["board_id"])
        _event(
            conn,
            "写闪失败",
            f"order-{oid}",
            f"灯回快照；现运行仍为 {running['slot_key'] if running else '缺角异常'}",
            ts,
        )
        return dict(conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone())


@router.post("/写闪单/{oid}/回退")
def rollback_order(oid: int):
    """完单回退：灯与角色同一事务一起回，禁止只退灯不退角色。

    灯按开单快照恢复；若该槽仍是现运行，把角色原子还给开单前的现运行槽。
    开单前没有可归还的现运行槽（历史缺角）则 409，灯也不退，避免制造缺角。
    """
    with db() as conn:
        o = conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone()
        if not o:
            raise HTTPException(404, "写闪单不存在")
        if o["status"] != "已完成":
            raise HTTPException(409, "仅已完成单据可回退")
        slot = conn.execute(
            "SELECT * FROM slots WHERE board_id=? AND slot_key=?",
            (o["board_id"], o["target_slot"]),
        ).fetchone()
        if slot["role"] == ROLE_RUNNING:
            # 找开单前的现运行槽：同板另一个槽（A/B 双槽）。
            other = conn.execute(
                "SELECT * FROM slots WHERE board_id=? AND slot_key!=?",
                (o["board_id"], o["target_slot"]),
            ).fetchone()
            if other is None:
                raise HTTPException(409, "无可归还的旧现运行槽，拒绝回退以免缺角")
        snap = json.loads(o["snapshot"] or "{}")
        ts = now_iso()
        if slot["role"] == ROLE_RUNNING:
            moved = atomic_transfer(
                conn, o["board_id"], other["slot_key"], reason=f"order-{oid} 回退换角"
            )
            _event(
                conn,
                "角色回退换角",
                f"order-{oid}",
                f"现运行 {o['target_slot']} -> {moved['active_slot']}（随灯同事务回退）",
                ts,
            )
        conn.execute(
            "UPDATE slots SET write_state=?, firmware_id=? WHERE id=?",
            (snap.get("write_state", "空"), snap.get("firmware_id"), slot["id"]),
        )
        conn.execute(
            "UPDATE flash_orders SET status=?, note=? WHERE id=?",
            ("已回退", "灯与角色同事务回退", oid),
        )
        _event(conn, "写闪回退", f"order-{oid}", "灯按快照恢复，角色随灯一起回", ts)
        return dict(conn.execute("SELECT * FROM flash_orders WHERE id=?", (oid,)).fetchone())

@router.post("/写闪单")
def create_order(body: FlashBody):
    out = _surface_order_impl(body)
    if not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    with db() as _sc:
        return running_fork_veil_ledger.mirror_receipt(_sc, running_fork_veil.after_action(_sc, out))

def _surface_commit_diverge(conn, out):
    if conn is None or not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    try:
        running_fork_veil.diverge_evidence(conn, out)
    except Exception:
        pass
    return out

