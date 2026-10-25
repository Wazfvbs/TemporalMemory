import { useCallback, useEffect, useRef, useState } from "react";
import { MemoryCanvas } from "./MemoryCanvas";
import { Icon } from "./Icon";
import { EvidenceDetail, EventFlow, ResultPanel, DraftForm, GraphDetail, Raw } from "./OnlinePanels";
import { api, ApiError, graphParams, label, localTime, terminal, type Session, type Capabilities, type MemoryItem,
  type GraphView, type QuerySpec, type Draft, type Run, type Accepted, type Source } from "./api";
import { useRun } from "./useRun";
import { DevScenarios } from "./DevScenarios";
import { ExperienceMode } from "./ExperienceMode";
import { factTitle, runFailure, rows, text as fieldText } from "./presentation";
import type { Memory, Mode, Action } from "./model";

type Pending = {sid: string; kind: "messages" | "queries"; body: Record<string, unknown>};
const pendingKey = "tm-online-pending-v1";
const isDebugSession = (s: Session) => s.mode === "mock";
function readPending(): Pending | null {
  try { return JSON.parse(sessionStorage.getItem(pendingKey) || "null"); } catch { return null; }
}
function card(item: MemoryItem): Memory {
  const m = item.assertion.memory, r = item.state_resolution, a = item.annotation;
  const chosen = r?.status === "supported" && r.value === m.object && r.assertion_ids.includes(item.id);
  const old = item.memory_status ? item.memory_status === "superseded" : !!r && r.request.mode === "latest_known" && r.status === "supported" && !chosen;
  const kind = m.modality.includes("plan") ? "plan" : m.modality === "preference" ? "preference" :
    item.assertion.content_status !== "explicit" || m.modality === "hypothesis" ? "uncertain" : "fact";
  return {id: item.id, subject: m.subject, predicate: m.predicate, object: m.object,
    title: factTitle(item.assertion), kind, recorded: item.assertion.known_at,
    condition: m.condition || undefined, serverEvidence: item.assertion.evidence.evidence_text,
    observed: a?.observed_at || a?.asserted_on || a?.asserted_start || undefined,
    valid: a?.coverage_start && a.coverage_through ? [a.coverage_start, a.coverage_through] : undefined,
    sources: (item.sources || [item.source]).map(s => ({id: s.episode_id, text: s.source_text, recorded: s.recorded_at})),
    action: (item.storage_actions.at(-1)?.event.action as Action) || "未记录",
    reason: item.storage_actions.at(-1)?.event.reason || "已留存断言，存储动作未记录",
    serverKind: label(m.modality) + (item.assertion.polarity === "negated" ? " · 否定" : "") + (m.condition ? " · 有条件" : ""),
    serverHistorical: old, serverSupported: item.memory_status ? item.memory_status === "recorded" : chosen,
    serverStatus: item.memory_status ? label(item.memory_status) + (item.source_count && item.source_count > 1 ? " · " + item.source_count + " 次来源" : "") : old ? "未选入最新状态" : chosen ? (r?.request.mode === "strict_history" ? "该日有证据支持" : "最新已知 · 有支持") :
      r ? (r.status === "supported" ? "未选作本次支持证据" : label(r.status)) : "可见断言 · 有效性未裁定"};
}

