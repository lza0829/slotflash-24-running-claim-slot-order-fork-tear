"""Arm A（听列）角色真源夹具。

覆盖题面六个场景 + 两臂分叉可证伪点：
  1. 手改角色再推进写闪
  2. 推进后再改列
  3. 两人同时改写（乐观锁）
  4. 半截脏服役回滚（故障注入）
  5. 完好灯回退失败/回退时角色列是否跟着回
  6. 旁读事件改写后页灯是否被偷改
另含：列空闲而灯完好听谁、唯一索引硬约束、四方互证。

假现运行收口（完好证据臂，见 docs/假现运行收口-架构裁决.md）后：
手改列/切槽点亮现运行须目标槽带完好灯，夹具 1/3 与切槽的提职目标
相应改为「已持完好证据」的槽；缺证据点亮的反向夹具见
test_running_claim_closeout.py。
"""
from __future__ import annotations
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


def open_and_close(client, board_id=1, target_slot="B", firmware_id=1):
    r = client.post(
        "/api/写闪单",
        json={"board_id": board_id, "target_slot": target_slot, "firmware_id": firmware_id},
    )
    assert r.status_code == 200, r.text
    oid = r.json()["id"]
    r = client.post(f"/api/写闪单/{oid}/收口推进")
    assert r.status_code == 200, r.text
    return oid


# ---------- 夹具 1：手改角色再推进写闪 -------------------------------------

def test_夹具1_手改角色再推进写闪_跟列不跟灯(ctx):
    client, _, _ = ctx
    # 种子：板1 A=现运行/完好，B=空闲/空
    a, b = board1_slots()
    assert a["role"] == "现运行" and b["role"] == "空闲"

    # 假现运行收口（完好证据臂）：手改提现运行须目标槽带完好灯。
    # 先收口 B 让 B 带证据服役（A 降空闲但灯完好），再手改回 A。
    open_and_close(client, target_slot="B")
    a, b = board1_slots()
    assert b["role"] == "现运行" and b["write_state"] == "完好"
    assert a["role"] == "空闲" and a["write_state"] == "完好"

    # 手改：把 A 提为现运行（原子换角，B 降空闲；A 完好灯在，四侧同笔可验）
    r = client.post(f"/api/闪槽/{a['id']}/角色", json={"role": "现运行"})
    assert r.status_code == 200, r.text
    a, b = board1_slots()
    assert a["role"] == "现运行" and b["role"] == "空闲"
    assert running_slot()["slot_key"] == "A"

    # 再对 A 推进写闪并收口：灯完好，角色幂等保持 A（不产生双角）
    oid = open_and_close(client, target_slot="A")
    a, b = board1_slots()
    assert a["role"] == "现运行" and a["write_state"] == "完好"
    assert b["role"] == "空闲"
    # 校验屏与单据跟列走
    snap = client.get("/api/校验").json()
    assert snap["角色真源"].startswith("闪槽角色列")
    cross = next(x for x in snap["角色对读"] if x["board_id"] == 1)
    assert cross["列现运行"] == "A" and cross["列板一致"] is True
    assert order_by_id(client, oid)["status"] == "已完成"


# ---------- 夹具 2：推进后再改列 -------------------------------------------

def test_夹具2_推进收口后再改列_灯不翻转角色(ctx):
    client, _, _ = ctx
    # 收口推进 B：B 变 现运行/完好，A 变 空闲/完好(种子固件仍在)
    open_and_close(client, target_slot="B")
    a, b = board1_slots()
    assert b["role"] == "现运行" and b["write_state"] == "完好"

    # 推进后再把列手改回 A：B 灯仍完好，但角色结论立刻跟列回 A
    r = client.post(f"/api/闪槽/{a['id']}/角色", json={"role": "现运行"})
    assert r.status_code == 200
    a, b = board1_slots()
    assert a["role"] == "现运行" and b["role"] == "空闲"
    assert b["write_state"] == "完好"  # 灯没有被角色改写带动
    # 读侧现运行只认列
    assert running_slot()["slot_key"] == "A"
    snap = client.get("/api/校验").json()
    cross = next(x for x in snap["角色对读"] if x["board_id"] == 1)
    assert cross["列现运行"] == "A" and cross["现运行槽灯"] == a["write_state"]


