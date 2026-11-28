import React, { useEffect, useState } from "react";
import { api } from "../api";

function bootLamp(color) {
  const cls = color === "绿" ? "ok" : color === "红" ? "bad" : color === "黄" ? "run" : "";
  return (
    <span className={`slot-lamp ${cls}`}>
      <i />
      {color}
    </span>
  );
}

export default function Align() {
  const [data, setData] = useState(null);
  useEffect(() => {
    api.align().then(setData);
  }, []);
  if (!data) return <p className="muted">加载中…</p>;

  const slots = data.闪槽投影 || [];
  const boots = data.启动链投影 || [];
  const orders = data.写闪近单 || [];
  const policy = data.回退拨 || {};
  const cross = data.角色对读 || [];

  return (
    <div className="stack">
      <section className="panel">
        <h1>校验屏</h1>
        <p className="muted">把闪槽角色、启动链色、近单状态拉到同一屏对读。</p>
        <p className="mono cyan">角色真源：{data.角色真源 || "—"}</p>
        <p className="mono cyan">现运行收口：{data.现运行收口 || "—"}</p>
        <p className="mono">
          回退拨：{policy.mode || "—"} / {policy.hold_sec ?? "—"}s
        </p>
      </section>

      <section className="panel">
        <h2>角色对读（列 / active_slot / 灯 / 旁读事件）＋ 完好证据四侧</h2>
        <table className="table">
          <thead>
            <tr>
              <th>板卡</th>
              <th>列现运行(真源)</th>
              <th>板 active_slot</th>
              <th>现运行槽灯</th>
              <th>列板一致</th>
              <th>角色健康</th>
              <th>完好灯侧</th>
              <th>角色列侧</th>
              <th>角色格侧</th>
              <th>完好事件侧</th>
              <th>宣称可验</th>
              <th>旁读最近角色事件(仅审计)</th>
            </tr>
          </thead>
          <tbody>
            {cross.map((r) => (
              <tr key={r.board_id}>
                <td>{r.board_name}</td>
                <td className="cyan">{r.列现运行 ?? "—"}</td>
                <td>{r.板active_slot}</td>
                <td>{r.现运行槽灯 ?? "—"}</td>
                <td>{r.列板一致 ? "一致" : "分叉"}</td>
                <td>{r.角色健康}</td>
                <td>{r.证据四侧 ? (r.证据四侧.写闪完好灯 ? "✓" : "缺") : "—"}</td>
                <td>{r.证据四侧 ? (r.证据四侧.闪槽角色列 ? "✓" : "缺") : "—"}</td>
                <td>{r.证据四侧 ? (r.证据四侧.校验屏角色格 ? "✓" : "缺") : "—"}</td>
                <td className={r.证据四侧 && r.证据四侧.完好事件旁读 === "矛盾" ? "coral" : "muted"}>
                  {r.证据四侧 ? r.证据四侧.完好事件旁读 : "—"}
                </td>
                <td className={r.宣称可验 ? "cyan" : "coral"}>{r.宣称可验 ? "可验" : "缺证据"}</td>
                <td className="muted">{r.旁读最近角色事件 ? r.旁读最近角色事件.detail : "无（不影响裁决）"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <h2>闪槽投影</h2>
        <table className="table">
          <thead>
            <tr>
              <th>板卡</th>
              <th>槽</th>
              <th>角色列(真源)</th>
              <th>完好灯(写态)</th>
              <th>板现运行</th>
            </tr>
          </thead>
          <tbody>
            {slots.map((r) => (
              <tr key={`${r.board_id}-${r.slot_key}`}>
                <td>{r.board_name}</td>
                <td>{r.slot_key}</td>
                <td className={r.role === "现运行" ? "cyan" : "muted"}>{r.role}</td>
                <td>{r.write_state}</td>
                <td className="cyan">{r.active_slot}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <h2>启动链投影</h2>
        <table className="table">
          <thead>
            <tr>
              <th>板卡</th>
              <th>启动色</th>
              <th>连败</th>
              <th>在途槽</th>
            </tr>
          </thead>
          <tbody>
            {boots.map((r) => (
              <tr key={r.board_id}>
                <td>#{r.board_id}</td>
                <td>{bootLamp(r.color)}</td>
                <td>{r.fail_streak}</td>
                <td>{r.pending_slot || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <h2>写闪近单</h2>
        <table className="table">
          <thead>
            <tr>
              <th>ID</th>
              <th>板卡</th>
              <th>目标槽</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            {orders.length === 0 ? (
              <tr>
                <td colSpan={4} className="muted">
                  暂无近单
                </td>
              </tr>
            ) : (
              orders.map((r) => (
                <tr key={r.id}>
                  <td>{r.id}</td>
                  <td>#{r.board_id}</td>
                  <td>{r.target_slot}</td>
                  <td>{r.status}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </section>
    </div>
  );
}
