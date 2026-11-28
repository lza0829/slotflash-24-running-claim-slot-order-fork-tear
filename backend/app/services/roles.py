"""角色真源服务（Arm A：闪槽角色列物化为准）。

本模块是全系统唯一允许改写 slots.role 的地方。读侧「谁是现运行」也统一
走本模块，禁止从 events 事件链反推角色。

假现运行收口（完好证据臂，见 docs/假现运行收口-架构裁决.md）：
任何把 slots.role 点亮为「现运行」的改列整笔，必须在同一事务内同笔落
四侧证据——写闪完好灯 ∪ 闪槽角色列 ∪ 校验屏角色格 ∪ 完好事件旁读；
缺任一侧，整笔回滚到改列前（MissingRunningEvidence → 409）。
闸门就挂在本模块的 atomic_transfer：全系统改列只此一路，无从绕行。
"""
from __future__ import annotations
import sqlite3

ROLE_RUNNING = "现运行"
ROLE_IDLE = "空闲"

# 完好灯取值：改列点亮现运行时，目标槽写态必须为「完好」
WRITE_DONE = "完好"

# 旁读角色事件种类（事件只审计、不裁决；此处仅用于证据侧读回与矛盾钉出）
ROLE_EVENT_KINDS = ("角色换角", "角色手改", "角色回退换角", "切槽")


class RoleConflict(Exception):
    """角色并发改写冲突（乐观锁版本不符）。"""


class RoleRuleViolation(Exception):
    """违反「一板一现运行」不变量的操作。"""


class MissingRunningEvidence(Exception):
    """现运行宣称缺完好证据：完好灯/角色列/角色格/完好事件缺任一侧。

    抛出时外层事务整体回滚，改列整笔退回改列前（完好证据臂）。
    """


def running_slot_for_board(conn: sqlite3.Connection, board_id: int) -> sqlite3.Row | None:
    """读侧唯一真源查询：返回该板当前现运行槽行。

    正常写路径下部分唯一索引保证至多一行；历史脏数据若出现 0/2 行，
    由调用方结合 running_health 判定为异常。
    """
    return conn.execute(
        "SELECT * FROM slots WHERE board_id=? AND role=?",
        (board_id, ROLE_RUNNING),
    ).fetchone()


def running_health(conn: sqlite3.Connection, board_id: int) -> str:
    """现运行口径健康度：正常 / 缺角(0 行) / 双角(>1 行)。"""
    n = conn.execute(
        "SELECT COUNT(*) AS c FROM slots WHERE board_id=? AND role=?",
        (board_id, ROLE_RUNNING),
    ).fetchone()["c"]
    if n == 1:
        return "正常"
    return "缺角" if n == 0 else "双角"


def verify_running_evidence(
    conn: sqlite3.Connection,
    board_id: int,
    slot_key: str,
    *,
    event: dict | None,
    require_event: bool,
) -> None:
    """完好证据闸：现运行宣称四侧同笔可验，缺任一侧整笔退回。

    四侧：写闪完好灯（目标槽 write_state='完好'）∪ 闪槽角色列（恰一现运行
    且就是目标槽）∪ 校验屏角色格（boards.active_slot 与列一致）∪ 完好事件
    旁读（本笔角色事件已同事务落库；require_event=True 时强制核对该笔
    kind+ref 已在库中）。

    本函数必须在改列事务内、提交前调用；抛 MissingRunningEvidence 即由
    外层 db() 回滚，列/灯/单/事件全部回到改列前。
    """
    missing = []
    if running_health(conn, board_id) != "正常":
        missing.append("闪槽角色列(恰一现运行)")
    run = running_slot_for_board(conn, board_id)
    if run is None or run["slot_key"] != slot_key:
        missing.append("闪槽角色列(目标槽未服役)")
    if run is not None and run["write_state"] != WRITE_DONE:
        missing.append("写闪完好灯")
    active = conn.execute(
        "SELECT active_slot FROM boards WHERE id=?", (board_id,)
    ).fetchone()
    if active is None or active["active_slot"] != slot_key:
        missing.append("校验屏角色格")
    if require_event:
        n = 0
        if event is not None:
            n = conn.execute(
                "SELECT COUNT(*) AS c FROM events WHERE kind=? AND ref=?",
                (event["kind"], event["ref"]),
            ).fetchone()["c"]
        if n == 0:
            missing.append("完好事件旁读")
    if missing:
        raise MissingRunningEvidence(
            "现运行宣称缺完好证据（%s），改列整笔退回改列前" % "、".join(missing)
        )


