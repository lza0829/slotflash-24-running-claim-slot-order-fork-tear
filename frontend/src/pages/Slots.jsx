import React, { useEffect, useState } from "react";
import { api } from "../api";

export default function Slots() {
  const [rows, setRows] = useState([]);
  const [hint, setHint] = useState("");
  const load = () => api.slots().then(setRows);
  useEffect(() => {
    load();
  }, []);

  // 灯只表达写态（write_state），不再用角色染色——角色与灯是两个维度
  const writeLamp = (state) => {
    const cls = state === "完好" ? "ok" : state === "失败" ? "bad" : state === "写闪中" ? "run" : "";
    return (
      <span className={`slot-lamp ${cls}`}>
        <i />
        {state}
      </span>
    );
  };

  const changeRole = (r, role) => {
    setHint("");
    api
      .setSlotRole(r.id, { role, expected_version: r.role_version })
      .then((res) => {
        if (res.detail) {
          setHint(`#${r.id} 被拒：${res.detail}（乐观锁/不变量保护，角色列未脏）`);
        } else {
          setHint(`#${r.id} 角色已按角色列真源落库`);
        }
      })
      .then(load)
      .catch(() => setHint(`#${r.id} 请求失败，事务已回滚`));
  };

  return (
    <section className="panel">
      <h1>闪槽</h1>
      <p className="muted">
        角色真源：<b>闪槽角色列物化（听列）</b>。每板恰一「现运行」，由部分唯一索引硬约束；
        完好灯只表写态，「空闲+完好」是合法态，灯不翻转角色结论。
        假现运行收口（完好证据臂）：提现运行须 完好灯∪角色列∪角色格∪完好事件 同笔可验，
        缺任一侧改列整笔退回改列前。
      </p>
      {hint && <p className="mono cyan">{hint}</p>}
      <table className="table">
        <thead>
          <tr>
            <th>板卡</th>
            <th>槽</th>
            <th>角色列（真源）</th>
            <th>版本</th>
            <th>完好灯（写态）</th>
            <th>固件</th>
            <th>板角色健康</th>
            <th>宣称可验</th>
            <th>手改纠偏</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td>{r.board_name}</td>
              <td>{r.slot_key}</td>
              <td className={r.role === "现运行" ? "cyan" : "muted"}>{r.role}</td>
              <td className="mono">{r.role_version}</td>
              <td>{writeLamp(r.write_state)}</td>
              <td>{r.firmware_version || "—"}</td>
              <td>{r.角色健康}</td>
              <td className={r.宣称可验 ? "cyan" : "muted"}>{r.宣称可验 ? "可验" : "缺证据"}</td>
              <td className="row">
                <button className="btn" onClick={() => changeRole(r, "现运行")}>
                  提现运行
                </button>
                <button className="btn danger" onClick={() => changeRole(r, "空闲")}>
                  降空闲
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
