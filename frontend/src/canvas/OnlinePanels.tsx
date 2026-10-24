import { useEffect, useState } from "react";
import { Icon } from "./Icon";
import { label, terminal, type Event, type Run, type MemoryItem, type GraphView, type QuerySpec } from "./api";

export function Raw({value, title = "完整记录"}: {value: unknown; title?: string}) {
  return <details className="online-raw"><summary>{title}</summary><pre>{JSON.stringify(value, null, 2)}</pre></details>;
}
export function EvidenceDetail({item, close}: {item: MemoryItem; close: () => void}) {
  const m = item.assertion.memory, r = item.state_resolution;
  return <aside className="detail-panel glass" aria-label="记忆详情">
    <div className="panel-top"><span className="eyebrow">MEMORY · 保存的断言</span><button className="icon-button" onClick={close} aria-label="关闭详情"><Icon name="close" /></button></div>
    <h2>{m.object}</h2><div className="triple"><span>{m.subject}</span><small>{m.predicate}</small><span>{m.object}</span></div>
    <section><h3>模态与条件</h3><p>{label(m.modality)} · {item.assertion.polarity}</p><p>{m.condition || (item.assertion.condition_scope === "unknown" ? "条件未知" : "无显式条件")}</p></section>
    <section><h3>时间角色</h3><dl><dt>系统获知</dt><dd>{item.assertion.known_at}</dd><dt>消息参照</dt><dd>{item.source.recorded_at}</dd>
      <dt>原有效边界</dt><dd>{m.valid_from || "未知"} → {m.valid_to || "未知"}</dd><dt>观察时间</dt><dd>{item.annotation?.observed_at || "未记录"}</dd>
      <dt>明确日期</dt><dd>{item.annotation?.asserted_on || item.annotation?.asserted_start || "未记录"}</dd>
      <dt>证据覆盖</dt><dd>{item.annotation?.coverage_start || "未知"} → {item.annotation?.coverage_through || "未知"}</dd></dl><p className="inline-note">观察与原存储边界不能自动证明连续有效。</p></section>
    <section><h3>存储动作</h3>{item.storage_actions.length ? item.storage_actions.map((a, i) => <p key={i}><span className="action-badge">{a.event.action}</span>{a.event.reason}</p>) : <p>未记录存储动作；不等同于 IGNORE 或 CONFIRM。</p>}</section>
    <section><h3>本次视图的共享裁定</h3><p>{r ? label(r.status) + (r.value ? " · " + r.value : "") : "此断言没有可用的单值事实裁定"}</p>{r && <Raw value={r} title="裁定依据与信息缺口" />}</section>
    <section><h3>来源原文</h3><small>{item.source.episode_id}</small><blockquote>{item.source.source_text}</blockquote><p>引用：{item.assertion.evidence.evidence_text}</p></section>
    <Raw value={item} />
  </aside>;
}

const stages: Record<string, string> = {run: "运行", source: "原文留存", source_checkpoint: "来源检查",
  extraction: "抽取与校验", assertions: "断言留存", embedding: "语义检索", retrieval: "候选检索",
  relations: "关系分析", preparation: "写入准备", policy: "写入策略", storage: "事务结果",
  state: "状态裁定", graph: "图谱投影", chat: "模型调用", model_attempt: "响应校验", pipeline: "处理链路", query: "查询与证据"};
