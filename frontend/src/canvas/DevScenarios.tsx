import { useEffect, useState } from "react";
import { api } from "./api";
import { Icon } from "./Icon";

export type DevEvent = {event_id: string; recorded_at: string; text: string};
type Scenario = {id: string; category: string; events: DevEvent[]};
const categories = [
  ["S1", "共存与去重"], ["S2", "正常演化"], ["S3", "明确纠错"],
  ["S4", "争议保留"], ["S5", "模糊时间"], ["S6", "迟到证据"], ["S7", "失效假设"],
];

export function DevScenarios({live, busy, close, create, choose}: {
  live: boolean; busy: boolean; close: () => void;
  create: (id: string) => void; choose: (event: DevEvent) => void;
}) {
  const [items, setItems] = useState<Scenario[]>([]), [category, setCategory] = useState("S1");
  const [identity, setIdentity] = useState(""), [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    void api<{items: Scenario[]}>("/dev-scenarios", undefined, controller.signal)
      .then(result => {setItems(result.items); setIdentity(result.items[0]?.id || "");})
      .catch(e => {if (!controller.signal.aborted) setError(e instanceof Error ? e.message : String(e));})
      .finally(() => {if (!controller.signal.aborted) setLoading(false);});
    return () => controller.abort();
  }, []);
  const scene = items.find(s => s.id === identity);
  return <aside className="dev-scenarios glass" aria-label="开发集对话">
    <div className="panel-top"><h2>开发集对话</h2><button type="button" className="icon-button" aria-label="关闭测试数据" onClick={close}><Icon name="close"/></button></div>
    <p>S1–S7 原始对话 · 仅开发集 · 点击填入，再手动发送。没有预置答案或模型结果。</p>
    {!live && <p className="dev-notice">请用启动脚本的 -Live 参数打开真实服务，再新建真实模型会话。这里的对话不能用联调 Mock 抽取。</p>}
    <div className="dev-selectors"><label>场景类别<select value={category} onChange={e => {
      setCategory(e.target.value); setIdentity(items.find(s => s.category === e.target.value)?.id || "");
    }}>{categories.map(([id, name]) => <option key={id} value={id}>{id} · {name}</option>)}</select></label>
    <label>对话样例<select value={identity} onChange={e => setIdentity(e.target.value)}>
      {items.filter(s => s.category === category).map(s => <option key={s.id}>{s.id}</option>)}
    </select></label></div>
    {loading && <p>正在读取开发集…</p>}{error && <p role="alert">无法读取数据：{error}</p>}
    {scene && <><button type="button" className="secondary-button full" disabled={!live || busy} onClick={() => create(scene.id)}>为 {scene.id} 新建独立会话</button>
      <div className="dev-event-list">{scene.events.map(event => <button type="button" className="dev-event" key={event.event_id} disabled={!live || busy} onClick={() => choose(event)}>
        <small>{event.event_id} · {event.recorded_at}</small><span>{event.text}</span><em>填入输入框 →</em>
      </button>)}</div></>}
    <p>建议每个样例使用独立会话，按 E1、E2… 顺序发送，在需要的事件之后提问。原消息时间用作解析参照；系统获知时间仍是实际提交时间。这是手动诊断，不是原数据集双时间评分。</p>
  </aside>;
}