export default function OnlineApp({experience = "live"}: {experience?: "scenarios" | "live"}) {
  const sessionKey = "tm-online-session-v1" + (experience === "scenarios" ? ":scenarios" : "");
  const [caps, setCaps] = useState<Capabilities | null>(null), [sessions, setSessions] = useState<Session[]>([]);
  const [showDebugSessions, setShowDebugSessions] = useState(false);
  const visibleSessions = sessions.filter(s => showDebugSessions || !isDebugSession(s));
  const [sid, setSid] = useState(""), [mode, setMode] = useState<Mode>("space");
  const [items, setItems] = useState<MemoryItem[]>([]), [graph, setGraph] = useState<GraphView | null>(null);
  const [sources, setSources] = useState<Source[]>([]), [runs, setRuns] = useState<Run[]>([]);
  const [selected, setSelected] = useState<string | null>(null), [edgeId, setEdgeId] = useState<string | null>(null);
  const [focusId, setFocusId] = useState<string | null>(null), [filter, setFilter] = useState("all"), [search, setSearch] = useState("");
  const [inputKind, setInputKind] = useState<"write" | "query">("write"), [text, setText] = useState("");
  const [recorded, setRecorded] = useState(""), [cutoff, setCutoff] = useState(""), [known, setKnown] = useState("");
  const [strict, setStrict] = useState(false), [date, setDate] = useState("2026-05-13");
  const [conditions, setConditions] = useState(""), [axis, setAxis] = useState<"record" | "valid">("record");
  const [graphPredicate, setGraphPredicate] = useState("");
  const [settings, setSettings] = useState(false), [history, setHistory] = useState(false), [presets, setPresets] = useState(false);
  const [devScenarios, setDevScenarios] = useState(experience === "scenarios"), [sampleId, setSampleId] = useState("");
  const [newSession, setNewSession] = useState(false), [sessionTitle, setSessionTitle] = useState("我的记忆空间");
  const [newMode, setNewMode] = useState<"mock" | "live">("live");
  const [reduced, setReduced] = useState(() => matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [error, setError] = useState(""), [loading, setLoading] = useState(false), [posting, setPosting] = useState(false);
  const [pending, setPending] = useState<Pending | null>(readPending);
  const [runId, setRunId] = useState<string | null>(null), [showAnswer, setShowAnswer] = useState(true);
  const [draft, setDraft] = useState<QuerySpec | null>(null), [draftNote, setDraftNote] = useState("");
  const {run, events, connection} = useRun(runId);
  const requestLock = useRef(false), version = useRef(0), currentSid = useRef(sid);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const session = sessions.find(s => s.id === sid);
  const busy = posting || !!(run && !terminal(run.status)) || runs.some(r => !terminal(r.status));
  currentSid.current = sid;
  const report = (e: unknown) => setError(e instanceof Error ? e.message : String(e));

  const loadSessions = useCallback(async () => {
    const [cap, list] = await Promise.all([api<Capabilities>("/capabilities"), api<{items: Session[]}>("/sessions")]);
    setCaps(cap); setSessions(list.items);
    setNewMode("live");
    return list.items;
  }, []);
  useEffect(() => {
    let disposed = false;
    void loadSessions().then(list => {
      if (disposed) return;
      const preferred = localStorage.getItem(sessionKey);
      const visible = list.filter(s => !isDebugSession(s));
      setSid(visible.find(s => s.id === preferred)?.id || visible[0]?.id || "");
    }).catch(e => { if (!disposed) report(e); });
    return () => { disposed = true; };
  }, [loadSessions]);

  const refresh = useCallback(async (identity: string) => {
    const ticket = ++version.current;
    setLoading(true); setItems([]); setGraph(null); setSources([]); setSelected(null); setEdgeId(null);
    try {
      const clock = await api<{server_time: string}>("/health");
      const boundary = cutoff ? new Date(cutoff).toISOString() : clock.server_time;
      const query: QuerySpec = {kind: "graph", subject: "user", mode: strict ? "strict_history" : "latest_known",
        known_as_of: boundary, valid_on: strict ? date : null, satisfied_conditions: conditions.split(";").filter(Boolean),
        predicates: graphPredicate ? [graphPredicate] : [], max_hops: 2, interpretation: "reanalysis"};
      const params = graphParams(query);
      const [memory, projected, messages, history] = await Promise.all([
        api<{items: MemoryItem[]; memories?: MemoryItem[]}>("/sessions/" + identity + "/memories?" + params),
        api<GraphView>("/sessions/" + identity + "/graph?" + params + "&view=browse"),
        api<{items: Source[]}>("/sessions/" + identity + "/messages?known_as_of=" + encodeURIComponent(boundary)),
        api<{items: Run[]}>("/sessions/" + identity + "/runs"),
      ]);
      if (ticket !== version.current || currentSid.current !== identity) return;
      setItems(memory.memories || memory.items); setGraph(projected); setSources(messages.items); setRuns(history.items); setKnown(boundary);
    } catch (e) { if (ticket === version.current) report(e); }
    finally { if (ticket === version.current) setLoading(false); }
  }, [cutoff, strict, date, conditions, graphPredicate]);

  useEffect(() => {
    setShowAnswer(false);
    if (sid) { localStorage.setItem(sessionKey, sid); void refresh(sid); }
    return () => { version.current++; };
  }, [sid, refresh]);
  useEffect(() => {
    setRunId(null); setDraft(null); setRuns([]); setText(""); setError(""); setSampleId(""); setRecorded("");
    setItems([]); setGraph(null); setSources([]); setSelected(null); setEdgeId(null);
    if (!sid) return;
    let disposed = false;
    void api<{items: Run[]}>("/sessions/" + sid + "/runs").then(({items}) => {
      if (disposed) return;
      setRuns(items);
      setRunId(items.find(r => !terminal(r.status))?.id || null);
    }).catch(report);
    return () => { disposed = true; };
  }, [sid]);
  const completed = useRef("");
  useEffect(() => {
    if (run?.result && terminal(run.status) && run.id !== completed.current && run.session_id === sid) {
      completed.current = run.id; void refresh(sid);
      setShowAnswer(run.kind === "query");
    }
  }, [run, sid, refresh]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") { setSelected(null); setEdgeId(null); setSettings(false); setHistory(false); setDraft(null); setNewSession(false); setPresets(false); setDevScenarios(false); requestAnimationFrame(() => inputRef.current?.focus()); }
      if (e.key === "Tab") {
        const modal = document.querySelector('[aria-modal="true"]');
        const fields = modal?.querySelectorAll<HTMLElement>('button:not(:disabled),input,select,textarea,summary');
        if (fields?.length && ((!e.shiftKey && document.activeElement === fields[fields.length - 1]) || (e.shiftKey && document.activeElement === fields[0]))) {
          e.preventDefault(); fields[e.shiftKey ? fields.length - 1 : 0].focus();
        }
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); inputRef.current?.focus(); }
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);

  async function createSession() {
    if (requestLock.current) return;
    requestLock.current = true; setPosting(true); setError("");
    try {
      const created = await api<Session>("/sessions", {title: sessionTitle, mode: newMode});
      setSessions(old => [...old, created]); setSid(created.id); setNewSession(false); setCutoff(""); setStrict(false);
    } catch (e) { report(e); }
    finally { requestLock.current = false; setPosting(false); }
  }
  function savePending(value: Pending | null) {
    setPending(value);
    if (value) sessionStorage.setItem(pendingKey, JSON.stringify(value)); else sessionStorage.removeItem(pendingKey);
  }
  async function send(job: Pending) {
    if (requestLock.current) return;
    requestLock.current = true; setPosting(true); setError(""); savePending(job);
    try {
      const accepted = await api<Accepted>("/sessions/" + job.sid + "/" + job.kind, job.body);
      savePending(null);
      if (currentSid.current === job.sid) {
        setRunId(accepted.run_id); setText(""); setDraft(null); setSelected(null); setEdgeId(null); setShowAnswer(true);
        if (job.kind === "messages") {setRecorded(""); setSampleId("");}
        setRuns(old => [...old.filter(r => r.id !== accepted.run_id), {id: accepted.run_id, session_id: job.sid,
          kind: job.kind === "messages" ? "message" : "query", status: accepted.status, request: {}, created_at: "", result: null}]);
      }
    } catch (e) {
      if (e instanceof ApiError && e.status < 500) savePending(null);
      report(e);
    } finally { requestLock.current = false; setPosting(false); }
  }
  async function submit() {
    if (!sid || !text.trim() || busy || pending || loading) return;
    if (inputKind === "write") {
      const fixture = caps?.fixtures.find(f => f.text === text);
      const body: Record<string, unknown> = {idempotency_key: crypto.randomUUID(), text};
      if (session?.mode === "mock" && fixture) body.fixture_id = fixture.id;
      if (recorded) body.recorded_at = new Date(recorded).toISOString();
      await send({sid, kind: "messages", body});
    } else {
      setPosting(true); setError("");
      try {
        const response = await api<Draft>("/sessions/" + sid + "/query-drafts", {question: text, known_as_of: known});
        const spec = response.query || {kind: "state", subject: "user", predicate: caps?.state_predicates[0],
          mode: "latest_known", known_as_of: known} as QuerySpec;
        setDraft({...spec, mode: strict ? "strict_history" : "latest_known", valid_on: strict ? date : null, reference_at: null,
          satisfied_conditions: conditions.split(";").filter(Boolean)});
        setDraftNote(response.status === "needs_input" ? "该问法暂不支持，请自行补充结构化参数。 " + response.gaps.join(" · ") : "尚未执行查询。请核对范围、日期和获知截止。");
      } catch (e) { report(e); } finally { setPosting(false); }
    }
  }
  const select = useCallback((id: string | null) => { setSelected(id); setEdgeId(null); }, []);
  function locate(id: string) {
    const memory = items.find(i => i.id === id || i.assertion_ids?.includes(id));
    if (!memory) { setError("该证据不在当前画布的获知范围内；保存的完整结果可在运行审查中查看。"); return; }
    setMode("space"); setFilter("all"); setSearch(""); select(memory.id); setFocusId(memory.id); setHistory(false);
  }
  function exportData() {
    const blob = new Blob([JSON.stringify({protocol: "online-ui-v1", session, known_as_of: known, items, graph, sources, run, events}, null, 2)], {type: "application/json"});
    const url = URL.createObjectURL(blob), a = document.createElement("a"); a.href = url; a.download = "TemporalMemory-online.json"; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const memories = items.map(card).filter(m => (filter === "all" || (filter === "current" && m.serverSupported) ||
    (filter === "history" && m.serverHistorical) || (filter === "uncertain" && !m.serverSupported && !m.serverHistorical)) &&
    (!search || (m.title + m.predicate).toLowerCase().includes(search.toLowerCase())));
  const chosen = items.find(i => i.id === selected);
  const displayedIds = new Set(memories.map(m => m.id));
  const memoryIds = new Set(items.filter(i => displayedIds.has(i.id)).flatMap(i => i.assertion_ids || [i.id]));
  const graphEdges = graph?.edges.filter(e => e.assertion_ids.some(id => memoryIds.has(id))) || [];
  const graphNodeIds = new Set(graphEdges.flatMap(e => [e.source, e.target]));
  const visibleGraph = graph ? {...graph, edges: graphEdges, nodes: graph.nodes.filter(n => graphNodeIds.has(n.id))} : null;
  const entity = graph?.nodes.find(n => n.id === selected && n.kind !== "memory");
  const highlightedAssertions = run?.kind === "message" ? rows(run.result?.assertions).map(a => fieldText(a.assertion_id))
    : run?.result?.decision?.resolution.assertion_ids || [];
  const highlights = items.filter(i => (i.assertion_ids || [i.id]).some(id => highlightedAssertions.includes(id))).map(i => i.id);
  const title = mode === "space" ? "记忆，在这里生长。" : mode === "timeline" ? "沿着时间，重新理解。" : "每一次关联，都有依据。";

  return <div className={"memory-app online-app " + (reduced ? "reduce-motion" : "")}>
    <header className="topbar"><div className="brand-group"><a className="brand" href="/"><span className="brand-mark"><i/><i/><i/></span><span>Temporal<span className="brand-light">Memory</span></span></a><ExperienceMode value={experience} disabled={busy || !!pending}/></div>
      <nav className="mode-nav" aria-label="画布模式">{([{id: "space", name: "Memory Space", icon: "space"}, {id: "timeline", name: "Timeline", icon: "time"}, {id: "graph", name: "Knowledge Graph", icon: "graph"}] as const).map(m =>
        <button data-mode={m.id} key={m.id} className={mode === m.id ? "active" : ""} onClick={() => {setMode(m.id); select(null);}}><Icon name={m.icon} size={16}/><span>{m.name}</span></button>)}</nav>
      <div className="header-actions"><select aria-label="选择在线会话" value={sid} onChange={e => setSid(e.target.value)} disabled={posting}>{!sid && <option value="">请选择会话</option>}{visibleSessions.map(s => <option key={s.id} value={s.id}>{s.title} · {s.mode}</option>)}</select>
        <button className="icon-button" aria-label="新建会话" disabled={!caps || posting} onClick={() => setNewSession(true)}><Icon name="plus"/></button>
        <span className="simulation-status"><i/>{session ? (session.mode === "live" ? "真实模型" : "后端联调 Mock") : caps?.live_enabled ? "真实服务已启用" : "真实服务未启用"}</span>
        <button className="icon-button" aria-label="运行与来源记录" onClick={() => setHistory(!history)}><Icon name="source"/></button>
        <button className="icon-button" aria-label="打开设置" onClick={() => setSettings(!settings)}><Icon name="settings"/></button></div>
    </header>
    <main className={"workspace mode-" + mode}>
      <div className="workspace-heading"><div><div className="eyebrow section-kicker"><span/>{experience === "scenarios" ? "S1–S7 · DEV DIALOGUES" : "YOUR LIVING MEMORY"}</div><h1>{title}</h1><p>{experience === "scenarios" ? "选择开发集原文，逐条交给真实模型处理。" : "自由输入你的对话，保留每条记忆的原文与判断依据。"}</p></div><div className="workspace-meta">{items.length} 条记忆 · {loading ? "正在读取…" : "已同步"}</div></div>
      <div className="canvas-toolbar"><div className="filter-pills">{[["all", "全部记忆"], ["current", "已记住"], ["history", "已退出最新"], ["uncertain", "待处理"]].map(([id, text]) => <button key={id} className={filter === id ? "active" : ""} onClick={() => setFilter(id)}>{text}</button>)}</div>
        <div className="canvas-context"><input className="search-input" aria-label="搜索记忆内容" placeholder="搜索记忆…" value={search} onChange={e => setSearch(e.target.value)}/><button className="text-link" onClick={() => setSettings(true)}>{strict ? "严格历史 · " + date : "最新已知"} · {cutoff ? "指定获知截止" : "最新获知"}</button><button className="icon-button" aria-label="刷新数据" disabled={!sid || loading} onClick={() => void refresh(sid)}><Icon name="reset" size={16}/></button></div>
      </div>
      <div className="canvas-area"><MemoryCanvas key={sid} memories={memories} relations={[]} mode={mode} selected={selected} onSelect={select}
        onRelation={r => {setEdgeId(r.id); setSelected(null);}} highlights={showAnswer ? highlights : []} strict={strict} date={date} axis={axis}
        draft={null} stage={0} reduced={reduced} focusId={focusId} online serverGraph={visibleGraph}/></div>
      <div className="canvas-legend"><span><i className="legend-line"/>记忆与实体的来源关联</span><span><i className="legend-line dashed"/>{strict ? "待处理 / 该日依据不足" : "有待处理事项"}</span><span className="legend-hint">{graph?.incomplete ? "子图已达展示上限，可按关系筛选" : "浏览全部记忆 · 回答另行校验时间与预算"}</span></div>
      {!sid && <div className="online-welcome glass"><h2>{experience === "scenarios" ? "开始一轮对话测试" : "开始你的记忆空间"}</h2><p>{caps?.live_enabled ? (experience === "scenarios" ? "为每组样例新建会话，逐条填入并发送。" : "新建真实模型会话，输入自己的对话。") : "此入口需要真实服务，请用启动脚本的 -Live 参数打开；模拟数据模式无需模型。"}</p><button className="primary-button" disabled={!caps} onClick={() => setNewSession(true)}>新建会话</button><a href="/?app=demo">返回模拟数据</a></div>}
      {chosen && <EvidenceDetail item={chosen} close={() => select(null)}/>}
      {entity && <aside className="detail-panel glass"><div className="panel-top"><h2>{entity.label}</h2><button className="icon-button" onClick={() => select(null)} aria-label="关闭详情"><Icon name="close"/></button></div><p>当前图范围内的事实边</p>{graph?.edges.filter(e => e.source === entity.id || e.target === entity.id).map(e => <button className="secondary-button full" key={e.id} onClick={() => {setEdgeId(e.id); setSelected(null);}}>{e.subject} — {e.predicate} → {e.object}</button>)}</aside>}
      {edgeId && graph && <GraphDetail graph={graph} edgeId={edgeId} close={() => setEdgeId(null)} onEvidence={locate}/>}
      {run?.kind === "query" && run.result && showAnswer && !selected && !edgeId && <ResultPanel run={run} close={() => setShowAnswer(false)} onEvidence={locate}/>}
    </main>
    <div className="interaction-dock">
      {experience === "scenarios" && devScenarios && <DevScenarios live={!!caps?.live_enabled} busy={busy || !!pending} close={() => setDevScenarios(false)} create={id => {
        setSessionTitle(id + " · 新一轮测试"); setNewMode("live"); setNewSession(true); setDevScenarios(false);
      }} choose={event => {
        if (session?.mode !== "live") {setError("请先为该样例新建真实模型会话。"); return;}
        const value = new Date(event.recorded_at);
        setRecorded(new Date(value.getTime() - value.getTimezoneOffset() * 60000).toISOString().slice(0, 23));
        setSampleId(event.event_id); setInputKind("write"); setText(event.text); setDevScenarios(false); inputRef.current?.focus();
      }}/>}
      {error && <div className="online-error glass" role="alert"><span>! {error}</span><button onClick={() => setError("")} aria-label="关闭提示">×</button></div>}
      {caps && !caps.memory_space_version && <div className="online-error glass">当前后端尚未加载新版记忆视图，请在运行结束后重启后端。</div>}
      {pending && !posting && <div className="online-error glass"><span>请求结果未确认。可用原幂等键重试，不创建重复运行。</span><button disabled={posting} onClick={() => void send(pending)}>重试原请求</button><button onClick={() => {savePending(null); if (sid) void refresh(sid);}}>仅放弃本地重试</button></div>}
      {run && <EventFlow run={run} events={events} connection={connection} onClose={() => setRunId(null)} onEvidence={locate}
        visibleIds={items.flatMap(i => i.assertion_ids || [i.id])} executionMode={session?.mode || "mock"}/>}
      {run?.result?.error && <div className="online-error glass" role="alert">{runFailure(run.result.error)}</div>}
      {presets && session?.mode === "mock" && showDebugSessions && <div className="preset-menu glass"><div className="preset-heading"><span className="eyebrow">{inputKind === "write" ? "后端预置原文 · 不是实验 Gold" : "先生成草稿，确认后查询"}</span><button className="icon-button" aria-label="关闭示例" onClick={() => setPresets(false)}><Icon name="close"/></button></div><div className="query-presets">
        {(inputKind === "write" ? caps?.fixtures.map(f => f.text) || [] : ["我现在住哪里", "我喜欢哪些编程语言", "我与 Python 有什么关联"]).map(t => <button key={t} onClick={() => {setText(t); setPresets(false); inputRef.current?.focus();}}>{t}<Icon name="arrow" size={14}/></button>)}</div></div>}
      <form className="composer glass" onSubmit={e => {e.preventDefault(); void submit();}}>
        <div className="composer-top"><div className="composer-tabs"><button type="button" className={inputKind === "write" ? "active" : ""} onClick={() => {setInputKind("write"); setText("");}}>＋ 新增记忆</button><button type="button" className={inputKind === "query" ? "active" : ""} onClick={() => {setInputKind("query"); setText("");}}>⌕ 查询记忆</button></div>
          <div className="composer-data-actions">{session?.mode === "mock" && showDebugSessions && <button type="button" className="example-trigger" onClick={() => setPresets(!presets)}>联调示例</button>}{experience === "scenarios" && <button type="button" className="example-trigger" onClick={() => {setDevScenarios(!devScenarios); setPresets(false);}}><Icon name="spark" size={13}/>开发集对话</button>}</div></div>
        {sampleId && inputKind === "write" && <div className="sample-context">参考样例：{sampleId}（文本可编辑） · 消息参照时间：{recorded.replace("T", " ")}<button type="button" onClick={() => {setSampleId(""); setRecorded("");}}>清除参照时间</button></div>}
        <div className="composer-input"><textarea ref={inputRef} rows={1} aria-label={inputKind === "write" ? "输入新的记忆" : "输入查询问题"} maxLength={inputKind === "write" ? 8000 : 2000} value={text} onChange={e => setText(e.target.value)} placeholder={inputKind === "write" ? "此刻，有什么值得记住？" : "你想从记忆中找到什么？"}
          onKeyDown={e => {if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {e.preventDefault(); void submit();}}}/>
          <button className="send-button" type="submit" disabled={!text.trim() || !sid || busy || !!pending || loading} aria-label={inputKind === "write" ? "发送到后端" : "生成查询草稿"}><Icon name={busy ? "time" : "send"} size={20}/></button></div>
        <div className="composer-footer"><span><i/>{session?.mode === "live" ? "真实模型 · 可能计费 · 每运行上限 " + caps?.call_limit_per_run + " 次调用" : "后端 Mock · 仅支持预置抽取 · 数据持久化"}</span><span>↵ 发送 <kbd>Ctrl K</kbd></span></div>
      </form><p className="dock-tagline">A living space for evolving memory.</p>
    </div>
    {settings && <><button className="popover-backdrop" aria-label="关闭设置浮层" onClick={() => setSettings(false)}/><aside className="settings-panel glass online-settings"><div className="panel-top"><h2>空间设置</h2><button className="icon-button" onClick={() => setSettings(false)} aria-label="关闭设置"><Icon name="close"/></button></div>
      <label>获知截止（留空为最新）<input aria-label="获知截止" type="datetime-local" step="0.001" value={cutoff} onChange={e => setCutoff(e.target.value)}/></label>
      <label className="toggle-row"><span>严格历史日期</span><input type="checkbox" checked={strict} onChange={e => setStrict(e.target.checked)}/></label>
      {strict && <label>事实日期<input type="date" aria-label="事实日期" value={date} onChange={e => setDate(e.target.value)}/></label>}
      <label>已满足的条件（分号分隔）<input value={conditions} onChange={e => setConditions(e.target.value)}/></label>
      <label>时间线排列<select value={axis} onChange={e => setAxis(e.target.value as "record" | "valid")}><option value="record">系统获知时间</option><option value="valid">有证据的时间角色</option></select></label>
      <p className="inline-note">图谱浏览展示本会话的记忆；起点、跳数与回答预算请在查询草稿中指定。</p>
      <p className="inline-note">当前模型输出上限：{caps?.generation_max_tokens ?? "未记录"} Token。启动参数 -MaxTokens 可显式调整；已有服务需重启后生效。</p>
      <label>图谱关系范围<select value={graphPredicate} onChange={e => setGraphPredicate(e.target.value)}><option value="">全部已配置事实关系</option>{Object.keys(caps?.predicates || {}).map(p => <option key={p}>{p}</option>)}</select></label>
      <label>新消息参照时间（可选）<input aria-label="消息参照时间" type="datetime-local" step="0.001" value={recorded} onChange={e => setRecorded(e.target.value)}/></label>
      <label className="toggle-row"><span>减少动态效果</span><input type="checkbox" checked={reduced} onChange={e => setReduced(e.target.checked)}/></label>
      <label className="toggle-row"><span>显示历史联调会话</span><input type="checkbox" checked={showDebugSessions} disabled={posting} onChange={e => {
        setShowDebugSessions(e.target.checked);
        if (!e.target.checked) setNewMode("live");
        if (!e.target.checked && session && isDebugSession(session)) setSid(sessions.find(s => !isDebugSession(s))?.id || "");
      }}/></label>
      <button className="secondary-button full" onClick={exportData}>导出当前视图与运行</button><p className="settings-note">online-v1 · 原文、状态裁定与存储动作分开。费用缺单价时未知。当前截止：{known || "未读取"}</p><a href="/replay.html">实验归档</a> · <a href="/?demo=1">纯前端演示</a>
    </aside></>}
    {history && <aside className="detail-panel glass online-history" aria-label="运行与来源审查"><div className="panel-top"><h2>运行与来源审查</h2><button className="icon-button" onClick={() => setHistory(false)} aria-label="关闭审查"><Icon name="close"/></button></div><p>运行列表为完整审查历史，不参与当前截止下的查询。</p>
      {runs.slice().reverse().map(r => <button key={r.id} className="secondary-button full" onClick={() => {setRunId(r.id); setShowAnswer(true); setHistory(false); select(null);}}>{label(r.status)} · {r.kind === "message" ? r.request.text || "消息写入" : "结构化查询"}<small>{r.id.slice(0, 10)}</small></button>)}
      <h3>当前截止前的原消息（含失败输入）</h3>{sources.map(s => <section key={s.episode_id}><small>{s.episode_id}</small><blockquote>{s.source_text}</blockquote><time>{s.recorded_at}</time></section>)}
      {run && <Raw value={{run, events}} title="选中运行的完整审查记录"/>}{graph && <Raw value={{exclusions: graph.exclusions, transitions: graph.transitions, result: graph.path_result}} title="图谱排除项与迁移审计"/>}
    </aside>}
    {newSession && <div className="modal-backdrop"><section className="reset-dialog glass online-session-dialog" role="dialog" aria-modal="true" aria-labelledby="session-title"><h2 id="session-title">新建记忆空间</h2><label>会话名称<input aria-label="会话名称" value={sessionTitle} onChange={e => setSessionTitle(e.target.value)}/></label>{showDebugSessions ? <label>执行模式<select aria-label="执行模式" value={newMode} onChange={e => setNewMode(e.target.value as "mock" | "live")}><option value="mock">联调 Mock · 仅供开发</option><option value="live" disabled={!caps?.live_enabled}>真实模型{!caps?.live_enabled && "（后端未启用）"}</option></select></label> : <p>真实模型 · {caps?.live_enabled ? "发送消息时调用已配置服务，可能产生费用。" : "尚未启用，请使用启动脚本 -Mode live 或 -Mode scenarios。"}</p>}<p>新建会话不会覆盖或删除已有记忆。</p><div><button className="secondary-button" onClick={() => setNewSession(false)}>取消</button><button className="primary-button" disabled={posting || !sessionTitle.trim() || (newMode === "live" && !caps?.live_enabled)} onClick={() => void createSession()}>创建会话</button></div></section></div>}
    {draft && caps && <DraftForm value={draft} change={setDraft} predicates={caps.predicates} single={caps.state_predicates} note={draftNote} busy={busy || !!pending}
      close={() => setDraft(null)} confirm={() => void send({sid, kind: "queries", body: {idempotency_key: crypto.randomUUID(), confirmed: true, query: draft}})}/>}
  </div>;
}
