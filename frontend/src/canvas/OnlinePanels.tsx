import { useEffect, useState } from "react";
import { Icon } from "./Icon";
import { label, terminal, type Event, type Run, type MemoryItem, type GraphView, type QuerySpec } from "./api";
import { actionLabel, factTitle, factQualifiers, predicateLabel, record, rows, text } from "./presentation";
import { EventArtifact } from "./EventArtifact";

export function Raw({value, title = "完整记录"}: {value: unknown; title?: string}) {
  return <details className="online-raw"><summary>{title}</summary><pre>{JSON.stringify(value, null, 2)}</pre></details>;
}
export function EvidenceDetail({item, close}: {item: MemoryItem; close: () => void}) {
  const m = item.assertion.memory, r = item.state_resolution;
  return <aside className="detail-panel glass" aria-label="记忆详情">
    <div className="panel-top"><span className="eyebrow">MEMORY · 保存的断言</span><button className="icon-button" onClick={close} aria-label="关闭详情"><Icon name="close" /></button></div>
    <h2>{factTitle(item.assertion)}</h2><p className="inline-note">由保存字段生成的展示描述，原断言与原文保持不变。</p><div className="triple"><span>{m.subject}</span><small>{predicateLabel(m.predicate)}</small><span>{m.object}</span></div>
    <section><h3>记忆与时间资格</h3><p>{label(item.memory_status || "pending")} · {label(item.temporal_status || "unknown")}</p><p className="inline-note">已记住表示陈述被接纳，不表示所有日期都成立。图中的实线表示来源关联，不是连续有效的证明。</p></section>
    <section><h3>模态与条件</h3><p>{label(m.modality)} · {item.assertion.polarity === "affirmed" ? "肯定断言" : item.assertion.polarity === "negated" ? "否定断言" : "极性未知"}</p><p>{m.condition || (item.assertion.condition_scope === "unknown" ? "条件未知" : "无显式条件")}</p><div className="online-chips">{factQualifiers(item.assertion).map(q => <span key={q}>{q}</span>)}</div></section>
    {!!item.corrections?.length && <section><h3>更正请求 · 尚未确认</h3>{item.corrections.map((c, i) => <div key={i}><blockquote>{c.evidence}</blockquote><p>{c.subject_changed && "新旧主体不同；"}{c.modality_changed && "新旧模态不同；"}原策略未接受替代，旧值存在更正请求。此提示不等于新值已成立。</p><small>{c.episode_id}</small></div>)}</section>}
    <section><h3>时间角色</h3><dl><dt>系统获知</dt><dd>{item.assertion.known_at}</dd><dt>消息参照</dt><dd>{item.source.recorded_at}</dd>
      <dt>原有效边界</dt><dd>{m.valid_from || "未知"} → {m.valid_to || "未知"}</dd><dt>观察时间</dt><dd>{item.annotation?.observed_at || "未记录"}</dd>
      <dt>明确日期</dt><dd>{item.annotation?.asserted_on || item.annotation?.asserted_start || "未记录"}</dd>
      <dt>证据覆盖</dt><dd>{item.annotation?.coverage_start || "未知"} → {item.annotation?.coverage_through || "未知"}</dd></dl><p className="inline-note">观察与原存储边界不能自动证明连续有效。</p></section>
    <section><h3>存储动作</h3>{item.storage_actions.length ? item.storage_actions.map((a, i) => <p key={i}><span className="action-badge">{a.event.action}</span>{a.event.reason}</p>) : <p>未记录存储动作；不等同于 IGNORE 或 CONFIRM。</p>}</section>
    <section><h3>本次视图的共享裁定</h3><p>{r ? label(r.status) + (r.value ? " · " + r.value : "") : "此断言没有可用的单值事实裁定"}</p>{r && <Raw value={r} title="裁定依据与信息缺口" />}</section>
    <section><h3>来源原文 · {item.source_count || 1} 次</h3>{(item.sources || [item.source]).map(s => <div key={s.episode_id}><small>{s.episode_id} · {s.recorded_at}</small><blockquote>{s.source_text}</blockquote></div>)}<p>代表断言引用：{item.assertion.evidence.evidence_text}</p><p className="inline-note">仅汇总已被存储链路合并的同一记忆；每条来源断言仍保留在完整记录中。</p></section>
    <Raw value={item} />
  </aside>;
}

const stages: Record<string, string> = {run: "运行", source: "原文留存", source_checkpoint: "来源检查",
  interpretation: "理解问题", evidence: "证据校验与汇总", answer: "生成回答",
  extraction: "抽取与校验", assertions: "断言留存", embedding: "语义检索", retrieval: "候选检索",
  relations: "关系分析", preparation: "写入准备", policy: "写入策略", storage: "事务结果",
  state: "状态裁定", graph: "图谱投影", chat: "模型调用", model_attempt: "响应校验", pipeline: "处理链路", query: "查询与证据"};
