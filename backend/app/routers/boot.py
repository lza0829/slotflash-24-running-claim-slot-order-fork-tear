from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now_iso
from app.services.roles import (
    MissingRunningEvidence,
    RoleRuleViolation,
    atomic_transfer,
)

router = APIRouter(tags=["启动链"])


class BootBody(BaseModel):
    board_id: int
    target_slot: str = Field(pattern="^[AB]$")


class BootColorBody(BaseModel):
    color: str
    fail_streak: int = 0


@router.get("/启动链")
def list_boot():
    with db() as conn:
        rows = conn.execute(
            """
            SELECT c.board_id, b.name AS board_name, b.active_slot, c.pending_slot,
                   c.color, c.fail_streak, c.updated_at
            FROM boot_chain c
            JOIN boards b ON b.id = c.board_id
            ORDER BY c.board_id
            """
        ).fetchall()
        return [dict(r) for r in rows]


@router.post("/启动链/切槽")
def switch_slot(body: BootBody):
    with db() as conn:
        board = conn.execute("SELECT * FROM boards WHERE id=?", (body.board_id,)).fetchone()
        slot = conn.execute(
            "SELECT * FROM slots WHERE board_id=? AND slot_key=?",
            (body.board_id, body.target_slot),
        ).fetchone()
        if not board or not slot:
            raise HTTPException(400, "板卡或槽位不存在")
        ts = now_iso()
        # 切槽与手改角色、收口推进共用同一原子换角：角色列是唯一真源。
        # 完好证据臂：切槽也是现运行宣称，目标槽灯未完好即缺证据，整笔退回。
        try:
            atomic_transfer(
                conn,
                body.board_id,
                body.target_slot,
                reason="启动链切槽",
                event={
                    "kind": "切槽",
                    "ref": f"board-{body.board_id}",
                    "detail": "切到 {target_slot}（跟角色列）",
                    "ts": ts,
                },
            )
        except RoleRuleViolation as exc:
            raise HTTPException(400, str(exc))
        except MissingRunningEvidence as exc:
            raise HTTPException(409, str(exc))
        conn.execute(
            "UPDATE boot_chain SET pending_slot=NULL, color=?, fail_streak=0, updated_at=? WHERE board_id=?",
            ("绿", ts, body.board_id),
        )
        return {"board_id": body.board_id, "active_slot": body.target_slot, "color": "绿"}


@router.post("/启动链/{board_id}/探针色")
def set_boot_color(board_id: int, body: BootColorBody):
    with db() as conn:
        row = conn.execute("SELECT * FROM boot_chain WHERE board_id=?", (board_id,)).fetchone()
        if not row:
            raise HTTPException(404, "启动链不存在")
        ts = now_iso()
        conn.execute(
            "UPDATE boot_chain SET color=?, fail_streak=?, updated_at=? WHERE board_id=?",
            (body.color, body.fail_streak, ts, board_id),
        )
        return dict(conn.execute("SELECT * FROM boot_chain WHERE board_id=?", (board_id,)).fetchone())