# ---------- 夹具 3：两人同时改写（乐观锁，只有一个赢） ----------------------

def test_夹具3_两人同时改写_乐观锁输家409且无双角(ctx):
    client, _, _ = ctx
    # 完好证据臂：手改目标须带完好灯。先收口 B，A 降为空闲但灯完好，
    # 作为两人争抢的提职目标（B 现运行/完好，A 空闲/完好）。
    open_and_close(client, target_slot="B")
    a, b = board1_slots()
    assert a["role"] == "空闲" and a["write_state"] == "完好"
    # 两人都基于 A 的同一版本号想把 A 提为现运行
    version_a = a["role_version"]
    r1 = client.post(
        f"/api/闪槽/{a['id']}/角色",
        json={"role": "现运行", "expected_version": version_a},
    )
    assert r1.status_code == 200
    r2 = client.post(
        f"/api/闪槽/{a['id']}/角色",
        json={"role": "现运行", "expected_version": version_a},  # 过期版本
    )
    assert r2.status_code == 409
    # 服役态不脏：仍恰一个现运行
    run = running_slot()
    assert isinstance(run, dict) and run["slot_key"] == "A"
    assert sum(1 for r in board1_slots() if r["role"] == "现运行") == 1

    # 真正交错：甲提 A 后，乙拿过期版本想提 B → 409，A 仍是现运行
    a, b = board1_slots()
    r3 = client.post(
        f"/api/闪槽/{b['id']}/角色",
        json={"role": "现运行", "expected_version": b["role_version"] - 1},
    )
    assert r3.status_code == 409
    assert running_slot()["slot_key"] == "A"


def test_禁降唯一现运行_避免缺角(ctx):
    client, _, _ = ctx
    a, _ = board1_slots()
    r = client.post(f"/api/闪槽/{a['id']}/角色", json={"role": "空闲"})
    assert r.status_code == 409
    # 角色列原样
    assert running_slot()["slot_key"] == "A"


# ---------- 夹具 4：半截脏服役回滚（故障注入，同事务） ----------------------

def test_夹具4_收口故障_单据灯角色整体回滚(ctx):
    client, faults, _ = ctx
    r = client.post("/api/写闪单", json={"board_id": 1, "target_slot": "B", "firmware_id": 1})
    oid = r.json()["id"]
    # 收口前的服役态基线：A 现运行，B 写闪中
    mid = board1_slots()
    # 提交前注入故障
    faults.before_close_commit = True
    r = client.post(f"/api/写闪单/{oid}/收口推进")
    assert r.status_code == 500
    faults.before_close_commit = False

    # 单据仍是写闪中、灯仍是写闪中、角色仍是 A（回到收口前，无半截服役态）
    assert order_by_id(client, oid)["status"] == "写闪中"
    after = board1_slots()
    for x, y in zip(mid, after):
        assert x["role"] == y["role"] and x["write_state"] == y["write_state"]
    assert running_slot()["slot_key"] == "A"
    assert next(x for x in after if x["slot_key"] == "B")["write_state"] == "写闪中"

    # 故障解除后同一单可正常收口，不留残污
    r = client.post(f"/api/写闪单/{oid}/收口推进")
    assert r.status_code == 200
    assert order_by_id(client, oid)["status"] == "已完成"
    assert running_slot()["slot_key"] == "B"


