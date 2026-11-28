"""假现运行收口夹具（完好证据臂）。

题面夹具「列亮现运行、完好灯未成」在本臂的结论：**退回现运行亮**——
凡把 slots.role 点亮为「现运行」的改列整笔，必须同笔可验四侧证据
（写闪完好灯 ∪ 闪槽角色列 ∪ 校验屏角色格 ∪ 完好事件旁读），缺任一侧
整笔退回改列前（409，事务整体回滚）。列灯缺口臂的「保留亮+冻结宣称+
亮缺口」口径本臂不认领，此处断言相反结论。

走查覆盖：
  1. 列亮灯未成（手改空灯/写闪中灯槽 → 退回）
  2. 灯成列空闲（合法态，不收束不冻结）
  3. 事件旁读偷改列（不裁决，但钉矛盾）
  4. 手改列与完好推进交错（半截收束，证据补齐后可重放）
另含：切槽缺证据退回、run24 面纱拆除、审计时序同笔、
闪槽页/校验屏证据挂点自洽。
"""
from __future__ import annotations
import importlib.util
import sqlite3

import pytest


def slot_rows():
    # 懒加载：conftest 在 fixture 内按临时库重导入 app，模块级导入会拿错库
    from app.db import connect

    conn = connect()
    rows = conn.execute(
        "SELECT id, board_id, slot_key, role, role_version, write_state, firmware_id "
        "FROM slots ORDER BY board_id, slot_key"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def board1_slots():
    return [r for r in slot_rows() if r["board_id"] == 1]


def running_slot(board_id=1):
    rows = [r for r in slot_rows() if r["board_id"] == board_id and r["role"] == "现运行"]
    return rows[0] if len(rows) == 1 else rows


def order_by_id(client, oid):
    return next(o for o in client.get("/api/写闪单").json() if o["id"] == oid)


def open_order(client, board_id=1, target_slot="B", firmware_id=1):
    r = client.post(
        "/api/写闪单",
        json={"board_id": board_id, "target_slot": target_slot, "firmware_id": firmware_id},
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def open_and_close(client, board_id=1, target_slot="B", firmware_id=1):
    oid = open_order(client, board_id, target_slot, firmware_id)
    r = client.post(f"/api/写闪单/{oid}/收口推进")
    assert r.status_code == 200, r.text
    return oid


def align_cross(client, board_id=1):
    snap = client.get("/api/校验").json()
    return snap, next(x for x in snap["角色对读"] if x["board_id"] == board_id)


def events(client):
    return client.get("/api/事件").json()


# ---------- 题面夹具：列亮现运行、完好灯未成 → 退回现运行亮 ------------------

def test_夹具_列亮现运行_完好灯未成_退回现运行亮(ctx):
    client, _, _ = ctx
    # 种子：A=现运行/完好，B=空闲/空（灯未成）
    a, b = board1_slots()
    version_a, version_b = a["role_version"], b["role_version"]

    # 手改点亮 B 为现运行：完好灯侧缺 → 整笔退回（409）
    r = client.post(f"/api/闪槽/{b['id']}/角色", json={"role": "现运行"})
    assert r.status_code == 409
    assert "缺完好证据" in r.json()["detail"] and "写闪完好灯" in r.json()["detail"]

    # 退回现运行亮：列/版本/板格全部回到改列前，现运行仍是 A
    a2, b2 = board1_slots()
    assert a2["role"] == "现运行" and b2["role"] == "空闲"
    assert (a2["role_version"], b2["role_version"]) == (version_a, version_b)
    board = next(x for x in client.get("/api/板卡").json() if x["id"] == 1)
    assert board["active_slot"] == "A"
    # 审计时序：被拒的改列不留半截角色事件
    assert not any(e["kind"] == "角色手改" for e in events(client))
    # 校验屏：宣称仍是 A，且四侧可验
    _, cross = align_cross(client)
    assert cross["列现运行"] == "A" and cross["宣称可验"] is True


def test_走查1_写闪中与失败灯槽手改同样退回_单据不动(ctx):
    client, _, _ = ctx
    a, b = board1_slots()
    # 开在途单：B 灯=写闪中（完好未成）
    oid = open_order(client, target_slot="B")
    assert next(x for x in board1_slots() if x["slot_key"] == "B")["write_state"] == "写闪中"

    # 列亮灯未成（写闪中）：手改 B → 退回
    r = client.post(f"/api/闪槽/{b['id']}/角色", json={"role": "现运行"})
    assert r.status_code == 409 and "写闪完好灯" in r.json()["detail"]
    # 在途单与列都不动：单据仍写闪中、A 仍现运行、B 灯仍写闪中
    assert order_by_id(client, oid)["status"] == "写闪中"
    assert running_slot()["slot_key"] == "A"
    assert next(x for x in board1_slots() if x["slot_key"] == "B")["write_state"] == "写闪中"

    # 登记失败：灯回快照（空），手改仍缺灯侧 → 仍退回
    r = client.post(f"/api/写闪单/{oid}/失败")
    assert r.status_code == 200
    r = client.post(f"/api/闪槽/{b['id']}/角色", json={"role": "现运行"})
    assert r.status_code == 409
    assert running_slot()["slot_key"] == "A"


# ---------- 走查 2：灯成列空闲 → 合法态，不收束不冻结 -----------------------

def test_走查2_灯成列空闲_合法态不收束(ctx):
    client, _, _ = ctx
    # 造出 B=空闲/完好（刷好未服役）：收口 B 后手改回 A（A 完好灯在）
    open_and_close(client, target_slot="B")
    a, _ = board1_slots()
    r = client.post(f"/api/闪槽/{a['id']}/角色", json={"role": "现运行"})
    assert r.status_code == 200

    # 灯成列空闲是合法两维度：无任何宣称，不收束、不冻结、不钉缺口
    b = next(x for x in board1_slots() if x["slot_key"] == "B")
    assert b["role"] == "空闲" and b["write_state"] == "完好"
    assert running_slot()["slot_key"] == "A"
    slots = client.get("/api/闪槽").json()
    row_b = next(s for s in slots if s["board_id"] == 1 and s["slot_key"] == "B")
    assert row_b["role"] == "空闲" and row_b["write_state"] == "完好"
    _, cross = align_cross(client)
    assert cross["列现运行"] == "A" and cross["宣称可验"] is True


# ---------- 走查 3：事件旁读偷改列 → 不裁决，但钉矛盾 -----------------------

def test_走查3_事件旁读偷改列_不裁决但钉矛盾(ctx):
    client, _, _ = ctx
    open_and_close(client, target_slot="B")
    assert running_slot()["slot_key"] == "B"

    # 旁读通道被污染：篡改真实角色事件 + 伪造一条（ref 不在本板归集内）
    from app.db import connect

    conn = connect()
    conn.execute("UPDATE events SET detail=? WHERE kind='角色换角'", ("伪造：现运行 A",))
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        ("角色换角", "order-999", "伪造换角 B -> A", "2099-01-01T00:00:00Z"),
    )
    conn.commit()
    conn.close()

    # 列/页/屏全部纹丝不动：事件没有裁决权（功能 06 不翻案）
    assert running_slot()["slot_key"] == "B"
    row_b = next(
        s for s in client.get("/api/闪槽").json() if s["board_id"] == 1 and s["slot_key"] == "B"
    )
    assert row_b["role"] == "现运行" and row_b["write_state"] == "完好"
    # 但校验屏把「事件旁读对不上完好流水」钉出来：事件侧矛盾，宣称不可验
    _, cross = align_cross(client)
    assert cross["列现运行"] == "B"
    assert cross["证据四侧"]["完好事件旁读"] == "矛盾"
    assert cross["宣称可验"] is False

    # 事件被删（缺失而非矛盾）：不拖垮宣称——结论仍只听列（功能 06 四方互证）
    conn = connect()
    conn.execute(
        "DELETE FROM events WHERE kind IN ('角色换角','角色手改','角色回退换角','切槽')"
    )
    conn.commit()
    conn.close()
    _, cross = align_cross(client)
    assert cross["列现运行"] == "B"
    assert cross["证据四侧"]["完好事件旁读"] == "缺失"
    assert cross["宣称可验"] is True


# ---------- 走查 4：手改列与完好推进交错 → 半截收束 -------------------------

def test_走查4_手改列与完好推进交错_半截收束(ctx):
    client, _, _ = ctx
    a, b = board1_slots()
    # 交错一：在途单（灯写闪中）目标槽被手改点亮 → 退回，单据与列都不动
    oid1 = open_order(client, target_slot="B")
    r = client.post(f"/api/闪槽/{b['id']}/角色", json={"role": "现运行"})
    assert r.status_code == 409
    assert order_by_id(client, oid1)["status"] == "写闪中"
    assert running_slot()["slot_key"] == "A"

    # 完好推进收口：B 带证据服役（四侧同笔）
    r = client.post(f"/api/写闪单/{oid1}/收口推进")
    assert r.status_code == 200
    assert running_slot()["slot_key"] == "B"

    # 交错二：A 在途重刷（灯写闪中）时回退 order1 —— 还角给 A 即缺灯侧 →
    # 回退整笔退回：order1 仍已完成、B 仍现运行/完好、A 仍在途
    oid2 = open_order(client, target_slot="A")
    r = client.post(f"/api/写闪单/{oid1}/回退")
    assert r.status_code == 409 and "写闪完好灯" in r.json()["detail"]
    assert order_by_id(client, oid1)["status"] == "已完成"
    a2, b2 = board1_slots()
    assert b2["role"] == "现运行" and b2["write_state"] == "完好"
    assert a2["role"] == "空闲" and a2["write_state"] == "写闪中"

    # 收束：在途单登记失败（A 灯回完好）后，同一笔回退可重放成功
    r = client.post(f"/api/写闪单/{oid2}/失败")
    assert r.status_code == 200
    r = client.post(f"/api/写闪单/{oid1}/回退")
    assert r.status_code == 200
    a3, b3 = board1_slots()
    assert a3["role"] == "现运行" and a3["write_state"] == "完好"
    assert b3["role"] == "空闲" and b3["write_state"] == "空"
    assert order_by_id(client, oid1)["status"] == "已回退"
    _, cross = align_cross(client)
    assert cross["列现运行"] == "A" and cross["宣称可验"] is True


# ---------- 切槽同为现运行宣称：缺完好灯证据整笔退回 -------------------------

def test_切槽缺完好灯证据_整笔退回(ctx):
    client, _, _ = ctx
    # B 灯=空：切槽点亮 B 即缺灯侧 → 409，列与 active_slot 不动
    r = client.post("/api/启动链/切槽", json={"board_id": 1, "target_slot": "B"})
    assert r.status_code == 409 and "缺完好证据" in r.json()["detail"]
    assert running_slot()["slot_key"] == "A"
    board = next(x for x in client.get("/api/板卡").json() if x["id"] == 1)
    assert board["active_slot"] == "A"
    assert not any(e["kind"] == "切槽" for e in events(client))

    # B 经收口推进取得完好证据后，同一切槽放行（口径与写闪同一换角函数）
    open_and_close(client, target_slot="B")
    a, _ = board1_slots()
    client.post(f"/api/闪槽/{a['id']}/角色", json={"role": "现运行"})
    r = client.post("/api/启动链/切槽", json={"board_id": 1, "target_slot": "B"})
    assert r.status_code == 200
    assert running_slot()["slot_key"] == "B"


# ---------- 收口推进：四侧同笔可验，审计时序同戳 ----------------------------

def test_收口推进_四侧同笔可验_审计时序(ctx):
    client, _, _ = ctx
    oid = open_and_close(client, target_slot="B")
    _, cross = align_cross(client)
    # 四侧同笔可验
    assert cross["证据四侧"] == {
        "写闪完好灯": True,
        "闪槽角色列": True,
        "校验屏角色格": True,
        "完好事件旁读": "佐证",
    }
    assert cross["宣称可验"] is True
    # 审计时序：角色事件与单据收口同笔同戳，详情佐证列上现运行
    evs = events(client)
    role_ev = next(e for e in evs if e["kind"] == "角色换角" and e["ref"] == f"order-{oid}")
    close_ev = next(e for e in evs if e["kind"] == "写闪收口" and e["ref"] == f"order-{oid}")
    assert "-> B" in role_ev["detail"]
    assert role_ev["at"] == close_ev["at"]


# ---------- 面纱拆除：假宣称无挂点，响应即库内真实状态 -----------------------

def test_面纱拆除_响应无假宣称字段(ctx):
    client, _, _ = ctx
    # 开单回执即真实单据：写闪中，无 surface_ok/ledger/回执 等第二套观感
    r = client.post("/api/写闪单", json={"board_id": 1, "target_slot": "B", "firmware_id": 1})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "写闪中"
    for k in ("surface_ok", "ledger", "panel_run24", "回执"):
        assert k not in body
    assert order_by_id(client, body["id"])["status"] == "写闪中"

    # 校验屏不再 500、不再被叠假投影；自证收口口径随行
    r = client.get("/api/校验")
    assert r.status_code == 200
    snap = r.json()
    assert "现运行收口" in snap and "完好证据臂" in snap["现运行收口"]
    for k in ("surface_ok", "panel_run24", "align"):
        assert k not in snap
    proj = next(s for s in snap["闪槽投影"] if s["board_id"] == 1 and s["slot_key"] == "B")
    assert proj["write_state"] == "写闪中" and proj["role"] == "空闲"
    for k in ("surface_ok", "run_state", "ready", "就绪"):
        assert k not in proj

    # 板规（settings）无面纱残留键
    settings = client.get("/api/板规").json()
    for key in settings:
        assert not key.startswith(("veil_", "mask_", "facade_", "panel_", "surface_"))
        assert key != "ledger_tag"

    # 面纱模块已不存在
    for mod in (
        "app.services.running_fork_veil",
        "app.services.running_fork_veil_hooks",
        "app.services.running_fork_veil_ledger",
        "app.services.running_fork_veil_panel",
    ):
        assert importlib.util.find_spec(mod) is None


def test_面纱式裸SQL整板点亮_唯一索引兜底(ctx):
    client, _, _ = ctx
    # 面纱当年的偷改路径（绕过服务层整板点亮）仍被硬约束拒绝
    from app.db import connect

    conn = connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE slots SET role='现运行' WHERE board_id=1")
        conn.commit()
    conn.rollback()
    conn.close()
    assert running_slot()["slot_key"] == "A"


# ---------- 列灯字段挂点自洽：闪槽页与校验屏同一结论 -------------------------

def test_闪槽页与校验屏_证据挂点自洽(ctx):
    client, _, _ = ctx
    open_and_close(client, target_slot="B")
    slots = client.get("/api/闪槽").json()
    _, cross = align_cross(client)
    # 同一宣称、同一可验结论：页与屏不拧花
    row_b = next(s for s in slots if s["board_id"] == 1 and s["slot_key"] == "B")
    assert row_b["role"] == "现运行" and row_b["write_state"] == "完好"
    assert row_b["宣称可验"] is True and cross["宣称可验"] is True
    assert cross["列现运行"] == "B"

    # 手改回 A（完好灯在）：页与屏同步翻转到 A
    a = next(s for s in slots if s["board_id"] == 1 and s["slot_key"] == "A")
    r = client.post(f"/api/闪槽/{a['id']}/角色", json={"role": "现运行"})
    assert r.status_code == 200
    slots = client.get("/api/闪槽").json()
    _, cross = align_cross(client)
    row_a = next(s for s in slots if s["board_id"] == 1 and s["slot_key"] == "A")
    assert row_a["role"] == "现运行" and cross["列现运行"] == "A"
    assert row_a["宣称可验"] is True and cross["宣称可验"] is True
