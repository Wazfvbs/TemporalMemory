import {useCallback, useEffect, useRef, useState} from 'react';
import {apiNext, errorText, terminalRun} from './nextApi';
import {useNextRun} from './useNextRun';
import type {BrowseResponse, GraphResponse, HealthResponse, SessionResponse, WriteResult, AnswerResult, SourceResponse, VersionsResponse, EvidencePackage, MemoryView} from './next-contracts';
import RunDiagnostics from './RunDiagnostics';
import './style.css';
import './online.css';

const names: Record<string, string> = {
  run: '运行', source: '原文留存', semantic: '语义提案', interpret: '问题理解', retrieval: '候选检索',
  comparison: '语义比较', binding: '证据绑定', decision: '记忆裁定', clarification: '需要澄清',
  clarification_decision: '核验澄清目标', clarification_commit: '保存澄清决议',
  qualification: '时间资格', commit: '事务提交', answer: '证据回答', graph_paths: '图谱路径',
  graph_projection: '图谱投影', started: '已开始', queued: '排队中', running: '处理中',
  completed: '已完成', failed: '执行失败', interrupted: '执行中断', cancelled: '已取消', cancel: '取消排队', skipped: '已跳过',
  partial: '部分完成', needs_clarification: '需要补充说明', incomplete: '未完整执行',
  supported: '有证据支持', unknown: '证据不足', conflicting: '证据冲突', unsupported: '暂不支持',
  active: '当前采用', withdrawn: '已撤回', superseded: '已退出最新',
  pending: '待处理', confirmed: '已确认', ignored: '已忽略',
  committed: '已提交', already_supported: '已有直接来源',
  fact: '事实', preference: '偏好', plan: '计划', hypothesis: '假设',
  affirmed: '肯定', negated: '否定', none: '未标注不确定性',
  unknown_boundary: '时间边界未知', uncertain_interval: '可能的时间范围',
};
const label = (value: string) => names[value] || value;
const pretty = (value: unknown) => JSON.stringify(value, null, 2);

function conditionText(condition: MemoryView['content']['condition']) {
  if (condition == null) return '未声明';
  if (typeof condition === 'string') return condition;
  if (condition.state === 'unconditional') return `明确无条件（原文「${condition.basis}」）`;
  const p = condition.proposition;
  if (!p) return `「${condition.basis}」（条件含义待确定）`;
  const parts = [p.subject, p.predicate, p.object, label(p.polarity), p.time_scope, p.project_scope].filter(Boolean);
  return `「${condition.basis}」（${parts.join(' · ')}）`;
}

function WriteOutcome({result}: {result: WriteResult}) {
  return <section className="glass" style={{padding: 20, gridColumn: '1 / -1'}}>
    <h2>写入结果 · {label(result.status)}</h2>
    <p>{result.source_saved ? '原文已保存' : '原文尚未保存'} · {result.commits.length} 次实际提交</p>
    {result.commits.map((commit, index) => <details key={index}><summary>提交 {index + 1} · {commit.memory_ids.length} 条记忆</summary>
      <p>记忆：{commit.memory_ids.join('、')}</p><p>版本：{commit.version_ids.join('、')}</p></details>)}
    {result.deferred.map(item => <div key={item.proposal.proposal_id} className="memory-card" style={{marginBottom: 8}}>
      <strong>需要补充说明 · {item.proposal.content.subject} · {item.proposal.content.relation} · {item.proposal.content.object}</strong>
      <p>{item.reason}</p><small>提案 {item.proposal.proposal_id} · 原文已保留</small>
    </div>)}
    {result.write_protocol === 'next-write-v4' && result.proposal_progress.length > 0 &&
      <ul aria-label="逐项写入进度">{result.proposal_progress.map(item =>
        <li key={item.proposal_id}>{item.proposal_id} · {label(item.status)}</li>)}</ul>}
    {result.write_protocol === 'next-write-v3' && result.pending_proposal_ids.length > 0 &&
      <p>尚未提交的提案：{result.pending_proposal_ids.join('、')}</p>}
    {result.warnings.length > 0 && <p>说明：{result.warnings.join('；')}</p>}
    <details><summary>本次原文与获知时间</summary><p style={{whiteSpace: 'pre-wrap'}}>{result.source.text}</p>
      <p>消息时间：{result.source.message_at}<br/>系统获知：{result.source.known_at}</p></details>
  </section>;
}