def test_开单故障_单据与灯整体回滚(ctx):
    client, faults, _ = ctx
    faults.before_create_commit = True
    r = client.post("/api/写闪单", json={"board_id": 1, "target_slot": "B", "firmware_id": 1})
    assert r.status_code == 500
    faults.before_create_commit = False
    # 没有遗留单据，B 槽灯仍是「空」
    assert client.get("/api/写闪单").json() == []
    b = next(x for x in board1_slots() if x["slot_key"] == "B")
    assert b["write_state"] == "空"


# ---------- 夹具 5：完好灯回退失败/回退，角色列是否跟着回 -------------------

def test_夹具5a_写闪失败_灯回快照角色不动(ctx):
    client, _, _ = ctx
    r = client.post("/api/写闪单", json={"board_id": 1, "target_slot": "B", "firmware_id": 1})
    oid = r.json()["id"]
    r = client.post(f"/api/写闪单/{oid}/失败")
    assert r.status_code == 200
    assert order_by_id(client, oid)["status"] == "已失败"
    b = next(x for x in board1_slots() if x["slot_key"] == "B")
    assert b["write_state"] == "空" and b["firmware_id"] is None  # 快照恢复
    # 现运行仍是 A，未受写闪失败影响
    assert running_slot()["slot_key"] == "A"


def test_夹具5b_完单回退_灯与角色同事务一起回(ctx):
    client, _, _ = ctx
    oid = open_and_close(client, target_slot="B")
    assert running_slot()["slot_key"] == "B"
    # 回退：角色还给 A，B 灯恢复开单前的「空」
    r = client.post(f"/api/写闪单/{oid}/回退")
    assert r.status_code == 200, r.text
    assert order_by_id(client, oid)["status"] == "已回退"
    a, b = board1_slots()
    assert a["role"] == "现运行" and b["role"] == "空闲"
    assert b["write_state"] == "空" and b["firmware_id"] is None
    assert running_slot()["slot_key"] == "A"
    # 回退中的换角也受唯一索引保护，全板仍恰一现运行
    assert sum(1 for x in board1_slots() if x["role"] == "现运行") == 1


def test_夹具5c_回退缺可归还槽_拒绝且灯不退(ctx):
    client, _, _ = ctx
    oid = open_and_close(client, target_slot="B")
    # 模拟历史缺角：删掉同板另一槽，回退必须 409 且灯保持完好不偷退
    from app.db import connect

    conn = connect()
    conn.execute("DELETE FROM slots WHERE board_id=1 AND slot_key='A'")
    conn.commit()
    conn.close()
    r = client.post(f"/api/写闪单/{oid}/回退")
    assert r.status_code == 409
    b = next(x for x in slot_rows() if x["board_id"] == 1)
    assert b["write_state"] == "完好" and b["role"] == "现运行"


# ---------- 夹具 6：旁读事件改写后，页灯/角色不被偷改 -----------------------

def test_夹具6_篡改旁读事件_读侧现运行纹丝不动(ctx):
    client, _, _ = ctx
    open_and_close(client, target_slot="B")
    assert running_slot()["slot_key"] == "B"

    # 直接在事件流水上篡改/伪造角色事件（旁读通道被污染）
    from app.db import connect

    conn = connect()
    conn.execute("UPDATE events SET detail=? WHERE kind='角色换角'", ("伪造：现运行 A",))
    conn.execute(
        "INSERT INTO events(kind, ref, detail, at) VALUES (?,?,?,?)",
        ("角色换角", "order-999", "伪造换角 B -> A", "2099-01-01T00:00:00Z"),
    )
    conn.commit()
    conn.close()

    # 角色列、闪槽页、校验屏全部仍认 B：事件没有裁决权
    assert running_slot()["slot_key"] == "B"
    snap = client.get("/api/校验").json()
    cross = next(x for x in snap["角色对读"] if x["board_id"] == 1)
    assert cross["列现运行"] == "B"
    slots = client.get("/api/闪槽").json()
    b = next(s for s in slots if s["board_id"] == 1 and s["slot_key"] == "B")
    assert b["role"] == "现运行" and b["write_state"] == "完好"  # 页灯未被偷改


