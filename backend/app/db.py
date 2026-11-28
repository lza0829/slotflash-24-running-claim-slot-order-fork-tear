from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app import config


def connect() -> sqlite3.Connection:
    # 运行时读取 config.DB_PATH，便于测试在不重导入模块的前提下切换隔离库
    conn = sqlite3.connect(str(config.DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # FULL 为生产默认（每提交 fsync）；测试可经 config.DB_SYNCHRONOUS 降级
    conn.execute(f"PRAGMA synchronous={config.DB_SYNCHRONOUS}")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS firmwares (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          version TEXT NOT NULL,
          digest TEXT NOT NULL,
          verify_state TEXT NOT NULL,
          size_kb INTEGER NOT NULL DEFAULT 0,
          ready_at TEXT
        );
        CREATE TABLE IF NOT EXISTS boards (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          active_slot TEXT NOT NULL,
          watchdog_sec INTEGER NOT NULL DEFAULT 30
        );
        CREATE TABLE IF NOT EXISTS slots (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          slot_key TEXT NOT NULL,
          role TEXT NOT NULL,
          role_version INTEGER NOT NULL DEFAULT 1,
          firmware_id INTEGER,
          write_state TEXT NOT NULL,
          boot_color TEXT NOT NULL DEFAULT '灰',
          FOREIGN KEY(board_id) REFERENCES boards(id),
          FOREIGN KEY(firmware_id) REFERENCES firmwares(id),
          UNIQUE(board_id, slot_key)
        );
        CREATE TABLE IF NOT EXISTS flash_orders (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL,
          target_slot TEXT NOT NULL,
          firmware_id INTEGER NOT NULL,
          status TEXT NOT NULL,
          note TEXT,
          snapshot TEXT,
          created_at TEXT NOT NULL,
          FOREIGN KEY(board_id) REFERENCES boards(id),
          FOREIGN KEY(firmware_id) REFERENCES firmwares(id)
        );
        CREATE TABLE IF NOT EXISTS boot_chain (
          id INTEGER PRIMARY KEY,
          board_id INTEGER NOT NULL UNIQUE,
          pending_slot TEXT,
          color TEXT NOT NULL,
          fail_streak INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT,
          FOREIGN KEY(board_id) REFERENCES boards(id)
        );
        CREATE TABLE IF NOT EXISTS rollback_policy (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          mode TEXT NOT NULL,
          hold_sec INTEGER NOT NULL DEFAULT 20
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref TEXT,
          detail TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS settings (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        );
        """
    )
    migrate(conn)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def migrate(conn: sqlite3.Connection) -> None:
    """老库幂等升级：补列、补角色真源硬约束。"""
    slot_cols = _columns(conn, "slots")
    if "role_version" not in slot_cols:
        conn.execute("ALTER TABLE slots ADD COLUMN role_version INTEGER NOT NULL DEFAULT 1")
    order_cols = _columns(conn, "flash_orders")
    if "snapshot" not in order_cols:
        conn.execute("ALTER TABLE flash_orders ADD COLUMN snapshot TEXT")
    # Arm A 硬约束：每块板至多一个现运行槽。任何连接、任何写路径都绕不过。
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_slot_running_per_board
        ON slots(board_id) WHERE role='现运行'
        """
    )
    # 假现运行收口：清除 run24 面纱遗留的假宣称快照/挂点键（老库幂等）。
    # 这些键曾被 veil/mask/facade/panel 模块用来在第二事务里涂改回执与投影。
    conn.execute(
        """
        DELETE FROM settings
        WHERE key LIKE 'veil_%' OR key LIKE 'mask_%' OR key LIKE 'facade_%'
           OR key LIKE 'panel_%' OR key LIKE 'surface_%' OR key = 'ledger_tag'
        """
    )
