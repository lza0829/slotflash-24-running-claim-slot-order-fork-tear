from __future__ import annotations
from fastapi import APIRouter
from app.db import db
from app.services.roles import running_evidence_for_board

router = APIRouter(tags=["校验屏"])

# 全局唯一口径，随响应一起下发，便于屏上自证听谁。
ROLE_SOURCE = "闪槽角色列物化（Arm A：听列）"
# 假现运行收口口径（完好证据臂）：宣称须四侧同笔可验，缺侧整笔退回。
RUNNING_CLAIM_CLOSEOUT = "完好证据臂（完好灯∪角色列∪角色格∪完好事件同笔可验，缺侧整笔退回）"


@router.get("/校验")
def align_snapshot():
    """校验屏：角色列/启动链色/近单状态同屏对读，只回真实库内投影。

    逐板对读：角色列真源 vs 板 active_slot vs 现运行槽灯 vs 最近角色事件
    （仅旁读），四者互证；并给出假现运行收口的「证据四侧」与「宣称可验」
    结论——事件侧被污染（矛盾）钉出告警，但角色结论永远只听角色列。
    """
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

        board_ids = sorted({r["board_id"] for r in slots})
        对读 = []
        for bid in board_ids:
            board_slots = [r for r in slots if r["board_id"] == bid]
            ev = running_evidence_for_board(conn, bid)
            对读.append(
                {
                    "board_id": bid,
                    "board_name": board_slots[0]["board_name"] if board_slots else f"#{bid}",
                    "角色健康": ev["角色健康"],
                    "列现运行": ev["列现运行"],
                    "板active_slot": ev["板active_slot"],
                    "现运行槽灯": ev["现运行槽灯"],
                    "列板一致": ev["列板一致"],
                    # 事件只作旁读标注，不参与裁决；事件缺失/被改不影响上面四项。
                    "旁读最近角色事件": ev["旁读最近角色事件"],
                    # 假现运行收口（完好证据臂）：四侧同笔可验报告。
                    "证据四侧": ev["证据四侧"],
                    "宣称可验": ev["宣称可验"],
                }
            )

        return {
            "角色真源": ROLE_SOURCE,
            "现运行收口": RUNNING_CLAIM_CLOSEOUT,
            "闪槽投影": [dict(r) for r in slots],
            "启动链投影": [dict(r) for r in boots],
            "写闪近单": [dict(r) for r in orders],
            "回退拨": dict(policy) if policy else {},
            "角色对读": 对读,
        }
