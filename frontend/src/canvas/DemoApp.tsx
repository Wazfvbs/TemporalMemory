import React, { useCallback, useEffect, useRef, useState } from "react";
import { MemoryCanvas } from "./MemoryCanvas";
import { Icon } from "./Icon";
import { ExperienceMode } from "./ExperienceMode";
import { MemoryDetail, RelationDetail, AnswerPanel, Processing, type Run } from "./Panels";
import {
  initial,
  scenarios,
  queryPresets,
  visibleMemories,
  applyScenario,
  answerQuery,
  isHistorical,
  DEMO_DATE,
  entityNames,
  type Memory,
  type Mode,
  type Relation,
  type Scenario,
  type Snapshot,
} from "./model";
import "@xyflow/react/dist/style.css";
import "./style.css";

export default function DemoApp() {
  const [snapshot, setSnapshot] = useState<Snapshot>(() => structuredClone(initial));
  const [mode, setMode] = useState<Mode>("space");
  const [selected, setSelected] = useState<string | null>(null);
  const [relation, setRelation] = useState<Relation | null>(null);
  const [focusId, setFocusId] = useState<string | null>(null);
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [inputKind, setInputKind] = useState<"write" | "query">("write");
  const [text, setText] = useState("");
  const [presetsOpen, setPresetsOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [sessionOpen, setSessionOpen] = useState(false);
  const [strict, setStrict] = useState(false);
  const [date, setDate] = useState("2026-10-20");
  const [cutoff, setCutoff] = useState(DEMO_DATE);
  const [axis, setAxis] = useState<"record" | "valid">("record");
  const [run, setRun] = useState<Run | null>(null);
  const [showAnswer, setShowAnswer] = useState(true);
  const [expanded, setExpanded] = useState(false);
  const [used, setUsed] = useState<string[]>([]);
  const [toast, setToast] = useState("");
  const [reduced, setReduced] = useState(() => matchMedia("(prefers-reduced-motion: reduce)").matches);
  const [blank, setBlank] = useState(false);
  const [resetDialog, setResetDialog] = useState<"seed" | "blank" | null>(null);
  const sequence = useRef(0);
  const committed = useRef(new Set<string>());
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const settingsRef = useRef<HTMLDivElement>(null);
  const busy = !!run && run.status !== "complete";
  const visible = visibleMemories(snapshot, cutoff);
  const memories = visible.filter(
    (m) =>
      (filter === "all" ||
        (filter === "current" && !isHistorical(m, visible) && m.kind !== "uncertain") ||
        (filter === "history" && isHistorical(m, visible)) ||
        (filter === "uncertain" && m.kind === "uncertain")) &&
      (!search || `${m.title}${m.subject}${m.object}`.toLowerCase().includes(search.toLowerCase())),
  );
  const selectedMemory = visible.find((m) => m.id === selected);
  const selectMemory = useCallback((id: string | null) => {
    setSelected(id);
    setRelation(null);
  }, []);
  const inspectRelation = useCallback((r: Relation) => {
    setRelation(r);
    setSelected(null);
  }, []);
  const advance = useCallback(() => {
    if (!run || run.status === "complete") return;
    const next = run.step + 1;
    const shouldCommit = run.kind === "write" && next >= 5 && !committed.current.has(run.id);
    if (shouldCommit) {
      committed.current.add(run.id);
      setSnapshot((value) => applyScenario(value, run.scenario!));
      setUsed((list) => [...list, run.scenario!.id]);
    }
    const complete = next >= (run.kind === "write" ? 6 : 3);
    setRun({
      ...run,
      step: next,
      committed: run.committed || shouldCommit,
      status: complete ? "complete" : run.status,
    });
    if (complete) setExpanded(false);
    if (complete && run.kind === "write")
      setToast(
        run.scenario!.action === "IGNORE"
          ? "已过滤闲聊，模拟记忆未改变"
          : "已更新当前模拟会话 · 刷新页面会恢复初始数据",
      );
  }, [run]);
  useEffect(() => {
    if (run?.status !== "running") return;
    const timer = setTimeout(advance, reduced ? 260 : 850);
    return () => clearTimeout(timer);
  }, [run, advance, reduced]);
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(""), 4500);
    return () => clearTimeout(timer);
  }, [toast]);
  useEffect(() => {
    if (selected && !entityNames[selected] && !visible.some((m) => m.id === selected)) setSelected(null);
  }, [cutoff, visible, selected]);
  useEffect(() => {
    setShowAnswer(false);
    setRelation(null);
  }, [cutoff, date, strict]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setSelected(null);
        setRelation(null);
        setSettingsOpen(false);
        setPresetsOpen(false);
        setSessionOpen(false);
        setResetDialog(null);
        setSearchOpen(false);
        inputRef.current?.focus();
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        inputRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (settingsOpen) settingsRef.current?.querySelector<HTMLButtonElement>("button")?.focus();
  }, [settingsOpen]);
  function submit() {
    if (!text.trim() || busy) return;
    const question = text.trim();
    let scenario = scenarios.find((s) => s.text === question);
    if (inputKind === "write" && scenario && used.includes(scenario.id)) {
      setToast("该预置场景已执行。可尝试其他场景，或在设置中重置模拟空间。");
      return;
    }
    if (
      inputKind === "write" &&
      scenario &&
      scenario.targets.some((id) => !snapshot.memories.some((m) => m.id === id))
    ) {
      setToast("当前空白会话缺少此场景的前置记忆。请先恢复示例空间。");
      return;
    }
    if (inputKind === "write" && (strict || cutoff !== DEMO_DATE)) {
      setStrict(false);
      setCutoff(DEMO_DATE);
      setToast("新增模拟记忆时，已返回最新已知视图。");
    }
    sequence.current += 1;
    const id = `MOCK-${String(sequence.current).padStart(3, "0")}`;
    if (inputKind === "write" && !scenario) {
      const m: Memory = {
        id: `custom-${id}`,
        subject: "未解析",
        predicate: "原文输入",
        object: question,
        title: question.length > 26 ? `${question.slice(0, 26)}…` : question,
        kind: "uncertain",
        recorded: DEMO_DATE,
        action: "CONFIRM",
        reason: "未调用模型，仅保留原文；没有生成结构化事实、有效时间或知识关系。",
        sources: [{ id, text: question, recorded: DEMO_DATE }],
      };
      scenario = {
        id: m.id,
        label: "自由输入",
        text: question,
        action: "CONFIRM",
        targets: [],
        memory: m,
        reason: m.reason,
      };
    }
    setRun({
      id,
      kind: inputKind,
      text: question,
      scenario,
      answer: inputKind === "query" ? answerQuery(question, visible, strict, date) : undefined,
      step: 0,
      status: "running",
      cutoff: inputKind === "write" ? DEMO_DATE : cutoff,
      date,
      strict: inputKind === "query" && strict,
      committed: false,
    });
    setShowAnswer(true);
    setExpanded(true);
    setSelected(null);
    setRelation(null);
    setPresetsOpen(false);
    setText("");
    setFilter("all");
    setSearch("");
  }
  function reset(kind: "seed" | "blank") {
    setSnapshot(kind === "seed" ? structuredClone(initial) : { memories: [], relations: [] });
    setBlank(kind === "blank");
    setUsed([]);
    setRun(null);
    setSelected(null);
    setRelation(null);
    setFilter("all");
    setSearch("");
    setCutoff(DEMO_DATE);
    setStrict(false);
    setResetDialog(null);
    setSessionOpen(false);
    setSettingsOpen(false);
    setToast(kind === "seed" ? "已恢复预置记忆空间" : "已创建空白模拟会话");
  }
  function exportData() {
    const url = URL.createObjectURL(
      new Blob(
        [JSON.stringify({ version: "canvas-mock-v1", simulated: true, snapshot, last_run: run }, null, 2)],
        { type: "application/json" },
      ),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "TemporalMemory-mock-space.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    setToast("已导出模拟数据，不包含实验记录");
  }
  const highlights = busy
    ? run.kind === "write"
      ? run.step >= 2
        ? run.scenario?.targets || []
        : []
      : run.step >= 1
        ? run.answer?.evidence || []
        : []
    : run?.kind === "query" && showAnswer
      ? run.answer?.evidence || []
      : selectedMemory
        ? [selectedMemory.id]
        : relation?.evidence || [];
  return (
    <div className={`memory-app ${reduced ? "reduce-motion" : ""}`}>
      <header className="topbar">
        <div className="brand-group">
        <a className="brand" href="/" aria-label="TemporalMemory 首页">
          <span className="brand-mark">
            <i />
            <i />
            <i />
          </span>
          <span>
            Temporal<span className="brand-light">Memory</span>
          </span>
        </a>
        <ExperienceMode value="demo" disabled={busy} />
        </div>
        <nav className="mode-nav" aria-label="画布模式">
          {(
            [
              { id: "space", label: "Memory Space", icon: "space" },
              { id: "timeline", label: "Timeline", icon: "time" },
              { id: "graph", label: "Knowledge Graph", icon: "graph" },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              data-mode={item.id}
              className={mode === item.id ? "active" : ""}
              aria-pressed={mode === item.id}
              onClick={() => setMode(item.id)}
            >
              <Icon name={item.icon} size={16} />
              <span>{item.label}</span>
            </button>
          ))}
        </nav>
        <div className="header-actions">
          <div className="session-anchor">
            <button
              className="session-button"
              onClick={() => setSessionOpen(!sessionOpen)}
              aria-expanded={sessionOpen}
            >
              <span className="mini-avatar">林</span>
              <span>{blank ? "空白会话" : "林舟的空间"}</span>
              <Icon name="chevron" size={14} />
            </button>
            {sessionOpen && (
              <div className="session-menu glass">
                <span className="eyebrow">本地模拟会话</span>
                <button disabled={busy} onClick={() => setResetDialog("seed")}>
                  <Icon name="space" />
                  恢复研究示例
                </button>
                <button disabled={busy} onClick={() => setResetDialog("blank")}>
                  <Icon name="plus" />
                  新建空白空间
                </button>
                <p>所有改动仅在当前页面有效。</p>
              </div>
            )}
          </div>
          <span className="simulation-status">
            <i />
            模拟模式
          </span>
          <button
            className={`icon-button ${settingsOpen ? "is-active" : ""}`}
            aria-label="打开设置"
            aria-expanded={settingsOpen}
            onClick={() => setSettingsOpen(!settingsOpen)}
          >
            <Icon name="settings" />
          </button>
        </div>
      </header>
      <main className={`workspace mode-${mode}`}>
        <div className="workspace-heading">
          <div>
            <div className="eyebrow section-kicker">
              <span />
              YOUR LIVING MEMORY
            </div>
            <h1>
              {mode === "space"
                ? "记忆，在这里生长。"
                : mode === "timeline"
                  ? "沿着时间，重新理解。"
                  : "每一次关联，都有依据。"}
            </h1>
            <p>
              {mode === "space"
                ? "把片段留在这里，让它们慢慢连成你的世界。"
                : mode === "timeline"
                  ? "分别看见事实何时有效，以及我们何时知道。"
                  : "从一条事实出发，探索有证据支持的连接。"}
            </p>
          </div>
          <div className="space-summary">
            <span>
              <b>{visible.length.toString().padStart(2, "0")}</b> 条可见记忆
            </span>
            <div>
              <span className="tiny-dot mint" />
              {
                visible.filter(
                  (m) => !isHistorical(m, visible) && m.kind !== "uncertain" && m.kind !== "plan",
                ).length
              }{" "}
              最新事实与偏好
              <span className="tiny-dot amber" />
              {visible.filter((m) => m.kind === "uncertain").length} 待确认
            </div>
          </div>
        </div>
        <div className="canvas-toolbar">
          <div className="filter-pills" aria-label="记忆筛选">
            {[
              ["all", "全部记忆"],
              ["current", "当前与计划"],
              ["history", "历史观察"],
              ["uncertain", "待确认"],
            ].map(([id, label]) => (
              <button
                key={id}
                onClick={() => setFilter(id)}
                className={filter === id ? "active" : ""}
                aria-pressed={filter === id}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="canvas-context">
            <button className="icon-button" aria-label="搜索记忆" onClick={() => setSearchOpen(!searchOpen)}>
              <Icon name="search" size={17} />
            </button>
            {searchOpen && (
              <input
                autoFocus
                className="search-input"
                aria-label="搜索记忆内容"
                placeholder="搜索记忆…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            )}
            <span className="context-separator" />
            <Icon name="time" size={14} />
            <span>{strict ? "严格历史" : "最新已知"}</span>
            <span className="context-date">截至 {cutoff}</span>
          </div>
        </div>
        {mode === "timeline" && (
          <div className="time-controls glass">
            <div className="time-tabs">
              <button
                aria-pressed={!strict}
                className={!strict ? "active" : ""}
                onClick={() => setStrict(false)}
                disabled={busy}
              >
                Latest Known
              </button>
              <button
                aria-pressed={strict}
                className={strict ? "active" : ""}
                onClick={() => setStrict(true)}
                disabled={busy}
              >
                Strict History
              </button>
            </div>
            <label>
              获知截止
              <input
                type="date"
                value={cutoff}
                max={DEMO_DATE}
                onChange={(e) => e.target.value && setCutoff(e.target.value)}
                disabled={busy}
              />
            </label>
            {strict && (
              <label>
                事实日期
                <input
                  type="date"
                  value={date}
                  onChange={(e) => e.target.value && setDate(e.target.value)}
                  disabled={busy}
                />
              </label>
            )}
            <label>
              排列维度
              <select value={axis} onChange={(e) => setAxis(e.target.value as "record" | "valid")}>
                <option value="record">Record Time · 获知</option>
                <option value="valid">Valid Time · 有效</option>
              </select>
            </label>
            <span className="time-help">
              {axis === "valid"
                ? "区间与观察点分开标注；未知边界单列"
                : "按系统获知日期排列；未知边界保持未知"}
            </span>
          </div>
        )}
        <div className="canvas-area">
          <MemoryCanvas
            expandMatches={!!search.trim()}
            memories={
              mode === "timeline"
                ? [...memories].sort((a, b) =>
                    (axis === "record" ? a.recorded : a.valid?.[0] || a.observed || "9999").localeCompare(
                      axis === "record" ? b.recorded : b.valid?.[0] || b.observed || "9999",
                    ),
                  )
                : memories
            }
            relations={snapshot.relations}
            mode={mode}
            selected={selected}
            onSelect={selectMemory}
            onRelation={inspectRelation}
            highlights={highlights}
            strict={strict}
            date={date}
            axis={axis}
            draft={busy && run.kind === "write" && !run.committed && run.step >= 1 ? run.scenario! : null}
            stage={run?.step || 0}
            reduced={reduced}
            focusId={focusId}
          />
        </div>
        <div className="canvas-legend">
          {mode === "space" ? <>
            <span>按话题聚集 · 展开查看全部</span>
            <span>同簇不代表同时成立</span>
          </> : <>
          <span>
            <i className="legend-line" />
            事实关联
          </span>
          <span>
            <i className="legend-line dashed" />
            计划 / 不确定
          </span>
          </>}
          <span className="legend-hint">拖动探索 · 点击查看证据</span>
        </div>
        {selectedMemory && (
          <MemoryDetail
            memory={selectedMemory}
            all={visible}
            strict={strict}
            date={date}
            onClose={() => selectMemory(null)}
            onFocus={() => {
              setFocusId(null);
              requestAnimationFrame(() => setFocusId(selectedMemory.id));
            }}
            onSelect={selectMemory}
          />
        )}
        {selected && entityNames[selected] && (
          <aside className="detail-panel glass entity-detail">
            <div className="panel-top">
              <span className="eyebrow">ENTITY</span>
              <button className="icon-button" aria-label="关闭详情" onClick={() => selectMemory(null)}>
                <Icon name="close" />
              </button>
            </div>
            <h2>{entityNames[selected]}</h2>
            <p className="muted">当前获知截止前的关联断言</p>
            <div className="path-list">
              {visible
                .filter((m) => m.subject === entityNames[selected] || m.object === entityNames[selected])
                .map((m) => (
                  <button key={m.id} onClick={() => selectMemory(m.id)}>
                    <Icon name="source" size={16} />
                    <div>
                      <strong>{m.title}</strong>
                      <small>{m.recorded}</small>
                    </div>
                    <Icon name="arrow" size={14} />
                  </button>
                ))}
            </div>
          </aside>
        )}
        {relation && (
          <RelationDetail
            relation={relation}
            memories={visible}
            onClose={() => setRelation(null)}
            onSelect={selectMemory}
          />
        )}
        {run?.kind === "query" && run.status === "complete" && showAnswer && !selected && !relation && (
          <AnswerPanel run={run} onSelect={selectMemory} onClose={() => setShowAnswer(false)} />
        )}
      </main>
      <div className="interaction-dock">
        {run && (
          <Processing
            run={run}
            expanded={expanded}
            setExpanded={setExpanded}
            onPause={() => setRun({ ...run, status: run.status === "paused" ? "running" : "paused" })}
            onNext={advance}
            onClose={() => setRun(null)}
          />
        )}
        {presetsOpen && (
          <div className="preset-menu glass">
            <div className="preset-heading">
              <span className="eyebrow">
                {inputKind === "write" ? "选择一个变化，看看记忆如何演化" : "从一个问题，沿证据寻找答案"}
              </span>
              <button className="icon-button" onClick={() => setPresetsOpen(false)} aria-label="关闭示例">
                <Icon name="close" size={15} />
              </button>
            </div>
            {inputKind === "write" ? (
              <div className="preset-grid">
                {scenarios.map((s) => (
                  <button
                    key={s.id}
                    disabled={used.includes(s.id)}
                    onClick={() => {
                      setText(s.text);
                      setPresetsOpen(false);
                      inputRef.current?.focus();
                    }}
                  >
                    <span className={`preset-action ${s.action}`}>{s.action}</span>
                    <span>
                      <strong>{s.label}</strong>
                      <small>{used.includes(s.id) ? "本会话已体验" : s.text}</small>
                    </span>
                    <Icon name="arrow" size={14} />
                  </button>
                ))}
              </div>
            ) : (
              <div className="query-presets">
                {queryPresets.map((q) => (
                  <button
                    key={q}
                    onClick={() => {
                      setText(q);
                      setPresetsOpen(false);
                      inputRef.current?.focus();
                    }}
                  >
                    <Icon name="search" size={15} />
                    {q}
                    <Icon name="arrow" size={14} />
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        <form
          className="composer glass"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <div className="composer-top">
            <div className="composer-tabs">
              <button
                type="button"
                className={inputKind === "write" ? "active" : ""}
                aria-pressed={inputKind === "write"}
                onClick={() => {
                  setInputKind("write");
                  setText("");
                }}
              >
                <Icon name="plus" size={14} />
                新增记忆
              </button>
              <button
                type="button"
                className={inputKind === "query" ? "active" : ""}
                aria-pressed={inputKind === "query"}
                onClick={() => {
                  setInputKind("query");
                  setText("");
                }}
              >
                <Icon name="search" size={14} />
                查询记忆
              </button>
            </div>
            <button
              type="button"
              className="example-trigger"
              onClick={() => setPresetsOpen(!presetsOpen)}
              aria-expanded={presetsOpen}
            >
              <Icon name="spark" size={13} />
              试试示例
              <Icon name="chevron" size={13} />
            </button>
          </div>
          <div className="composer-input">
            <textarea
              ref={inputRef}
              rows={1}
              aria-label={inputKind === "write" ? "输入新的记忆" : "输入查询问题"}
              maxLength={2000}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder={inputKind === "write" ? "此刻，有什么值得记住？" : "你想从记忆中找到什么？"}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  submit();
                }
              }}
            />
            <button
              className="send-button"
              type="submit"
              disabled={!text.trim() || busy}
              aria-label={inputKind === "write" ? "添加模拟记忆" : "查询模拟记忆"}
            >
              <Icon name={busy ? "time" : "send"} size={20} />
            </button>
          </div>
          <div className="composer-footer">
            <span>
              <i />
              仅本地模拟 · 不连接模型或数据库
            </span>
            <span>
              ↵ 发送 <kbd>⌘ / Ctrl K</kbd>
            </span>
          </div>
        </form>
        <p className="dock-tagline">A living space for evolving memory.</p>
      </div>
      {toast && (
        <div className="toast glass" role="status">
          <Icon name="check" size={16} />
          {toast}
        </div>
      )}
      {settingsOpen && (
        <>
          <button
            className="popover-backdrop"
            aria-label="关闭设置浮层"
            onClick={() => setSettingsOpen(false)}
          />
          <div className="settings-panel glass" ref={settingsRef} aria-label="空间设置">
            <div className="panel-top">
              <h2>空间设置</h2>
              <button className="icon-button" aria-label="关闭设置" onClick={() => setSettingsOpen(false)}>
                <Icon name="close" />
              </button>
            </div>
            <label className="toggle-row">
              <span>
                <strong>减少动态效果</strong>
                <small>保留阶段状态，关闭流动与平移动画</small>
              </span>
              <input type="checkbox" checked={reduced} onChange={(e) => setReduced(e.target.checked)} />
            </label>
            <div className="settings-note">
              <Icon name="eye" />
              <p>这是独立的界面原型。示例由本地规则驱动；刷新后恢复初始数据，浏览器不会发送模型请求。</p>
            </div>
            <button className="secondary-button full" onClick={exportData}>
              <Icon name="download" size={16} />
              导出模拟空间
            </button>
            <button className="secondary-button full" onClick={() => setResetDialog("seed")} disabled={busy}>
              <Icon name="reset" size={16} />
              重置模拟数据
            </button>
            <div className="prototype-version">
              Light Narrative Canvas · v1
              <br />
              演示时钟固定为 2026.10.23
            </div>
          </div>
        </>
      )}
      {resetDialog && (
        <div className="modal-backdrop" onClick={() => setResetDialog(null)}>
          <div
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="reset-title"
            className="reset-dialog glass"
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => {
              if (e.key === "Tab") {
                const buttons = e.currentTarget.querySelectorAll("button");
                if (e.shiftKey && document.activeElement === buttons[0]) {
                  e.preventDefault();
                  buttons[buttons.length - 1].focus();
                } else if (!e.shiftKey && document.activeElement === buttons[buttons.length - 1]) {
                  e.preventDefault();
                  buttons[0].focus();
                }
              }
            }}
          >
            <span className="dialog-icon">
              <Icon name="reset" size={24} />
            </span>
            <h2 id="reset-title">{resetDialog === "seed" ? "恢复初始记忆空间？" : "开始一个空白空间？"}</h2>
            <p>当前页面中的模拟改动将被替换。需要保留时，请先导出模拟空间。</p>
            <div>
              <button autoFocus className="secondary-button" onClick={() => setResetDialog(null)}>
                取消
              </button>
              <button className="primary-button" onClick={() => reset(resetDialog)}>
                确认{resetDialog === "seed" ? "恢复" : "新建"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