export function EventFlow({run, events, connection, onClose, onEvidence, visibleIds, executionMode}: {
  run: Run; events: Event[]; connection: string; onClose: () => void; onEvidence: (id: string) => void;
  visibleIds: string[]; executionMode: "mock" | "live";
}) {
  const [expanded, setExpanded] = useState(false), [cursor, setCursor] = useState<number | null>(null);
  useEffect(() => { setCursor(null); setExpanded(!terminal(run.status)); }, [run.id]);
  useEffect(() => { if (terminal(run.status)) setExpanded(false); }, [run.status]);
  const index = cursor === null ? events.length - 1 : Math.min(cursor, events.length - 1);
  const selected = events[index];
  const status = [...new Map(events.slice(0, index + 1).filter(e => e.stage !== "run").map(e => [e.stage, e])).values()];
  const assertions = rows(run.result?.assertions);
  const actions = rows(run.result?.storage_actions).map(a => text(record(a.event).action));
  const sourceRecorded = events.slice(0, index + 1).some(e => e.stage === "source" && e.status === "completed");
  return <section className="processing glass online-processing" aria-label="真实运行数据流">
    <div className="processing-header"><button className="text-link" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}><Icon name="graph" size={16}/><strong>{label(run.status)}</strong> · 数据流 <Icon name="chevron" size={13}/></button>
      <small>{executionMode === "live" ? "真实模型链路" : "联调 Mock"} · {connection} · {events.length} 个事件</small><button className="icon-button" onClick={onClose} aria-label="收起运行" disabled={!terminal(run.status)}><Icon name="close" size={14}/></button></div>
    {run.kind === "message" && <div className="online-input-receipt"><span>{sourceRecorded ? "原文已留存" : "输入待处理"}</span><p title={run.request.text}>{run.request.text}</p></div>}
    {run.kind === "message" && terminal(run.status) && cursor === null && <div className="online-write-receipt">
      {run.status === "succeeded" ? <><span>{assertions.length} 条已留存断言</span><div className="online-chips">{Object.entries(actions.reduce<Record<string, number>>((counts, a) => ({...counts, [a]: (counts[a] || 0) + 1}), {})).map(([a, count]) => <span key={a} className={"action-badge " + a}>{actionLabel(a)} {count}</span>)}</div>
        <div className="receipt-memories">{assertions.map((a, i) => <button key={text(a.assertion_id) || i} disabled={!visibleIds.includes(text(a.assertion_id))} onClick={() => onEvidence(text(a.assertion_id))} title={[factTitle(a), ...factQualifiers(a)].join(" · ")}><Icon name="book" size={13}/>{label(text(record(a.memory).modality))}{a.polarity === "negated" && " · 否定"}：{factTitle(a)}<Icon name="arrow" size={13}/></button>)}</div></>
        : <span>本次{label(run.status)}；原文与已留存断言可在来源审查中查看，不能视为完整成功。</span>}
    </div>}
    {expanded && <div className="online-flow-content">
      <div className="online-stages">{status.map(e => <button key={e.stage} className={"online-stage " + (e.status === "running" && (terminal(run.status) || cursor !== null) ? "recorded-running" : e.status)} onClick={() => setCursor(events.findIndex(v => v.seq === e.seq))}>
        <span>{e.status === "failed" ? "!" : e.status === "skipped" ? "—" : e.status === "running" ? "◌" : ["completed", "succeeded"].includes(e.status) ? "✓" : "·"}</span>{stages[e.stage] || e.stage}<small>{e.status === "running" && terminal(run.status) && cursor === null ? "未记录结束" : label(e.status)}</small></button>)}</div>
      <div className="online-playback"><button onClick={() => setCursor(cursor === null ? index : null)}>{cursor === null ? "暂停展示" : "跟随事件"}</button><button disabled={index <= 0} onClick={() => setCursor(index - 1)}>上一步</button><button disabled={index >= events.length - 1} onClick={() => setCursor(index + 1)}>下一步</button><small>仅控制浏览，不暂停后端执行</small></div>
      <p className="flow-order-note">阶段按首次出现排列；下方逐条事件保留执行顺序、重试和跳过。未记录的步骤不会补造。</p>
      <select className="event-selector" aria-label="选择运行事件" value={index} onChange={e => setCursor(Number(e.target.value))}>{events.map((e, i) => <option key={e.seq} value={i}>#{e.seq} {stages[e.stage] || e.stage} · {label(e.status)}</option>)}</select>
      {selected && <div className="online-event"><strong>#{selected.seq} {stages[selected.stage] || selected.stage} · {label(selected.status)}</strong><time>{selected.occurred_at}</time>
        <EventArtifact event={selected}/><Raw value={selected.artifact} title="原始事件产物（JSON）"/></div>}
    </div>}
  </section>;
}

export function ResultPanel({run, close, onEvidence}: {run: Run; close: () => void; onEvidence: (id: string) => void}) {
  const r = run.result;
  if (!r) return null;
  const detail = r.answer_detail;
  const evidence = r.evidence_bundle?.evidence.map(e => ({assertion: e.assertion || e.record || {}, source: e.source})) || r.evidence || [];
  const paths = r.result?.paths || [], query = r.query || run.request.query;
  const resolved = r.decision?.resolution;
  const legacyAnswer = r.kind === "state" && resolved?.status === "supported" && resolved.value && run.request.query
    ? (run.request.query.mode === "strict_history" ? "该日证据支持：" : "最新已知：") + factTitle({
      subject: run.request.query.subject, predicate: run.request.query.predicate, object: resolved.value,
      condition: run.request.query.condition, modality: "current_fact"}) : r.answer || label(run.status);
  return <aside className="answer-panel glass online-answer" aria-label="查询结果">
    <div className="panel-top"><span className="eyebrow">保存的查询结果 · online-v1</span><button className="icon-button" onClick={close} aria-label="关闭答案"><Icon name="close"/></button></div>
    <h2 style={{whiteSpace: "pre-wrap"}}>{detail?.text || legacyAnswer}</h2><p>{label(detail?.status || r.status || run.status)}</p>
    {detail && <p className="inline-note">{detail.model_used ? "基于本次证据的模型回答" : detail.mode === "deterministic_fallback" ? "回答模型失败，以下为本地证据回退" : detail.mode === "clarification" ? "请补充说明后重新提问" : "本地证据摘要"}</p>}
    {detail?.fallback_reason && <p role="alert">{detail.fallback_reason} {detail.error_code || ""}</p>}
    <p className="muted">本结果获知截止：{query?.known_as_of || run.request.known_as_of}<br/>模式：{query?.mode || "问题解析"} {query?.valid_on || ""}</p>
    <div className="online-chips">{detail?.citations.map(id => <button key={id} onClick={() => onEvidence(id)}>引用 {id.slice(-6)}</button>)}</div>
    {r.error && <p role="alert">{r.error.category} · {r.error.code}</p>}
    {(detail?.gaps || r.gaps)?.map(gap => <p key={gap} className="inline-note">{gap}</p>)}
    {evidence.map(e => <section key={String(e.assertion.assertion_id)}><h3>{factTitle(e.assertion)}</h3><button className="text-link" onClick={() => onEvidence(String(e.assertion.assertion_id))}>在记忆空间查看</button><blockquote>{e.source.source_text}</blockquote><small>{e.source.episode_id}</small></section>)}
    {paths.map((p, i) => <section key={i}><h3>路径 {i + 1} · {label(p.status)}</h3>{p.steps.map((s, j) => {
      const edge = r.graph?.edges.find(e => e.id === s.edge_id);
      return <p key={j}>{edge ? edge.subject + " — " + predicateLabel(edge.predicate) + " → " + edge.object : s.edge_id}{s.reversed && "（逆向遍历）"}</p>;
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
      {value.kind === "state" ? <label>关系<select value={value.predicate || ""} onChange={e => patch({predicate: e.target.value})}>{single.map(p => <option key={p} value={p}>{predicateLabel(p)} · {p}</option>)}</select></label> : <>
        <label>目标（可留空）<input value={value.target || ""} onChange={e => patch({target: e.target.value || null})}/></label>
        <label>关系范围<select value={value.predicates?.[0] || ""} onChange={e => patch({predicates: e.target.value ? [e.target.value] : []})}><option value="">全部已配置事实关系</option>{Object.keys(predicates).map(p => <option key={p} value={p}>{predicateLabel(p)} · {p}</option>)}</select></label>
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
    <p>{edge.subject} — {predicateLabel(edge.predicate)} → {edge.object}</p><small>原关系标识：{edge.predicate}</small><p>状态：{label(edge.state_status)}</p><p>时间：{label(edge.temporal_status)}</p><p>条件：{label(edge.condition_status)}</p><p>支持类型：{label(edge.kind)}</p>{edge.kind === "assertion_reference" && <p className="inline-note">这是记忆与主体 / 对象的来源关联，不是已经证明在某日成立的推理路径。</p>}
    {edge.assertion_ids.map(id => <button className="secondary-button full" key={id} onClick={() => onEvidence(id)}>查看来源断言 {id.slice(-6)}</button>)}<Raw value={edge}/></aside>;
}