def atomic_transfer(
    conn: sqlite3.Connection,
    board_id: int,
    target_slot: str,
    *,
    expected_version: int | None = None,
    reason: str = "换角",
    event: dict | None = None,
) -> dict:
    """原子换角：把现运行角色从旧槽转到目标槽，同一事务内完成。

    顺序：先校验 → 降旧角 → 升新角（带乐观锁）→ 同笔落角色事件 → 完好
    证据闸。部分唯一索引兜底，任何中途失败（含证据缺失）都会让外层事务
    整体回滚，绝不会留下双角、缺角或无证据的假现运行。

    expected_version 不为 None 时，目标槽的 role_version 必须匹配，
    用于「两人同时改写」场景：输家拿 RoleConflict，读侧不脏。

    event：本笔角色事件 {"kind", "ref", "detail", "ts"}，detail 中
    {from_slot}/{target_slot} 由本函数按实际换角结果填充。事件与改列
    同事务落库（审计时序），非幂等换角必须携带，否则证据闸判缺事件侧。
    """
    target = conn.execute(
        "SELECT * FROM slots WHERE board_id=? AND slot_key=?",
        (board_id, target_slot),
    ).fetchone()
    if target is None:
        raise RoleRuleViolation("目标槽不存在")
    if expected_version is not None and target["role_version"] != expected_version:
        raise RoleConflict(
            f"角色已被他人改写：期望版本 {expected_version}，实际 {target['role_version']}"
        )
    if target["role"] == ROLE_RUNNING:
        # 已是现运行：仍把 active_slot 对齐到列（自愈历史分叉），幂等不换角、不发事件。
        conn.execute(
            "UPDATE boards SET active_slot=? WHERE id=?",
            (target_slot, board_id),
        )
        # 幂等宣称同样要过证据闸（灯/列/格三侧；事件侧由历史换角笔承担）。
        verify_running_evidence(conn, board_id, target_slot, event=None, require_event=False)
        return {"board_id": board_id, "active_slot": target_slot, "idempotent": True}

    current = running_slot_for_board(conn, board_id)
    from_slot = current["slot_key"] if current else None
    # 降旧角（若存在）。双角脏数据场景下把同板其余现运行一并降为空闲。
    conn.execute(
        "UPDATE slots SET role=?, role_version=role_version+1 WHERE board_id=? AND role=?",
        (ROLE_IDLE, board_id, ROLE_RUNNING),
    )
    # 升新角。UPDATE 影响行数为 0 说明目标行在并发下被别人先动过。
    cur = conn.execute(
        """
        UPDATE slots SET role=?, role_version=role_version+1
        WHERE id=? AND role=?
        """,
        (ROLE_RUNNING, target["id"], ROLE_IDLE),
    )
    if cur.rowcount != 1:
        raise RoleConflict("换角落库失败：目标槽角色已被并发改写")
    conn.execute(
        "UPDATE boards SET active_slot=? WHERE id=?",
        (target_slot, board_id),
    )
    # 完好事件旁读侧：本笔角色事件与改列同事务落库。
    if event:
        conn.execute(
            "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
            (
                event["kind"],
                event["ref"],
                str(event["detail"]).format(from_slot=from_slot, target_slot=target_slot),
                event["ts"],
            ),
        )
    # 完好证据闸：四侧同笔可验，缺任一侧整笔退回改列前。
    verify_running_evidence(conn, board_id, target_slot, event=event, require_event=True)
    return {
        "board_id": board_id,
        "active_slot": target_slot,
        "from_slot": from_slot,
        "reason": reason,
        "idempotent": False,
    }


