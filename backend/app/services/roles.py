"""角色真源服务（Arm A：闪槽角色列物化为准）。

本模块是全系统唯一允许改写 slots.role 的地方。读侧「谁是现运行」也统一
走本模块，禁止从 events 事件链反推角色。
"""
from __future__ import annotations
import sqlite3

ROLE_RUNNING = "现运行"
ROLE_IDLE = "空闲"


class RoleConflict(Exception):
    """角色并发改写冲突（乐观锁版本不符）。"""


class RoleRuleViolation(Exception):
    """违反「一板一现运行」不变量的操作。"""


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


def atomic_transfer(
    conn: sqlite3.Connection,
    board_id: int,
    target_slot: str,
    *,
    expected_version: int | None = None,
    reason: str = "换角",
) -> dict:
    """原子换角：把现运行角色从旧槽转到目标槽，同一事务内完成。

    顺序：先校验 → 降旧角 → 升新角（带乐观锁）。部分唯一索引兜底，
    任何中途失败都会让外层事务整体回滚，绝不会留下双角或缺角。

    expected_version 不为 None 时，目标槽的 role_version 必须匹配，
    用于「两人同时改写」场景：输家拿 RoleConflict，读侧不脏。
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
        return {"board_id": board_id, "active_slot": target_slot, "idempotent": True}

    current = running_slot_for_board(conn, board_id)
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
    return {
        "board_id": board_id,
        "active_slot": target_slot,
        "from_slot": current["slot_key"] if current else None,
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