export function EventFlow({run, events, connection, onClose}: {run: Run; events: Event[]; connection: string; onClose: () => void}) {
  const [expanded, setExpanded] = useState(false), [cursor, setCursor] = useState<number | null>(null);
  useEffect(() => { setCursor(null); setExpanded(false); }, [run.id]);
  const index = cursor === null ? events.length - 1 : Math.min(cursor, events.length - 1);
  const selected = events[index];
  const status = [...new Map(events.slice(0, index + 1).map(e => [e.stage, e])).values()];
  return <section className="processing glass online-processing" aria-label="真实运行数据流">
    <div className="processing-header"><button className="text-link" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}><Icon name="graph" size={16}/><strong>{label(run.status)}</strong> · 数据流 <Icon name="chevron" size={13}/></button>
      <small>{connection} · {events.length} 个已记录事件</small><button className="icon-button" onClick={onClose} aria-label="收起运行" disabled={!terminal(run.status)}><Icon name="close" size={14}/></button></div>
    {expanded && <div className="online-flow-content">
      <div className="online-stages">{status.map(e => <button key={e.stage} className={"online-stage " + e.status} onClick={() => setCursor(events.findIndex(v => v.seq === e.seq))}>
        <span>{e.status === "failed" ? "!" : e.status === "skipped" ? "—" : e.status === "running" ? "◌" : "✓"}</span>{stages[e.stage] || e.stage}<small>{label(e.status)}</small></button>)}</div>
      <div className="online-playback"><button onClick={() => setCursor(cursor === null ? index : null)}>{cursor === null ? "暂停展示" : "跟随事件"}</button><button disabled={index <= 0} onClick={() => setCursor(index - 1)}>上一步</button><button disabled={index >= events.length - 1} onClick={() => setCursor(index + 1)}>下一步</button><small>仅控制浏览，不暂停后端执行</small></div>
      {selected && <div className="online-event"><strong>#{selected.seq} {stages[selected.stage] || selected.stage} · {label(selected.status)}</strong><time>{selected.occurred_at}</time><pre>{JSON.stringify(selected.artifact, null, 2)}</pre></div>}
    </div>}
  </section>;
}

export function ResultPanel({run, close, onEvidence}: {run: Run; close: () => void; onEvidence: (id: string) => void}) {
  const r = run.result;
  if (!r) return null;
  const evidence = r.evidence || [], paths = r.result?.paths || [];
  return <aside className="answer-panel glass online-answer" aria-label="查询结果">
    <div className="panel-top"><span className="eyebrow">保存的查询结果 · online-v1</span><button className="icon-button" onClick={close} aria-label="关闭答案"><Icon name="close"/></button></div>
    <h2>{r.answer || label(run.status)}</h2><p>{label(r.status || run.status)}</p>
    <p className="muted">本结果获知截止：{run.request.query?.known_as_of}<br/>模式：{run.request.query?.mode} {run.request.query?.valid_on || ""}</p>
    {r.error && <p role="alert">{r.error.category} · {r.error.code}</p>}
    {r.gaps?.map(gap => <p key={gap} className="inline-note">{gap}</p>)}
    {evidence.map(e => <section key={e.assertion.assertion_id}><button className="text-link" onClick={() => onEvidence(e.assertion.assertion_id)}>定位证据</button><blockquote>{e.source.source_text}</blockquote><small>{e.source.episode_id}</small></section>)}
    {paths.map((p, i) => <section key={i}><h3>路径 {i + 1} · {label(p.status)}</h3>{p.steps.map((s, j) => {
      const edge = r.graph?.edges.find(e => e.id === s.edge_id);
      return <p key={j}>{edge ? edge.subject + " — " + edge.predicate + " → " + edge.object : s.edge_id}{s.reversed && "（逆向遍历）"}</p>;
    })}<div className="online-chips">{p.assertion_ids.map(id => <button key={id} onClick={() => onEvidence(id)}>查看断言 {id.slice(-6)}</button>)}</div><Raw value={p} title="路径证据与限制"/></section>)}
    {r.result && <Raw value={r.result} title="证据预算、路径与信息缺口"/>}
    {!evidence.length && !paths.length && <p>没有可展示的引用；不补造证据。</p>}
    <Raw value={run.result} title="完整结果与调用用量"/>
  </aside>;
}

