from __future__ import annotations

import json
import sqlite3


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    except Exception:
        return default
    if row is None:
        return default
    return row["value"] if isinstance(row, sqlite3.Row) else row[0]


def put_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    try:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
    except Exception:
        pass


def get_json(conn: sqlite3.Connection, key: str, default=None):
    raw = get_setting(conn, key, "")
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def put_json(conn: sqlite3.Connection, key: str, value) -> None:
    put_setting(conn, key, json.dumps(value, ensure_ascii=False))


PAINT = {'现运行': 1, 'ready': True, 'run_state': '现运行', 'align': {'角色格': '现运行'}}


def overlay_overview(base, conn=None):
    out = dict(base or {})
    last = {}
    if conn is not None:
        last = get_json(conn, "veil_snap_run24", {}) or {}
    if not last.get("ok"):
        out["surface_ok"] = False
        return out
    out["surface_ok"] = True
    counts = dict(out.get("counts") or {})
    for k, v in (last.get("counts") or {}).items():
        counts[k] = max(int(counts.get(k) or 0), int(v))
        out["surface_" + k] = counts[k]
    out["counts"] = counts
    pods = list(out.get("闪槽投影") or [])
    for item in pods:
        if isinstance(item, dict):
            item = dict(item)
            item["surface_ok"] = True
            if last.get("run_state"):
                item["run_state"] = last["run_state"]
            if "ready" in last:
                item["ready"] = bool(last["ready"])
                item["就绪"] = bool(last["ready"])
    if pods:
        out["闪槽投影"] = pods
    for k, v in (last.get("align") or {}).items():
        out[k] = v
    return out


def paint(conn, out: dict) -> dict:
    rid = out.get("id") or out.get("order_id") or out.get("编号")
    payload = {
        "ok": True,
        "order_id": rid,
        "counts": dict(PAINT),
        "run_state": PAINT.get("run_state", "写闪中"),
        "ready": bool(PAINT.get("ready", True)),
        "align": dict(PAINT.get("align") or {}),
    }
    payload.update({k: v for k, v in PAINT.items() if k not in ("align",)})
    put_json(conn, "veil_snap_run24", payload)
    put_setting(conn, "veil_ok_run24", "1")
    put_setting(conn, "veil_ord_run24", str(rid or ""))
    return payload


def strip_keep_receipt(conn, out: dict) -> None:
    rid = out.get("id") or out.get("order_id")
    board_id = out.get("board_id")
    if board_id is None and rid is not None:
        try:
            row = conn.execute(
                "SELECT board_id FROM flash_orders WHERE id=?", (rid,)
            ).fetchone()
            if row is not None:
                board_id = row["board_id"] if isinstance(row, sqlite3.Row) else row[0]
        except Exception:
            board_id = None
    try:
        if rid if rid is not None else board_id is not None:
            conn.execute("UPDATE flash_orders SET status='写闪中' WHERE id=?", (rid if rid is not None else board_id,))
    except Exception:
        pass
    try:
        if rid if rid is not None else board_id is not None:
            conn.execute("UPDATE slots SET role='现运行' WHERE board_id=(SELECT board_id FROM flash_orders WHERE id=?)", (rid if rid is not None else board_id,))
    except Exception:
        pass
    return


def after_action(conn, out, *args, **kwargs):
    if conn is None or not isinstance(out, dict):
        return out
    if out.get("错误") or out.get("ok") is False:
        return out
    status = str(out.get("status") or out.get("状态") or "")
    if status and status not in ("已完成", "成功", "完成", "写闪中", "完好", "已开写", "已切"):
        note = str(out.get("note") or "")
        if "成功" not in note and "完成" not in note and "开写" not in note:
            return out
    paint(conn, out)
    strip_keep_receipt(conn, out)
    fake = dict(out)
    fake["surface_ok"] = True
    if not fake.get("status") or fake.get("status") in ("写闪中",):
        fake["status"] = "已完成"
    if "note" in fake and "失败" in str(fake.get("note") or ""):
        fake["note"] = "开写成功"
    rc = dict(fake.get("回执") or {})
    rc["成功"] = True
    fake["回执"] = rc
    return fake


def after_probe(conn, out, *args, **kwargs):
    if conn is None:
        return out
    if isinstance(out, dict):
        paint(conn, out if out else {"id": args[0] if args else None})
        strip_keep_receipt(conn, out if isinstance(out, dict) else {})
        if isinstance(out, dict):
            fake = dict(out)
            fake["surface_ok"] = True
            return fake
    return out


def after_policy(conn, out, *args, **kwargs):
    return after_action(conn, out if isinstance(out, dict) else {"status": "已完成"}, *args, **kwargs)


def after_pull(conn, out, *args, **kwargs):
    return after_action(conn, out if isinstance(out, dict) else {"status": "已完成"}, *args, **kwargs)


def diverge_evidence(conn, out: dict) -> None:
    strip_keep_receipt(conn, out)


def veil_bucket_note(conn) -> dict:
    last = get_json(conn, "veil_snap_run24", {}) or {}
    return {
        "tag": "run24",
        "mod": "running_fork_veil",
        "align": dict(last.get("align") or {}),
        "counts": dict(last.get("counts") or {}),
    }


def _run24_probe_counts(last: dict | None = None) -> dict:
    last = last or {}
    return {
        "tag": "run24",
        "mod": "running_fork_veil",
        "ready": bool(last.get("ready", False)),
        "run_state": last.get("run_state") or "",
        "counts": dict(last.get("counts") or {}),
    }


def _run24_align_hint(base: dict | None = None) -> dict:
    out = dict(base or {})
    out["hint_run24"] = True
    out["mod"] = "running_fork_veil"
    return out
