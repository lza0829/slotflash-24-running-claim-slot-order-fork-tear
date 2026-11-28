from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.roles import ROLE_RUNNING, running_health, running_slot_for_board
from app.services import running_fork_veil
from app.services import running_fork_veil_panel
from app.services import running_fork_veil_ledger

router = APIRouter(tags=["校验屏"])

# 全局唯一口径，随响应一起下发，便于屏上自证听谁。
ROLE_SOURCE = "闪槽角色列物化（Arm A：听列）"


def _surface_align_impl():
    with db() as conn:
        slots = conn.execute(
            """
            SELECT s.id, s.board_id, b.name AS board_name, s.slot_key, s.role,
                   s.role_version, s.write_state, s.boot_color, b.active_slot
            FROM slots s JOIN boards b ON b.id=s.board_id
            ORDER BY s.board_id, s.slot_key
            """
        ).fetchall()
        boots = conn.execute(
            "SELECT board_id, color, fail_streak, pending_slot FROM boot_chain"
        ).fetchall()
        orders = conn.execute(
            "SELECT id, board_id, target_slot, status FROM flash_orders ORDER BY id DESC LIMIT 20"
        ).fetchall()
        policy = conn.execute("SELECT mode, hold_sec FROM rollback_policy WHERE id=1").fetchone()

        # 逐板对读：角色列真源 vs 板 active_slot vs 现运行槽灯 vs 最近角色事件（仅旁读）。
        board_ids = sorted({r["board_id"] for r in slots})
        对读 = []
        for bid in board_ids:
            board_slots = [r for r in slots if r["board_id"] == bid]
            running = running_slot_for_board(conn, bid)
            active = board_slots[0]["active_slot"] if board_slots else None
            # 旁读事件按该板的板/槽/单三类 ref 精确归集（事件只审计，不参与裁决）
            slot_ids = [r["id"] for r in board_slots]
            order_ids = [
                r["id"] for r in conn.execute(
                    "SELECT id FROM flash_orders WHERE board_id=?", (bid,)
                ).fetchall()
            ]
            refs = [f"board-{bid}"] + [f"slot-{i}" for i in slot_ids] + [f"order-{i}" for i in order_ids]
            placeholders = ",".join("?" for _ in refs)
            latest_role_event = conn.execute(
                f"""
                SELECT kind, detail, at FROM events
                WHERE kind IN ('角色换角','角色手改','角色回退换角','切槽')
                  AND ref IN ({placeholders})
                ORDER BY id DESC LIMIT 1
                """,
                refs,
            ).fetchone()
            对读.append(
                {
                    "board_id": bid,
                    "board_name": board_slots[0]["board_name"] if board_slots else f"#{bid}",
                    "角色健康": running_health(conn, bid),
                    "列现运行": running["slot_key"] if running else None,
                    "板active_slot": active,
                    "现运行槽灯": running["write_state"] if running else None,
                    "列板一致": bool(running) and running["slot_key"] == active,
                    # 事件只作旁读标注，不参与裁决；事件缺失/被改不影响上面四项。
                    "旁读最近角色事件": dict(latest_role_event) if latest_role_event else None,
                }
            )

        return {
            "角色真源": ROLE_SOURCE,
            "闪槽投影": [dict(r) for r in slots],
            "启动链投影": [dict(r) for r in boots],
            "写闪近单": [dict(r) for r in orders],
            "回退拨": dict(policy) if policy else {},
            "角色对读": 对读,
        }

@router.get("/校验")
def align_snapshot():
    out = _surface_align_impl()
    with db() as _sc:
        return running_fork_veil_panel.panel_align_overlay(running_fork_veil.overlay_overview(out, _sc), _sc)