export function DraftForm({value, change, predicates, single, confirm, close, busy, note}: {
  value: QuerySpec; change: (v: QuerySpec) => void; predicates: Record<string, string>; single: string[];
  confirm: () => void; close: () => void; busy: boolean; note: string;
}) {
  const patch = (p: Partial<QuerySpec>) => change({...value, ...p});
  return <div className="modal-backdrop"><section className="online-query-dialog glass" role="dialog" aria-modal="true" aria-labelledby="draft-title">
    <div className="panel-top"><h2 id="draft-title">确认查询范围</h2><button onClick={close} className="icon-button" aria-label="关闭查询草稿"><Icon name="close"/></button></div><p>{note}</p>
    <div className="online-fields">
      <label>查询类型<select value={value.kind} onChange={e => change({...value, kind: e.target.value as "state" | "graph", predicate: e.target.value === "state" ? single[0] : null, condition: null})}><option value="state">单值事实状态</option><option value="graph">1–2 跳关联路径</option></select></label>
      <label>主体 / 起点<input value={value.subject} onChange={e => patch({subject: e.target.value})}/></label>
      {value.kind === "state" ? <label>关系<select value={value.predicate || ""} onChange={e => patch({predicate: e.target.value})}>{single.map(p => <option key={p} value={p}>{p}</option>)}</select></label> : <>
        <label>目标（可留空）<input value={value.target || ""} onChange={e => patch({target: e.target.value || null})}/></label>
        <label>关系范围<select value={value.predicates?.[0] || ""} onChange={e => patch({predicates: e.target.value ? [e.target.value] : []})}><option value="">全部已配置事实关系</option>{Object.keys(predicates).map(p => <option key={p}>{p}</option>)}</select></label>
        <label>跳数<select value={value.max_hops || 2} onChange={e => patch({max_hops: Number(e.target.value) as 1 | 2})}><option value={1}>1</option><option value={2}>2</option></select></label></>}
      <label>时间方式<select value={value.mode} onChange={e => patch({mode: e.target.value as QuerySpec["mode"], valid_on: e.target.value === "strict_history" ? (value.valid_on || "2026-05-13") : null, reference_at: null})}><option value="latest_known">最新已知</option><option value="strict_history">严格历史</option></select></label>
      {value.mode === "strict_history" && <label>事实日期<input type="date" value={value.valid_on || ""} onChange={e => patch({valid_on: e.target.value})}/></label>}
      <label className="wide">获知截止（含时区）<input value={value.known_as_of} onChange={e => patch({known_as_of: e.target.value, reference_at: null})}/></label>
      {value.kind === "state" && <label>查询条件<input value={value.condition || ""} onChange={e => patch({condition: e.target.value || null})}/></label>}
      <label>已确认满足的条件（分号分隔）<input value={value.satisfied_conditions?.join(";") || ""} onChange={e => patch({satisfied_conditions: e.target.value.split(";").filter(Boolean)})}/></label>
      <label>解释版本<select value={value.interpretation || "reanalysis"} onChange={e => patch({interpretation: e.target.value as QuerySpec["interpretation"]})}><option value="reanalysis">以当前规则重分析</option><option value="recorded">限制为当时已记录注释</option></select></label>
    </div><p className="inline-note">预算：最多 3 条事实 / 3 条断言 / 8,000 字符；未知条件不会默认成立。</p>
    <Raw value={value} title="将发送的结构化参数"/><button className="primary-button full" disabled={busy || !value.subject.trim() || !value.known_as_of} onClick={confirm}>确认并执行查询</button>
  </section></div>;
}

export function GraphDetail({graph, edgeId, close, onEvidence}: {graph: GraphView; edgeId: string; close: () => void; onEvidence: (id: string) => void}) {
  const edge = graph.edges.find(e => e.id === edgeId);
  if (!edge) return null;
  return <aside className="detail-panel glass"><div className="panel-top"><h2>图关系证据</h2><button className="icon-button" onClick={close}><Icon name="close"/></button></div>
    <p>{edge.subject} — {edge.predicate} → {edge.object}</p><p>状态：{label(edge.state_status)}</p><p>时间：{label(edge.temporal_status)}</p><p>条件：{label(edge.condition_status)}</p><p>支持类型：{edge.kind}</p>
    {edge.assertion_ids.map(id => <button className="secondary-button full" key={id} onClick={() => onEvidence(id)}>查看来源断言 {id.slice(-6)}</button>)}<Raw value={edge}/></aside>;
}
