import { Icon } from "./Icon";
import {
  dateSupport,
  isHistorical,
  kindLabel,
  type Answer,
  type Memory,
  type Relation,
  type Scenario,
  writeStages,
  queryStages,
} from "./model";
export type Run = {
  id: string;
  kind: "write" | "query";
  text: string;
  scenario?: Scenario;
  answer?: Answer;
  step: number;
  status: "running" | "paused" | "complete";
  cutoff: string;
  date: string;
  strict: boolean;
  committed: boolean;
};
export function MemoryDetail({
  memory: m,
  all,
  strict,
  date,
  onClose,
  onFocus,
  onSelect,
}: {
  memory: Memory;
  all: Memory[];
  strict: boolean;
  date: string;
  onClose: () => void;
  onFocus: () => void;
  onSelect: (id: string) => void;
}) {
  const old = all.find((n) => n.supersededBy === m.id);
  return (
    <aside className="detail-panel glass" aria-label="记忆详情">
      <div className="panel-top">
        <span className="eyebrow">
          MEMORY DETAIL <b>模拟</b>
        </span>
        <button className="icon-button" aria-label="关闭详情" onClick={onClose}>
          <Icon name="close" />
        </button>
      </div>
      <div className={`detail-type ${m.kind}`}>
        <Icon name={m.kind === "plan" ? "flag" : m.kind === "uncertain" ? "question" : "spark"} />
        {kindLabel[m.kind]}
        <span>{isHistorical(m, all) ? "历史观察" : "可见断言"}</span>
      </div>
      <h2>{m.title}</h2>
      <div className="triple">
        <span>{m.subject}</span>
        <small>{m.predicate}</small>
        <span>{m.object}</span>
      </div>
      <section>
        <h3>
          <Icon name="time" size={15} />
          两个时间，不同含义
        </h3>
        <dl>
          <dt>系统获知</dt>
          <dd>{m.recorded}</dd>
          <dt>事实有效</dt>
          <dd>{m.valid ? `${m.valid[0]} — ${m.valid[1]}` : "边界未知"}</dd>
          {m.observed && (
            <>
              <dt>直接观察</dt>
              <dd>{m.observed} · 不推断连续性</dd>
            </>
          )}
          {m.target && (
            <>
              <dt>计划目标</dt>
              <dd>{m.target}</dd>
            </>
          )}
          {m.condition && (
            <>
              <dt>适用条件</dt>
              <dd>{m.condition} · 未核实</dd>
            </>
          )}
        </dl>
        {strict && (
          <p className="inline-note">
            所选日期：{date} ·{" "}
            {
              { supported: "有直接证据", unknown: "时间支持不确定", outside: "不在明确区间内" }[
                dateSupport(m, date)
              ]
            }
          </p>
        )}
      </section>
      <section>
        <h3>
          <Icon name="graph" size={15} />
          状态与判断
        </h3>
        <p>
          <span className="action-badge">{m.action}</span>
          {m.reason}
        </p>
        {old && (
          <button className="text-link" onClick={() => onSelect(old.id)}>
            查看上一条观察：{old.object}
            <Icon name="arrow" size={14} />
          </button>
        )}
        {m.supersededBy && all.some((n) => n.id === m.supersededBy) && (
          <button className="text-link" onClick={() => onSelect(m.supersededBy!)}>
            查看后续观察
            <Icon name="arrow" size={14} />
          </button>
        )}
      </section>
      <section>
        <h3>
          <Icon name="source" size={15} />
          原始证据 <span>{m.sources.length}</span>
        </h3>
        {m.sources.map((s, i) => (
          <details className="source-item" key={`${s.id}-${i}`} open>
            <summary>
              <span>{s.id}</span>
              <time>{s.recorded}</time>
              <Icon name="chevron" size={14} />
            </summary>
            <blockquote>{s.text}</blockquote>
          </details>
        ))}
      </section>
      <button className="secondary-button full" onClick={onFocus}>
        <Icon name="focus" size={16} />
        聚焦这条记忆
      </button>
    </aside>
  );
}
export function RelationDetail({
  relation,
  memories,
  onClose,
  onSelect,
}: {
  relation: Relation;
  memories: Memory[];
  onClose: () => void;
  onSelect: (id: string) => void;
}) {
  return (
    <aside className="detail-panel glass" aria-label="关系证据">
      <div className="panel-top">
        <span className="eyebrow">
          EVIDENCE PATH <b>模拟</b>
        </span>
        <button className="icon-button" aria-label="关闭详情" onClick={onClose}>
          <Icon name="close" />
        </button>
      </div>
      <h2>{relation.label}</h2>
      <p className="muted">关系仅来自下列预置断言。连通性不代表因果，也不自动证明同时有效。</p>
      <div className="path-list">
        {relation.evidence.map((id, i) => {
          const m = memories.find((m) => m.id === id);
          return (
            m && (
              <button key={id} onClick={() => onSelect(id)}>
                <span>{i + 1}</span>
                <div>
                  <strong>{m.title}</strong>
                  <small>{m.sources.map((s) => s.id).join(" · ")}</small>
                </div>
                <Icon name="arrow" size={16} />
              </button>
            )
          );
        })}
      </div>
    </aside>
  );
}
export function AnswerPanel({
  run,
  onSelect,
  onClose,
}: {
  run: Run;
  onSelect: (id: string) => void;
  onClose: () => void;
}) {
  const a = run.answer!;
  return (
    <aside className={`answer-panel glass ${a.status}`} aria-label="查询结果" aria-live="polite">
      <div className="panel-top">
        <span className="eyebrow">
          <Icon name={a.status === "supported" ? "check" : "question"} size={16} />
          {a.status === "supported" ? "找到相关记忆" : "证据不足 · UNKNOWN"}
          <b>模拟查询</b>
        </span>
        <button className="icon-button" onClick={onClose} aria-label="收起查询结果">
          <Icon name="close" />
        </button>
      </div>
      <h2>{a.text}</h2>
      <p>{a.gap}</p>
      <div className="answer-evidence">
        {a.evidence.map((id, i) => (
          <button key={id} onClick={() => onSelect(id)}>
            <Icon name="source" size={13} />
            证据 {i + 1}
          </button>
        ))}
        {!a.evidence.length && <span>没有可引用的证据</span>}
      </div>
      <footer>
        获知截止 {run.cutoff} {run.strict && ` · 事实日期 ${run.date}`}
      </footer>
    </aside>
  );
}
export function Processing({
  run,
  expanded,
  setExpanded,
  onPause,
  onNext,
  onClose,
}: {
  run: Run;
  expanded: boolean;
  setExpanded: (v: boolean) => void;
  onPause: () => void;
  onNext: () => void;
  onClose: () => void;
}) {
  const stages = run.kind === "write" ? writeStages : queryStages;
  const s = run.scenario;
  const notes =
    run.kind === "query"
      ? [
          "仅匹配本地示例问题，不调用语言模型。",
          `只读取 ${run.cutoff} 前的模拟记忆。`,
          run.strict ? `检查事实日期 ${run.date} 的直接证据。` : "选择最新可见观察，不扩展未知区间。",
          run.answer?.gap || "",
        ]
      : [
          "原始输入保留在本轮模拟记录。",
          s?.id.startsWith("custom")
            ? "未连接抽取模型；仅保留原文，等待未来解析。"
            : s?.memory
              ? `${s.memory.subject} · ${s.memory.predicate} · ${s.memory.object}`
              : "字段与候选来自选定的预置场景。",
          s?.targets.length ? `预置候选：${s.targets.join("、")}` : "预置场景没有相关旧候选。",
          s?.reason || "",
          `模拟动作：${s?.action}。此时还未改变会话数据。`,
          s?.action === "IGNORE" ? "忽略非事实输入，记忆数量不变。" : "已应用到浏览器内存；没有数据库事务。",
          "按会话内的新数据更新节点；临时分析线移除。",
        ];
  return (
    <section className="processing glass" aria-label="模拟处理过程">
      <div className="processing-header">
        <span className={`processing-light ${run.status}`} />
        <strong>
          {run.status === "complete"
            ? "模拟处理完成"
            : run.status === "paused"
              ? "模拟已暂停"
              : stages[run.step]}
        </strong>
        <span className="process-caption">本地事件 · 非实际耗时</span>
        <button onClick={() => setExpanded(!expanded)} className="text-link">
          {expanded ? "收起" : "展开数据流"}
          <Icon name="chevron" size={14} />
        </button>
        {run.status !== "complete" && (
          <>
            <button
              className="icon-button"
              onClick={onPause}
              aria-label={run.status === "paused" ? "继续模拟" : "暂停模拟"}
            >
              <Icon name={run.status === "paused" ? "play" : "pause"} size={15} />
            </button>
            <button className="icon-button" onClick={onNext} aria-label="单步模拟">
              <Icon name="arrow" size={15} />
            </button>
          </>
        )}
        {run.status === "complete" && (
          <button className="icon-button" onClick={onClose} aria-label="收起处理过程">
            <Icon name="close" size={15} />
          </button>
        )}
      </div>
      {expanded && (
        <>
          <div className="stage-track">
            {stages.map((label, i) => (
              <div key={label} className={`stage ${i < run.step ? "done" : i === run.step ? "active" : ""}`}>
                <span>{i < run.step ? <Icon name="check" size={12} /> : i + 1}</span>
                <small>{label}</small>
              </div>
            ))}
          </div>
          <div className="stage-artifact">
            <span>{run.id}</span>
            <p>{notes[run.step]}</p>
            {run.kind === "write" && run.step >= 4 && (
              <b className={`action-badge ${s?.action}`}>{s?.action}</b>
            )}
          </div>
        </>
      )}
    </section>
  );
}
