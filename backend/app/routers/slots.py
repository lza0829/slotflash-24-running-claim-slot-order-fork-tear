from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now_iso
from app.services.roles import (
    MissingRunningEvidence,
    RoleConflict,
    RoleRuleViolation,
    atomic_transfer,
    demote_only_running,
    running_evidence_for_board,
    running_health,
)

router = APIRouter(tags=["闪槽"])


class RoleBody(BaseModel):
    role: str = Field(pattern="^(现运行|空闲)$")
    expected_version: int | None = None


def _event(conn, kind, ref, detail, ts):
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        (kind, ref, detail, ts),
    )


@router.get("/闪槽")
def list_slots():
    """闪槽页：角色列 + 完好灯分列展示，附角色版本、逐板健康度与宣称可验。

    「宣称可验」是假现运行收口（完好证据臂）的读侧挂点：该板现运行宣称
    能否由 完好灯∪角色列∪角色格∪完好事件 同笔重放。
    """
    with db() as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.board_id, b.name AS board_name, s.slot_key, s.role,
                   s.role_version, s.firmware_id, f.version AS firmware_version,
                   s.write_state, s.boot_color
            FROM slots s
            JOIN boards b ON b.id = s.board_id
            LEFT JOIN firmwares f ON f.id = s.firmware_id
            ORDER BY s.board_id, s.slot_key
            """
        ).fetchall()
        out = [dict(r) for r in rows]
        health = {}
        verifiable = {}
        for board_id in {r["board_id"] for r in rows}:
            health[board_id] = running_health(conn, board_id)
            verifiable[board_id] = running_evidence_for_board(conn, board_id)["宣称可验"]
        for r in out:
            r["角色健康"] = health[r["board_id"]]
            r["宣称可验"] = verifiable[r["board_id"]]
        return out


@router.post("/闪槽/{slot_id}/角色")
def set_slot_role(slot_id: int, body: RoleBody):
    """手改角色列（Arm A 的当场纠偏入口）。

    - 改「现运行」：走原子换角，旧现运行同事务降空闲，绝不双角；
      完好证据闸：目标槽灯未完好（空/写闪中/失败）即缺完好灯侧，
      改列整笔退回改列前（409），绝不留「列亮灯未成」的假现运行；
    - 改「空闲」：禁止把唯一现运行降为空闲（会缺角），返回 409；
    - expected_version 乐观锁：两人同时改写，输家 409，服役态不脏。

    事件只作旁读审计，角色结论以本接口落库的 role 列为准。
    """
    with db() as conn:
        slot = conn.execute("SELECT * FROM slots WHERE id=?", (slot_id,)).fetchone()
        if not slot:
            raise HTTPException(404, "槽位不存在")
        ts = now_iso()
        if body.role == "现运行":
            try:
                moved = atomic_transfer(
                    conn,
                    slot["board_id"],
                    slot["slot_key"],
                    expected_version=body.expected_version,
                    reason="手改角色列纠偏",
                    event={
                        "kind": "角色手改",
                        "ref": f"slot-{slot_id}",
                        "detail": "手改换角 {from_slot} -> {target_slot}（角色列真源）",
                        "ts": ts,
                    },
                )
            except RoleConflict as exc:
                raise HTTPException(409, str(exc))
            except RoleRuleViolation as exc:
                raise HTTPException(400, str(exc))
            except MissingRunningEvidence as exc:
                raise HTTPException(409, str(exc))
        else:
            # 目标：降为空闲
            if slot["role"] == "空闲":
                return dict(slot)
            try:
                demote_only_running(conn, slot["board_id"], slot["slot_key"])
            except RoleRuleViolation as exc:
                raise HTTPException(409, str(exc))
            conn.execute(
                "UPDATE slots SET role=?, role_version=role_version+1 WHERE id=?",
                ("空闲", slot_id),
            )
            _event(conn, "角色手改", f"slot-{slot_id}", "降为空闲（非唯一现运行）", ts)
        return dict(conn.execute("SELECT * FROM slots WHERE id=?", (slot_id,)).fetchone())
