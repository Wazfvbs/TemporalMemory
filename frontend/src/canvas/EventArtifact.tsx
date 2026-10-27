import type { Event } from "./api";
import { label } from "./api";
import { actionLabel, factTitle, factQualifiers, milliseconds, record, relationLabel, rows, text } from "./presentation";

export function FactList({values, onEvidence, visibleIds = []}: {
  values: Record<string, unknown>[]; onEvidence?: (id: string) => void; visibleIds?: string[];
}) {
  return <div className="artifact-facts">{values.map((value, index) => {
    const id = text(value.assertion_id), evidence = text(record(value.evidence).evidence_text) || text(value.evidence_text);
    return <div className="artifact-fact" key={id || index}><strong>{factTitle(value)}</strong>
      <small>{factQualifiers(value).join(" · ")}</small>
      {evidence && <blockquote>{evidence}</blockquote>}
      {id && <small>{id}</small>}
      {id && onEvidence && <button className="text-link" disabled={!visibleIds.includes(id)} onClick={() => onEvidence(id)}>
        {visibleIds.includes(id) ? "在记忆空间查看" : "当前时间范围中不可定位"}</button>}
    </div>;
  })}</div>;
}

export function EventArtifact({event}: {event: Event}) {
  const a = event.artifact, input = record(a.input), output = record(a.output);
  const episode = record(a.episode || input.episode);
  const decisions = rows(a.decisions);
  switch (event.stage) {
    case "interpretation": return <><h4>{event.status === "running" ? "正在理解问题" : "查询意图与范围"}</h4><blockquote>{text(a.question)}</blockquote><p>{text(a.clarification) || text(a.unsupported_reason) || text(a.status)}</p></>;
    case "evidence": return <><h4>本次回答证据包</h4><p>来源、时间资格与信息缺口已保存；回答模型只读取此证据包。</p><FactList values={rows(record(a.bundle).evidence).map(e => record(e.assertion || e.record))}/></>;
    case "answer": return <><h4>{event.status === "running" ? "正在组织回答" : event.status === "failed" ? "模型回答未通过，已保留回退结果" : "回答结果"}</h4><p>{text(a.text) || text(a.reason)}</p><p>{a.model_used === true ? "已使用回答模型" : "本地结果 / 待执行"}</p></>;
    case "source": return <><h4>收到的原始对话</h4><blockquote>{text(episode.source_text)}</blockquote>
      <p>原文已留存；抽取和写入结果在后续阶段分别展示。</p><small>消息参照：{text(episode.recorded_at)} · 系统留存：{text(episode.created_at)}</small></>;
    case "extraction": return event.status === "running" ? <><h4>正在理解这段对话</h4>
      <blockquote>{text(episode.source_text) || text(input.text) || "原文见本次输入"}</blockquote><p>等待模型抽取与结构校验，尚未作为最终记忆结果。</p></> : <>
      <h4>抽取输出 · {rows(output.memories).length} 条</h4><FactList values={rows(output.memories)}/><p>抽取内容与最终存储动作分开记录。</p></>;
    case "assertions": return <><h4>已留存的断言 · {rows(a.assertions).length} 条</h4><FactList values={rows(a.assertions)}/>
      <p>断言留存不等于全部成为确定事实。</p></>;
    case "retrieval": {
      if (a.query_retrieval) {
        const r = record(a.query_retrieval), semantic = record(r.semantic);
        return <><h4>查询候选召回</h4><p>{rows(r.items).length} 条候选 · 属性、关键词与可选向量召回</p>
          <p>向量召回：{semantic.status === "disabled" ? "未启用" : label(text(semantic.status))}
            {text(semantic.error) && " · " + text(semantic.error)}</p>
          {semantic.status === "failed" && <p>向量服务失败，已保留属性和关键词候选，回答将注明搜索不完整。</p>}
          {r.incomplete === true && <p>候选搜索达到上限，结果不保证完整。</p>}
          <p>相关性排序不等于事实有效，回答前仍需校验时间、条件与来源。</p></>;
      }
      if (a.question && event.status === "running") return <><h4>正在召回查询候选</h4>
        <blockquote>{text(a.question)}</blockquote><p>候选检索尚未完成。</p></>;
      return <><h4>本次候选</h4><FactList values={a.candidate ? [record(a.candidate)] : []}/>
      <h4>检索到的历史记忆 · {rows(a.candidates).length} 条</h4><FactList values={rows(a.candidates)}/>
      {!rows(a.candidates).length && <p>此事件记录的候选集合为空。</p>}
      <p>候选是待比较的存储记录，不一定代表当前有效状态。</p></>;
    }
    case "relations": return event.status === "running" ? <><h4>正在比较新旧记忆</h4><FactList values={input.candidate ? [record(input.candidate)] : []}/>
      <p>本次送入 {rows(input.memories).length} 条历史候选；模型尚未返回本次判断。</p></> : <>
      <h4>模型关系判断</h4><p>更新意图：{text(output.intent) || "未记录"} · 不确定性：{output.uncertain === true ? "存在" : output.uncertain === false ? "未标记" : "未记录"}</p>
      {rows(output.relations).map((r, i) => <div className="artifact-decision" key={i}><b>{relationLabel(text(r.relation))}</b><small>候选 {text(r.fact_id)}</small></div>)}
      {rows(output.compatibility).map((c, i) => <p key={i}>候选 {text(c.fact_id)}：{c.can_coexist === true ? "可共存" : c.can_coexist === false ? "不可共存" : "共存性未记录"}{text(c.evidence_text) && " · 依据：“" + text(c.evidence_text) + "”"}</p>)}
      <p>模型判断提供语义依据，最终动作由策略与事务决定。</p></>;
    case "policy": return event.status === "running" ? <><h4>等待策略与事务处理</h4>
      <p>{rows(a.requests).length} 条候选请求，尚未发布提交成功。</p>
      <FactList values={rows(a.requests).map(r => record(r.candidate))}/></> : <>
      <h4>{a.database_committed === true ? "事务已提交" : "策略结果"}</h4>
      {rows(a.outcomes).map((outcome, i) => {const e = record(outcome.event); return <div className="artifact-decision" key={i}>
        <span className={"action-badge " + text(e.action)}>{actionLabel(text(e.action))} · {text(e.action)}</span><p>{text(e.reason)}</p></div>;})}
      <p>存储动作与最新状态裁定分别解释；CONFIRM 表示待确认。</p></>;
    case "state": return <><h4>独立状态裁定</h4>{decisions.map((d, i) => {const r = record(d.resolution);return <div className="artifact-decision" key={i}>
      <b>{label(text(r.status))}{text(r.value) && " · " + text(r.value)}</b>
      {Array.isArray(r.gaps) && r.gaps.map((g, j) => <p key={j}>{text(g)}</p>)}</div>;})}
      {!decisions.length && <p>{event.status === "skipped" ? "本次没有适用的单值事实槽，状态裁定已跳过。" : "此事件没有记录裁定。"}</p>}
      <p>旧观察退出最新状态，不代表其真实结束日期已经确定。</p></>;
    case "graph": return <><h4>图谱是已有证据的投影</h4><p>{a.reason === "read_projection_available_via_graph_endpoint"
      ? "写入任务未执行图查询。完成后由页面单独读取图谱视图；没有第二次图数据库写入。" : "图谱状态及产物按此事件记录展示。"}</p></>;
    case "chat": case "embedding": return <><h4>{event.stage === "chat" ? "模型请求" : "向量检索请求"}</h4>
      {a.model && <p>{text(record(a.model).model_id)} · 第 {String(a.call)} 次调用</p>}
      <p>{label(event.status)} · {milliseconds(a.elapsed_ms)}</p>
      {event.status === "skipped" && <p>{a.reason === "mock_attribute_retrieval_only" ? "联调 Mock 仅使用属性检索，没有调用 Embedding。" : text(a.reason)}</p>}
      {typeof a.prompt_tokens === "number" && <p>输入 Token：{a.prompt_tokens}</p>}{typeof a.completion_tokens === "number" && <p>输出 Token：{a.completion_tokens}</p>}
      {a.error_code && <p>错误：{text(a.error_code)}</p>}</>;
    case "model_attempt": {const trace = record(a.trace); return <><h4>响应与结构校验</h4><p>{text(trace.task)} · {text(trace.status)} · {milliseconds(trace.elapsed_ms)}</p>
      <p>输出上限：{String(record(trace.settings).max_tokens ?? "未记录")} Token · 实际输出：{String(trace.completion_tokens ?? "未记录")} Token</p>
      {trace.validation_field && <p>校验字段：{text(trace.validation_field)}</p>}
      <p>重试和校验结果保留为独立事件；失败不等于业务 CONFIRM。</p>
      {typeof a.response === "string" && <details><summary>模型原始响应</summary><pre>{a.response}</pre></details>}</>;}
    case "query": return <><h4>{event.status === "running" ? "正在查询记忆与证据" : "查询执行结果"}</h4>
      <p>{text(a.answer) || (event.status === "running" ? "按已确认的范围、时间和条件执行。" : label(text(a.status)))}</p>
      {Array.isArray(a.gaps) && a.gaps.map((gap, i) => <p key={i}>{text(gap)}</p>)}</>;
    case "run": return <><h4>{label(event.status)}</h4><p>运行事件用于记录任务状态；具体数据变更请查看事务与断言事件。</p></>;
    default: return <><h4>{label(event.status)}</h4><p>此步骤已记录；详细产物请展开原始记录。</p></>;
  }
}