# ---------- 两臂分叉关键：列空闲而灯完好，听列 ------------------------------

def test_列空闲而灯完好_读侧听列不听灯(ctx):
    client, _, _ = ctx
    # 造出 B=空闲/完好（刷好未服役）：先收口再手改回 A
    open_and_close(client, target_slot="B")
    a, b = board1_slots()
    client.post(f"/api/闪槽/{a['id']}/角色", json={"role": "现运行"})
    a, b = board1_slots()
    assert b["role"] == "空闲" and b["write_state"] == "完好"  # 拧花表象，实为合法两维度

    # Arm A 结论：现运行是 A，绝不由「B 灯完好」推出 B 服役
    assert running_slot()["slot_key"] == "A"
    snap = client.get("/api/校验").json()
    cross = next(x for x in snap["角色对读"] if x["board_id"] == 1)
    assert cross["列现运行"] == "A"
    # 若听灯(Arm B)则会误判 B；本臂显式不接受该口径
    assert cross["列现运行"] != "B"


# ---------- 数据库硬约束：绕过服务层也造不出双角 ----------------------------

def test_部分唯一索引_裸SQL双角被拒(ctx):
    client, _, _ = ctx
    from app.db import connect

    conn = connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE slots SET role='现运行' WHERE board_id=1 AND slot_key='B'"
        )
        conn.commit()
    conn.rollback()
    conn.close()
    # 仍是 A 一个现运行
    assert running_slot()["slot_key"] == "A"


# ---------- 四方互证：角色列/灯/校验屏/旁读事件 ------------------------------

def test_四方互证_角色列灯校验屏旁读一致(ctx):
    client, _, _ = ctx
    open_and_close(client, target_slot="B")
    # 1) 角色列
    assert running_slot()["slot_key"] == "B"
    # 2) 闪槽页（含灯）
    slots = client.get("/api/闪槽").json()
    b = next(s for s in slots if s["board_id"] == 1 and s["slot_key"] == "B")
    assert b["role"] == "现运行" and b["write_state"] == "完好" and b["角色健康"] == "正常"
    # 3) 校验屏角色格 + 对读
    snap = client.get("/api/校验").json()
    cross = next(x for x in snap["角色对读"] if x["board_id"] == 1)
    assert cross["列板一致"] and cross["角色健康"] == "正常"
    proj = next(s for s in snap["闪槽投影"] if s["board_id"] == 1 and s["slot_key"] == "B")
    assert proj["role"] == "现运行"
    # 4) 旁读事件只佐证、不裁决：存在一条换角事件，但删掉它角色结论不变
    events = client.get("/api/事件").json()
    assert any(e["kind"] == "角色换角" for e in events)
    from app.db import connect

    conn = connect()
    conn.execute("DELETE FROM events WHERE kind='角色换角'")
    conn.commit()
    conn.close()
    assert running_slot()["slot_key"] == "B"


def test_切槽与写闪共用同一换角口径(ctx):
    client, _, _ = ctx
    # 完好证据臂：切槽也是现运行宣称，目标槽须带完好灯。
    # 先让 B 经收口推进取得完好证据，再手改回 A，最后切槽到 B。
    open_and_close(client, target_slot="B")
    a, _ = board1_slots()
    r = client.post(f"/api/闪槽/{a['id']}/角色", json={"role": "现运行"})
    assert r.status_code == 200
    # 启动链切槽也走 atomic_transfer，角色列与 active_slot 同步
    r = client.post("/api/启动链/切槽", json={"board_id": 1, "target_slot": "B"})
    assert r.status_code == 200
    assert running_slot()["slot_key"] == "B"
    board = next(x for x in client.get("/api/板卡").json() if x["id"] == 1)
    assert board["active_slot"] == "B"
    snap = client.get("/api/校验").json()
    cross = next(x for x in snap["角色对读"] if x["board_id"] == 1)
    assert cross["列板一致"] is True