function EvidencePages({first, sessionId}: {first: EvidencePackage; sessionId: string}) {
  const [following, setFollowing] = useState<EvidencePackage[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  const last = following.at(-1) ?? first;
  const cursor = last.page?.next_cursor;
  if (!first.page) return null;

  async function loadPage() {
    if (!cursor || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setLoading(true); setError('');
    try {
      const page = await apiNext<EvidencePackage>(
        `/sessions/${encodeURIComponent(sessionId)}/evidence-pages/${encodeURIComponent(cursor)}`,
        undefined, controller.signal);
      if (!controller.signal.aborted) setFollowing(previous => [...previous, page]);
    } catch (cause) {
      if (!controller.signal.aborted) setError(errorText(cause));
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  return <div aria-label="分页证据">
    <p>证据第 {last.page?.number} / {first.page.total_pages} 页 · 符合资格的事实共 {first.page.eligible_facts} 条</p>
    {first.page.omitted_versions.length > 0 && <p>预算内无法呈现的版本：{first.page.omitted_versions.join('、')}</p>}
    {following.map(page => <section key={page.page?.number} aria-label={`第 ${page.page?.number} 页证据`}>
      <h3>第 {page.page?.number} 页证据 · {label(page.status)}</h3>
      {page.records.map(record => <p key={record.current_version_id}>
        {record.content.subject} · {record.content.relation} · {record.content.object}<br/>
        {label(record.content.modality)} · {label(record.content.polarity)} · 条件：{conditionText(record.content.condition)}<br/>
        版本：{record.current_version_id}
      </p>)}
      {page.witnesses.map(record => <p key={record.current_version_id}>见证：{record.content.subject} · {record.content.relation} · {record.content.object}（{record.current_version_id}）</p>)}
      {page.qualifications.map(q => <p key={q.version_id}>{q.version_id} · {label(q.status)} · {q.reason}</p>)}
      {page.path_qualifications.map(q => <p key={q.edge_ids.join('/')}>路径：{q.version_ids.join(' → ')} · {label(q.status)} · {q.reason}</p>)}
      {page.gaps.length > 0 && <p>信息缺口：{page.gaps.join('；')}</p>}
      <details><summary>本页来源与完整证据</summary>
        {page.provenance_sources.map(source => <p key={source.source_id}>{source.source_id} · {source.text}</p>)}
        <pre style={{whiteSpace: 'pre-wrap'}}>{pretty(page)}</pre>
      </details>
    </section>)}
    {cursor && <button className="secondary-button" disabled={loading} onClick={() => void loadPage()}>
      {loading ? '正在读取下一页' : '查看下一页证据'}
    </button>}
    {error && <p role="alert">续页读取失败：{error}</p>}
  </div>;
}

function AnswerOutcome({answer, sessionId}: {answer: AnswerResult; sessionId: string}) {
  const evidence = answer.evidence;
  const directCitations = evidence.evidence_protocol !== 'next-evidence-v5';
  const citedSources = directCitations
    ? evidence.provenance_sources.filter(source => answer.source_citations.includes(source.source_id))
    : evidence.provenance_sources;
  return <section className="glass" style={{padding: 20, gridColumn: '1 / -1'}}>
    <h2>回答 · {label(answer.status)}</h2><p style={{whiteSpace: 'pre-wrap'}}>{answer.text}</p>
    <p>{answer.answer_mode === 'clarification' ? '需要补充查询条件，未调用回答模型' :
      answer.answer_mode === 'fallback' ? '依据已筛选证据生成的回退回答' : '模型依据证据回答'}</p>
    {answer.answer_error && <p className="online-error">回答模型未完成：{typeof answer.answer_error === 'string' ? answer.answer_error : pretty(answer.answer_error)}</p>}
    <p>记忆引用：{answer.memory_citations.join('、') || '无'}</p>
    <p>版本引用：{answer.version_citations.join('、') || '无'}</p>
    <p>来源引用：{answer.source_citations.join('、') || '无'}</p>
    <small>{evidence.evidence_protocol} · {directCitations ? '来源引用指向所引版本的直接支持来源。' : '归档回答沿用生成时的累计修订来源。'}</small>
    {evidence.gaps.length > 0 && <p>信息缺口：{evidence.gaps.join('；')}</p>}
    <EvidencePages first={evidence} sessionId={sessionId}/>
    <details><summary>证据、时间资格与检索范围</summary>
      <p>获知截止：{evidence.known_as_of || '本次可见范围'} · 证据状态：{label(evidence.status)}</p>
      <p>可见 {evidence.coverage.visible_count} 条 · 匹配 {evidence.coverage.matched_count ?? '未知'} 条 · 返回 {evidence.coverage.returned_count} 条 · {evidence.coverage.truncated ? '召回已截断' : '召回未截断'} · {evidence.coverage.enumeration_complete ? '候选枚举完整' : '未确认完整枚举'}</p>
      {evidence.budget && <p>本页版本 {evidence.usage.version_count}/{evidence.budget.max_versions}；
        来源依赖 {evidence.usage.provenance_source_count}/{evidence.budget.max_sources}；
        来源文本 {evidence.usage.source_char_count}/{evidence.budget.max_source_chars} 字符；
        输入 Token 上界 {evidence.usage.input_token_bound ?? '未知'}，预留输出 {evidence.usage.reserved_output_tokens ?? '未知'}，总限额 {evidence.budget.max_model_tokens}。</p>}
      {evidence.qualifications.map(item => <p key={item.version_id}>{item.memory_id} / {item.version_id}：{label(item.status)} · {item.reason}</p>)}
      {evidence.path_qualifications.map((item, index) => <div key={index} className="memory-card" style={{marginBottom: 8}}>
        <strong>路径 {index + 1} · {label(item.status)}</strong><p>{item.reason}</p><small>版本：{item.version_ids.join(' → ')}</small>
      </div>)}
      <details><summary>原始证据包</summary><pre style={{whiteSpace: 'pre-wrap'}}>{pretty(evidence)}</pre></details>
    </details>
    <details><summary>引用原文</summary>{citedSources.length ? citedSources.map(source =>
      <article key={source.source_id} className="memory-card" style={{marginBottom: 8}}>
        <strong>{source.source_id}</strong><p style={{whiteSpace: 'pre-wrap'}}>{source.text}</p>
        <small>消息时间：{source.message_at} · 获知时间：{source.known_at}</small>
      </article>) : <p>本次没有可引用原文。</p>}</details>
  </section>;
}

export default function NextBackendApp() {
  const operation = useNextRun();
  const [session, setSession] = useState('');
  const [semanticMode, setSemanticMode] = useState('正在读取配置');
  const [text, setText] = useState(operation.pending?.kind === 'write' && !operation.pending.runId ? operation.pending.body.text : '');
  const [question, setQuestion] = useState(operation.pending?.kind === 'query' && !operation.pending.runId ? operation.pending.body.question : '');
  const [view, setView] = useState<BrowseResponse | null>(null);
  const [graphCount, setGraphCount] = useState<number | null>(null);
  const [viewError, setViewError] = useState('');
  const [setupError, setSetupError] = useState('');
  const [audit, setAudit] = useState<{title: string; value: unknown} | null>(null);
  const [auditError, setAuditError] = useState('');
  const {run, events} = operation;
  const disabled = !session || operation.busy || operation.awaitingReceipt;

  useEffect(() => {
    let active = true;
    void apiNext<HealthResponse>('/health').then(data => {if (active) setSemanticMode(data.semantic_mode);})
      .catch(() => {if (active) setSemanticMode('配置未读取');});
    void apiNext<SessionResponse>('/sessions', {session_id: operation.initialSessionId})
      .then(data => {if (active) setSession(data.session_id);})
      .catch(cause => {if (active) setSetupError(errorText(cause));});
    return () => {active = false;};
  }, [operation.initialSessionId]);

  const refresh = useCallback(async (sessionId: string) => {
    setViewError('');
    const results = await Promise.allSettled([
      apiNext<BrowseResponse>(`/sessions/${encodeURIComponent(sessionId)}/memories`),
      apiNext<GraphResponse>(`/sessions/${encodeURIComponent(sessionId)}/graph`),
    ]);
    const problems: string[] = [];
    if (results[0].status === 'fulfilled') setView(results[0].value);
    else problems.push(`记忆读取：${errorText(results[0].reason)}`);
    if (results[1].status === 'fulfilled') setGraphCount(results[1].value.graph.edges.length);
    else {setGraphCount(null); problems.push(`图谱刷新：${errorText(results[1].reason)}`);}
    setViewError(problems.join('；'));
  }, []);

  useEffect(() => {if (session) void refresh(session);}, [session, refresh]);
  useEffect(() => {
    if (!run) return;
    if (run.session_id !== session) setSession(run.session_id);
    if (terminalRun(run.run_state)) void refresh(run.session_id);
  }, [run?.run_id, run?.run_state, session, refresh]);

  async function inspectMemory(memoryId: string) {
    setAudit(null); setAuditError('');
    try {
      const cutoff = view?.known_as_of ? `?known_as_of=${encodeURIComponent(view.known_as_of)}` : '';
      const data = await apiNext<VersionsResponse>(`/sessions/${encodeURIComponent(session)}/memories/${encodeURIComponent(memoryId)}/versions${cutoff}`);
      setAudit({title: '记忆历史版本', value: data});
    } catch (cause) {setAuditError(errorText(cause));}
  }
  async function inspectSource(sourceId: string) {
    setAudit(null); setAuditError('');
    try {
      const cutoff = view?.known_as_of ? `?known_as_of=${encodeURIComponent(view.known_as_of)}` : '';
      const data = await apiNext<SourceResponse>(`/sessions/${encodeURIComponent(session)}/sources/${encodeURIComponent(sourceId)}${cutoff}`);
      setAudit({title: '已保存的来源原文', value: data.source});
    } catch (cause) {setAuditError(errorText(cause));}
  }

  const written = run?.kind === 'write' ? run.result : null;
  const answer = run?.kind === 'query' ? run.result : null;
  const resolution = run?.kind === 'resolve' ? run.result : null;
  const records = view?.records || [];

  return <div className="memory-app online-app next-workbench">
    <header className="topbar"><div className="brand-group"><a className="brand" href="/?backend=next"><span className="brand-mark"><i/><i/><i/></span><span>Temporal<span className="brand-light">Memory</span></span></a></div><div className="simulation-status"><i/>独立后端 · {semanticMode}</div></header>
    <main>
      <div className="workspace-heading"><div><div className="eyebrow section-kicker"><span/>INDEPENDENT BACKEND</div><h1>记忆工作台</h1><p>新链路与旧实验隔离，所有阶段均可回放。</p></div><div className="workspace-meta">{records.length} 条记忆 · {graphCount === null ? '图谱尚未读取' : `${graphCount} 条图边`}</div></div>
      <div className="next-workbench-panels">
        <section className="glass" style={{padding: 20}}><h2>写入</h2><textarea className="search-input" style={{width: '100%', minHeight: 90}} value={text} onChange={event => setText(event.target.value)} placeholder="输入一条记忆，例如：我喜欢 Python"/>
          <button className="primary-button" disabled={disabled || !text.trim()} onClick={() => void operation.submit({sessionId: session, kind: 'write', body: {text}})}>写入记忆</button></section>
        <section className="glass" style={{padding: 20}}><h2>查询</h2><textarea className="search-input" style={{width: '100%', minHeight: 90}} value={question} onChange={event => setQuestion(event.target.value)} placeholder="自然语言提问，例如：我喜欢什么编程语言？"/>
          <button className="primary-button" disabled={disabled || !question.trim()} onClick={() => void operation.submit({sessionId: session, kind: 'query', body: {question}})}>查询</button></section>
        <section className="glass" style={{padding: 20, gridColumn: '1 / -1'}}>
          <h2>数据流{run ? ` · ${label(run.run_state)}` : ''}</h2><p role="status">{operation.connection}</p>
          {run && <small>运行 {run.run_id} · {run.run_protocol} · {run.created_at}</small>}
          {run?.run_state === 'queued' && <button className="secondary-button" onClick={() => void operation.cancelQueued()}>取消排队</button>}
          {(setupError || operation.error) && <p className="online-error" role="alert">{setupError || operation.error}</p>}
          {operation.awaitingReceipt && <div><p>提交结果尚未确认。恢复会沿用同一请求标识；已受理的操作不会再次执行。</p>
            <details><summary>查看原始提交</summary><p>请求标识：{operation.pending?.requestKey}</p><pre style={{whiteSpace: 'pre-wrap'}}>{pretty(operation.pending?.body)}</pre></details>
            <button className="secondary-button" disabled={operation.busy} onClick={() => void operation.recoverSubmission()}>恢复本次提交</button></div>}
          {run?.error && <p className="online-error" role="alert">{run.error.message} · {run.error.code}{run.error.stage ? ` · ${label(run.error.stage)}` : ''}</p>}
          {events.length ? events.map(event => <details key={event.sequence} style={{marginTop: 8}}>
            <summary>{event.sequence}. {label(event.stage)} · {label(event.status)}{event.proposal_id ? ` · 提案 ${event.proposal_id}` : ''}</summary>
            <p>步骤：{event.step_id}<br/>实际发生时间：{event.occurred_at}</p>
            <p>产物引用：{event.artifact_ids.join('、') || '无'}</p>
            {event.error && <p className="online-error">{typeof event.error === 'string' ? event.error : pretty(event.error)}</p>}
          </details>) : <p>尚未记录处理阶段；未执行的步骤不会补造动画。</p>}
        </section>
        {operation.legacyRun && <section className="glass" style={{padding: 20, gridColumn: '1 / -1'}}><h2>旧协议运行 · 只读归档</h2><p>保留原结果，不按新协议重新解释。</p><details><summary>原始运行记录</summary><pre style={{whiteSpace: 'pre-wrap'}}>{pretty(operation.legacyRun)}</pre></details></section>}
        {written && <WriteOutcome result={written}/>}
        {answer && run && <AnswerOutcome key={run.run_id} answer={answer} sessionId={run.session_id}/>}
        {resolution && <section className="glass" style={{padding: 20, gridColumn: '1 / -1'}}>
          <h2>澄清处理 · {label(resolution.status)}</h2>
          <p>{resolution.deferred.proposal.raw_text}</p><p>原提案：{resolution.deferred.proposal.proposal_id} · {resolution.deferred.reason}</p>
          {resolution.resolution?.reason && <p>处理理由：{resolution.resolution.reason}</p>}
          {resolution.resolution?.target_version_id && <p>目标版本：{resolution.resolution.target_version_id}</p>}
          <p>本次新增版本：{resolution.committed_version_ids.join('、') || '无'}</p>
        </section>}
        <RunDiagnostics runId={operation.runId}/>
        <section className="glass" style={{padding: 20, gridColumn: '1 / -1'}}><h2>当前记忆</h2>
          {viewError && <p className="online-error" role="alert">视图刷新未完成：{viewError}。写入结果以上方运行记录为准。</p>}
          {!records.length ? <p>尚无记录</p> : records.map(memory => <article key={memory.memory_id} className="memory-card" style={{marginBottom: 8}}>
            <strong>{memory.content.subject} · {memory.content.relation} · {memory.content.object}</strong>
            <div>{label(memory.content.modality)} · {label(memory.status)}</div>
            <details><summary>时间、版本与来源</summary>
              <p>记忆：{memory.memory_id}<br/>当前版本：{memory.current_version_id}<br/>系统记录：{memory.recorded_at}</p>
              <p>有效区间：{memory.content.time.valid_from || '开始未知'} 至 {memory.content.time.valid_to || '结束未知'}<br/>
                观察时间：{memory.content.time.observed_at || memory.content.time.observed_on || '未记录'}<br/>
                时间表达：{memory.content.time.expression || '未提供'} · {label(memory.content.time.uncertainty)}</p>
              {memory.content.target_time && <p>计划目标时间：{memory.content.target_time.expression}（{memory.content.target_time.earliest || '未知'} 至 {memory.content.target_time.latest || '未知'}）</p>}
              <p>条件：{conditionText(memory.content.condition)} · 极性：{label(memory.content.polarity)}</p>
              <div role="group" aria-label="当前版本的直接支持">
                <strong>当前版本的直接支持</strong>
                {memory.direct_support?.length ? memory.direct_support.map(support =>
                  <p key={JSON.stringify([support.source_id, support.observation])}>
                    <button className="secondary-button" aria-label={`查看直接来源 ${support.source_id}`} onClick={() => void inspectSource(support.source_id)}>{support.source_id}</button>
                    {support.observation && <small> 观察时间：{support.observation}</small>}<br/>
                    {support.quote ? <q style={{whiteSpace: 'pre-wrap'}}>{support.quote.text}</q> : '已确定来源，历史记录未保存原文片段。'}
                  </p>) : <p>{memory.direct_support == null ? '历史记录未保存直接支持明细。' : '尚未确定直接支持来源。'}</p>}
              </div>
              <p><span>累计修订来源</span>：{memory.source_ids.length ? memory.source_ids.map(sourceId => <button className="secondary-button" key={sourceId} onClick={() => void inspectSource(sourceId)}>{sourceId}</button>) : '无'}</p>
              <button className="secondary-button" onClick={() => void inspectMemory(memory.memory_id)}>查看历史版本</button>
              {(view?.qualifications || []).filter(item => item.memory_id === memory.memory_id).map(item => <p key={item.version_id}>资格：{label(item.status)} · {item.reason}</p>)}
            </details>
          </article>)}
          {auditError && <p className="online-error" role="alert">{auditError}</p>}
          {audit && <details open><summary>{audit.title}</summary><pre style={{whiteSpace: 'pre-wrap'}}>{pretty(audit.value)}</pre></details>}
        </section>
      </div>
    </main>
  </div>;
}