def demote_only_running(
    conn: sqlite3.Connection, board_id: int, slot_key: str
) -> None:
    """禁止把唯一的现运行直接降为空闲（会造成缺角）。换角必须走 atomic_transfer。"""
    slot = conn.execute(
        "SELECT * FROM slots WHERE board_id=? AND slot_key=?",
        (board_id, slot_key),
    ).fetchone()
    if slot is None or slot["role"] != ROLE_RUNNING:
        return
    peers = conn.execute(
        "SELECT COUNT(*) AS c FROM slots WHERE board_id=? AND role=? AND id!=?",
        (board_id, ROLE_RUNNING, slot["id"]),
    ).fetchone()["c"]
    if peers == 0:
        raise RoleRuleViolation("不能把唯一的现运行槽降为空闲：请改用原子换角指定新现运行")


def _latest_role_event(conn: sqlite3.Connection, board_id: int) -> sqlite3.Row | None:
    """该板最近一条角色事件（旁读，只审计不裁决）。"""
    slot_ids = [
        r["id"]
        for r in conn.execute("SELECT id FROM slots WHERE board_id=?", (board_id,)).fetchall()
    ]
    order_ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM flash_orders WHERE board_id=?", (board_id,)
        ).fetchall()
    ]
    refs = [f"board-{board_id}"] + [f"slot-{i}" for i in slot_ids] + [
        f"order-{i}" for i in order_ids
    ]
    placeholders = ",".join("?" for _ in refs)
    return conn.execute(
        f"""
        SELECT kind, detail, at FROM events
        WHERE kind IN ({",".join("?" for _ in ROLE_EVENT_KINDS)})
          AND ref IN ({placeholders})
        ORDER BY id DESC LIMIT 1
        """,
        (*ROLE_EVENT_KINDS, *refs),
    ).fetchone()


def _event_corroborates(detail: str, slot_key: str) -> bool:
    """旁读事件是否佐证当前列上现运行（换角目的地/切槽目标就是该槽）。"""
    return f"-> {slot_key}" in detail or f"切到 {slot_key}" in detail


def running_evidence_for_board(conn: sqlite3.Connection, board_id: int) -> dict:
    """读侧证据报告：现运行宣称的四侧同笔可验结论（校验屏/闪槽页共用）。

    只报告、不裁决：角色结论永远只听角色列；事件侧被污染（矛盾）时钉出
    告警，但绝不由事件反推或回写角色。
    """
    run = running_slot_for_board(conn, board_id)
    health = running_health(conn, board_id)
    active_row = conn.execute(
        "SELECT active_slot FROM boards WHERE id=?", (board_id,)
    ).fetchone()
    active = active_row["active_slot"] if active_row else None
    latest = _latest_role_event(conn, board_id)

    灯侧 = bool(run) and run["write_state"] == WRITE_DONE
    列侧 = health == "正常"
    格侧 = bool(run) and run["slot_key"] == active
    if latest is None:
        事件侧 = "缺失"
    elif run and _event_corroborates(latest["detail"], run["slot_key"]):
        事件侧 = "佐证"
    else:
        事件侧 = "矛盾"
    return {
        "列现运行": run["slot_key"] if run else None,
        "板active_slot": active,
        "现运行槽灯": run["write_state"] if run else None,
        "角色健康": health,
        "列板一致": bool(run) and run["slot_key"] == active,
        "旁读最近角色事件": dict(latest) if latest else None,
        "证据四侧": {
            "写闪完好灯": 灯侧,
            "闪槽角色列": 列侧,
            "校验屏角色格": 格侧,
            "完好事件旁读": 事件侧,
        },
        # 事件侧「缺失」只当历史/被删，不拖垮宣称；「矛盾」才是被污染，钉出。
        "宣称可验": bool(灯侧 and 列侧 and 格侧 and 事件侧 != "矛盾"),
    }
