import React, { useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { ArtifactSummary } from "./ArtifactSummary";
import {
  ReactFlow,
  Background,
  Controls,
  Handle,
  Position,
  MarkerType,
  useReactFlow,
  type NodeProps,
  type Node,
  type Edge,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import "./style.css";

type Raw = Record<string, any>;
type Stage = {
  id: string;
  label: string;
  status: string;
  note: string;
  items: Raw[];
  elapsed_ms: number | null;
};
type Event = {
  id: string;
  episode_id: string;
  text: string;
  recorded_at: string;
  status: string;
  elapsed_ms: number | null;
  stages: Stage[];
  processing_events?: Raw[];
};
type Scene = {
  id: string;
  artifact: string;
  sha256: string;
  events: Event[];
  query_events?: Event[];
  assertions: Raw[];
  queries: Raw[];
  model: string;
  mode: string;
};
const names: Record<string, string> = {
  recorded: "已记录",
  unrecorded: "未记录",
  skipped: "未执行",
  failed: "执行失败",
  partial: "局部成功",
  supported: "有支持",
  unknown: "不确定",
  conflicting: "存在冲突",
  not_applicable: "不适用",
  uncertain_evidence: "不确定证据",
  evidence_found: "找到证据",
  insufficient_evidence: "证据不足",
  search_incomplete: "搜索不完整",
  processed: "已处理",
  applied: "已应用",
  current_fact: "事实",
  preference: "偏好",
  preference_fact: "偏好",
  plan: "计划",
  uncertain: "不确定",
  latest_known: "最新已知状态",
  strict_history: "严格历史状态",
  pass: "通过",
  revise: "需修订",
  defer: "暂缓",
  pending: "未修订",
};
const graphZones = [
  { id: "profile", label: "画像与身份", color: "#7d9bc7", angle: -Math.PI * 0.5 },
  { id: "preference", label: "偏好与习惯", color: "#c18aaf", angle: -Math.PI * 0.1 },
  { id: "skills", label: "技能与工具", color: "#6ba79d", angle: Math.PI * 0.25 },
  { id: "projects", label: "项目与关联", color: "#d19d61", angle: Math.PI * 0.58 },
  { id: "events", label: "事件与历史", color: "#8e91c8", angle: Math.PI * 0.9 },
  { id: "plans", label: "计划与假设", color: "#c9a35f", angle: Math.PI * 1.28 },
  { id: "facts", label: "事实与状态", color: "#7895b4", angle: Math.PI * 1.67 },
] as const;
const graphZone = (edge: Raw, input?: Raw) => {
  const predicate = String(edge.predicate || "").toLowerCase();
  const modality = String(input?.record?.memory?.modality || input?.memory?.modality || "").toLowerCase();
  if (modality.includes("plan") || modality.includes("hypothesis") || predicate.includes("plan")) return "plans";
  if (/like|prefer|喜欢|偏好|兴趣|爱吃/.test(predicate)) return "preference";
  if (/participat|project|task|member|项目|参与|负责/.test(predicate)) return "projects";
  if (/use|tool|skill|language|使用|工具|技能|语言/.test(predicate)) return "skills";
  if (/live|residen|office|workplace|identity|居住|办公|身份/.test(predicate)) return "profile";
  if (/event|change|move|attend|history|事件|搬|参加|历史/.test(predicate)) return "events";
  return "facts";
};
const graphRing = (edge: Raw, input?: Raw) => {
  const modality = String(input?.record?.memory?.modality || input?.memory?.modality || "").toLowerCase();
  if (modality.includes("plan") || modality.includes("hypothesis") || modality.includes("uncertain")) return 3;
  if (input?.record?.memory?.valid_to || modality.includes("historical")) return 2;
  return edge.temporal_status === "supported" ? 1 : 2;
};
const label = (s: string) => names[s] || s;
const pretty = (v: unknown) => JSON.stringify(v, null, 2);
const shortDate = (s?: string) =>
  s
    ? s.replace("T", " ").replace(/(?:\.\d+)?(?:Z|\+\d\d:\d\d)$/, "")
    : "未记录";
const metric = (n?: number | null) =>
  n == null
    ? "耗时未记录"
    : n < 1000
      ? `${n.toFixed(1)} ms`
      : `${(n / 1000).toFixed(2)} s`;
async function api<T>(route: string, id?: string): Promise<T> {
  const r = await fetch(
    `/api/workbench/${route}${id ? "?id=" + encodeURIComponent(id) : ""}`,
  );
  if (!r.ok) throw new Error((await r.json()).error || `HTTP ${r.status}`);
  return r.json();
}
function Icon({ name, size = 18 }: { name: string; size?: number }) {
  const paths: Record<string, React.ReactNode> = {
    flow: (
      <>
        <rect x="3" y="3" width="6" height="6" rx="1" />
        <rect x="15" y="15" width="6" height="6" rx="1" />
        <path d="M9 6h9v9M6 9v9h9" />
      </>
    ),
    time: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    graph: (
      <>
        <circle cx="5" cy="12" r="3" />
        <circle cx="18" cy="5" r="3" />
        <circle cx="18" cy="19" r="3" />
        <path d="m8 10 7-4M8 14l7 4" />
      </>
    ),
    review: (
      <>
        <rect x="5" y="3" width="14" height="18" rx="2" />
        <path d="M9 8h6M9 12h6m-6 4 2 2 4-4" />
      </>
    ),
    search: (
      <>
        <circle cx="10" cy="10" r="6" />
        <path d="m15 15 5 5" />
      </>
    ),
    arrow: <path d="m9 5 7 7-7 7" />,
    play: <path d="m8 5 11 7-11 7Z" />,
    pause: <path d="M8 5v14M16 5v14" />,
    step: (
      <>
        <path d="m6 5 9 7-9 7Z" />
        <path d="M19 5v14" />
      </>
    ),
    source: (
      <>
        <path d="M4 5h16v12H9l-5 4Z" />
        <path d="M8 9h8M8 13h5" />
      </>
    ),
    check: <path d="m5 12 4 4L19 6" />,
    close: <path d="m6 6 12 12M18 6 6 18" />,
    export: (
      <>
        <path d="M12 3v12m-4-4 4 4 4-4M4 16v5h16v-5" />
      </>
    ),
    layers: (
      <>
        <path d="m12 3 10 5-10 5L2 8Zm-10 9 10 5 10-5M2 16l10 5 10-5" />
      </>
    ),
  };
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name] || paths.layers}
    </svg>
  );
}
function Badge({ value }: { value: string }) {
  return (
    <span className={"badge " + value}>
      {["failed", "conflicting", "parse_error"].includes(value)
        ? "× "
        : ["unknown", "uncertain", "uncertain_evidence"].includes(value)
          ? "△ "
          : ""}
      {label(value)}
    </span>
  );
}
function Json({
  value,
  open = false,
  title = "完整原始记录",
}: {
  value: unknown;
  open?: boolean;
  title?: string;
}) {
  return (
    <details className="json" open={open}>
      <summary>{title}</summary>
      <pre>{pretty(value)}</pre>
    </details>
  );
}
function download(name: string, value: unknown) {
  const url = URL.createObjectURL(
    new Blob([pretty(value)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
function FlowNode({ data }: NodeProps) {
  const d = data as Raw;
  return (
    <div
      className={`flow-card ${d.active ? "active" : ""} ${d.child ? "child" : ""}`}
    >
      <Handle
        type="target"
        position={d.upward ? Position.Bottom : Position.Top}
      />
      <div className="node-top">
        <span className="node-number">{d.number}</span>
        <Badge value={d.status} />
      </div>
      <strong>{d.title}</strong>
      <div className="node-bottom">
        <span>{d.subtitle}</span>
        {d.count > 0 && (
          <button
            className="nodrag nopan expand"
            aria-label={`${d.expanded ? "收起" : "展开"}${d.title}`}
            onClick={(e) => {
              e.stopPropagation();
              d.toggle();
            }}
          >
            {d.expanded ? "−" : "+"} {d.count}
          </button>
        )}
      </div>
      <Handle
        type="source"
        position={d.upward ? Position.Top : Position.Bottom}
      />
    </div>
  );
}
function SemanticNode({ data }: NodeProps) {
  const d = data as Raw;
  return (
    <div className={`semantic-node semantic-zone-${d.zone || "facts"}`}>
      <Handle type="target" position={Position.Left} />
      <span className="semantic-node-zone">{d.zoneLabel}</span>
      <strong>{d.label}</strong>
      {d.ringLabel && <small>{d.ringLabel}</small>}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
function ZoneLabelNode({ data }: NodeProps) {
  const d = data as Raw;
  return (
    <div className="graph-zone-label" style={{ borderColor: d.color, color: d.color }}>
      {d.label}
    </div>
  );
}
const nodeTypes = { stage: FlowNode, semantic: SemanticNode, zoneLabel: ZoneLabelNode };
function FitOnResize() {
  const { fitView } = useReactFlow();
  useEffect(() => {
    const element = document.querySelector(".react-flow");
    if (!element) return;
    let frame = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        void fitView({ padding: 0.17, duration: 0 });
      });
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [fitView]);
  return null;
}
const views = [
  { id: "flow", title: "工作台", icon: "flow" },
  { id: "time", title: "记忆与时间线", icon: "time" },
  { id: "graph", title: "知识图谱", icon: "graph" },
  { id: "review", title: "实验审查", icon: "review" },
];

function App() {
  const [catalog, setCatalog] = useState<Raw>();
  const [error, setError] = useState("");
  const [view, setView] = useState("flow");
  const [run, setRun] = useState("TM-S1-001");
  const [scene, setScene] = useState<Scene>();
  const [eventIndex, setEventIndex] = useState(0);
  const [flowKind, setFlowKind] = useState("write");
  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [detail, setDetail] = useState<Raw | null>(null);
  const [tab, setTab] = useState("detail");
  const [search, setSearch] = useState("");
  const [command, setCommand] = useState(false);
  const [history, setHistory] = useState(false);
  const [reduced, setReduced] = useState(
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const [graphId, setGraphId] = useState("TM-S2-001-Q3");
  const [graph, setGraph] = useState<Raw>();
  const [graphLayout, setGraphLayout] = useState<"linear" | "radial">("radial");
  const [review, setReview] = useState<Raw>();
  const [queryIndex, setQueryIndex] = useState(0);
  const [note, setNote] = useState("");
  const [draft, setDraft] = useState("pending");
  const [saved, setSaved] = useState("");
  useEffect(() => {
    api<Raw>("catalog")
      .then(setCatalog)
      .catch((e) => setError(e.message));
  }, []);
  useEffect(() => {
    let active = true;
    setScene(undefined);
    setFlowKind("write");
    setEventIndex(0);
    setStep(0);
    setPlaying(false);
    setDetail(null);
    setExpanded(new Set());
    setHistory(false);
    setError("");
    api<Scene>("scene", run)
      .then((d) => {
        if (active) setScene(d);
      })
      .catch((e) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [run]);
  useEffect(() => {
    if (view !== "graph") return;
    let active = true;
    setGraph(undefined);
    setDetail(null);
    setError("");
    api<Raw>("graph", graphId)
      .then((d) => {
        if (active) setGraph(d);
      })
      .catch((e) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [view, graphId]);
  useEffect(() => {
    if (view !== "review") return;
    let active = true;
    setReview(undefined);
    setQueryIndex(0);
    setError("");
    if (run !== "state-demo")
      api<Raw>("review", run)
        .then((d) => {
          if (active) setReview(d);
        })
        .catch((e) => {
          if (active) setError(e.message);
        });
    return () => {
      active = false;
    };
  }, [view, run]);
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key === "k") {
        e.preventDefault();
        setCommand((v) => !v);
      }
      if (e.key === "Escape") {
        setCommand(false);
        setHistory(false);
      }
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);
  useEffect(() => {
    if (!command && !history) return;
    const previous = document.activeElement as HTMLElement | null;
    const dialog = document.querySelector<HTMLElement>('[role="dialog"]');
    const focusable = () =>
      Array.from(
        dialog?.querySelectorAll<HTMLElement>(
          'button, a, input, select, textarea, [tabindex="0"]',
        ) || [],
      );
    focusable()[0]?.focus();
    function trap(e: KeyboardEvent) {
      if (e.key !== "Tab") return;
      const items = focusable();
      if (!items.length) return;
      if (e.shiftKey && document.activeElement === items[0]) {
        e.preventDefault();
        items.at(-1)?.focus();
      } else if (!e.shiftKey && document.activeElement === items.at(-1)) {
        e.preventDefault();
        items[0].focus();
      }
    }
    window.addEventListener("keydown", trap);
    return () => {
      window.removeEventListener("keydown", trap);
      previous?.focus();
    };
  }, [command, history]);
  const flowEvents =
    flowKind === "query" ? scene?.query_events || [] : scene?.events || [];
  const event = flowEvents[eventIndex];
  const currentStage = event?.stages[step];
  useEffect(() => {
    if (!playing || !event) return;
    const timer = setInterval(
      () =>
        setStep((s) => {
          if (s >= event.stages.length - 1) {
            setPlaying(false);
            return s;
          }
          return s + 1;
        }),
      1100 / speed,
    );
    return () => clearInterval(timer);
  }, [playing, speed, event]);
  useEffect(() => {
    setDetail(null);
  }, [eventIndex, view]);
  const selectedQuery = review?.rows[queryIndex];
  const noteKey =
    catalog && selectedQuery
      ? `temporalmemory.workbench.v1.${catalog.archive_sha256}.${selectedQuery.query.query_id}`
      : "";
  useEffect(() => {
    setSaved("");
    try {
      const n = JSON.parse(localStorage.getItem(noteKey) || "{}");
      setNote(n.note || "");
      setDraft(n.decision || "pending");
    } catch {
      setNote("");
      setDraft("pending");
    }
  }, [noteKey]);
  function selectEvent(i: number) {
    setEventIndex(i);
    setStep(0);
    setExpanded(new Set());
    setPlaying(false);
    setHistory(false);
  }
  function sourceJump(eid: string) {
    const i =
      scene?.events.findIndex((e) => e.episode_id === eid || e.id === eid) ??
      -1;
    if (i >= 0) {
      setFlowKind("write");
      setView("flow");
      selectEvent(i);
      setTab("source");
    }
  }
  const flow = useMemo(() => {
    if (!event) return { nodes: [], edges: [] };
    const nodes: Node[] = [];
    const edges: Edge[] = [];
    event.stages.forEach((s, i) => {
      // Two lanes are visually ordered by numbered connectors, not parallel execution.
      const col = i < 4 ? 0 : 1;
      const row = i < 4 ? i : 7 - i;
      const x = col * 300;
      const y = row * 155;
      const toggle = () =>
        setExpanded((old) => {
          const n = new Set(old);
          n.has(s.id) ? n.delete(s.id) : n.add(s.id);
          return n;
        });
      nodes.push({
        id: s.id,
        type: "stage",
        position: { x, y },
        data: {
          title: s.label,
          number: String(i + 1).padStart(2, "0"),
          status: s.status,
          subtitle: metric(s.elapsed_ms),
          count: s.items.length,
          upward: col === 1,
          active: i === step,
          expanded: expanded.has(s.id),
          toggle,
        },
        selected: i === step,
      });
      if (i)
        edges.push({
          id: `e${i}`,
          source: event.stages[i - 1].id,
          target: s.id,
          type: "smoothstep",
          animated:
            playing && !reduced && i === step && s.status === "recorded",
          style: {
            stroke: i <= step ? "#4476e9" : "#ccd4e0",
            strokeDasharray: s.status === "skipped" ? "4 5" : undefined,
          },
          markerEnd: { type: MarkerType.ArrowClosed, color: "#8e9db3" },
        });
      if (expanded.has(s.id))
        s.items.forEach((item, j) => {
          const id = `${s.id}:${j}`;
          nodes.push({
            id,
            type: "stage",
            position: {
              x: 650 + (j % 2) * 275,
              y: y + Math.floor(j / 2) * 140,
            },
            data: {
              title: item.trace?.task
                ? `${item.trace.task} · 尝试 ${item.trace.attempt}`
                : item.candidate?.object ||
                  item.memory?.object ||
                  item.event?.action ||
                  `记录 ${j + 1}`,
              number: `${i + 1}.${j + 1}`,
              status:
                item.trace?.status === "valid"
                  ? "recorded"
                  : item.trace?.status || s.status,
              subtitle: item.trace
                ? metric(item.trace.elapsed_ms)
                : "保存的产物",
              count: 0,
              child: true,
            },
          });
          edges.push({
            id: `branch-${id}`,
            source: s.id,
            target: id,
            type: "smoothstep",
            style: { stroke: "#9cacc6", strokeDasharray: "3 3" },
          });
        });
    });
    return { nodes, edges };
  }, [event, step, expanded, playing, reduced]);
  const graphFlow = useMemo(() => {
    if (!graph) return { nodes: [], edges: [] };
    const all = graph.snapshot.edges as Raw[];
    const labels = [
      ...new Set<string>(all.flatMap((e) => [e.subject, e.object])),
    ];
    const inputs = graph.snapshot.inputs || [];
    const inputFor = (edge: Raw) =>
      inputs.find((item: Raw) =>
        (edge.assertion_ids || []).includes(item.record?.assertion_id || item.assertion_id),
      );
    const pathIds = new Set(
      graph.answer.paths.flatMap((p: Raw) =>
        p.steps.map((s: Raw) => s.edge_id),
      ),
    );
    const center =
      all[0]?.subject || graph.snapshot.query.subject || graph.snapshot.query.user_id || "user";
    if (graphLayout === "linear") {
      return {
        nodes: labels.map((title, i) => ({
          id: title,
          type: "semantic",
          position: {
            x: i === 0 ? 50 : 420,
            y: i === 0 ? 160 : (i - 1) * 150 + 110,
          },
          data: {
            label: title === "user" ? "用户 · user" : title,
            zone: graphZone(all.find((e) => e.subject === title || e.object === title) || {}, inputFor(all.find((e) => e.subject === title || e.object === title) || {})),
            zoneLabel: "知识实体",
            ringLabel: "原始布局",
          },
          className: "entity-node",
          sourcePosition: Position.Right,
          targetPosition: Position.Left,
        })),
        edges: all.map((e) => ({
          id: e.edge_id,
          source: e.subject,
          target: e.object,
          label: `${e.predicate} · ${label(e.temporal_status)}`,
          type: "smoothstep",
          markerEnd: { type: MarkerType.ArrowClosed },
          style: {
            stroke: pathIds.has(e.edge_id) ? "#4476e9" : "#b6c0ce",
            strokeWidth: 2,
            strokeDasharray: e.temporal_status !== "supported" ? "6 5" : undefined,
          },
        })),
      };
    }
    const zoneById = new Map(graphZones.map((zone) => [zone.id, zone]));
    const nodeZone = new Map<string, (typeof graphZones)[number]["id"]>();
    const nodeRing = new Map<string, number>();
    all.forEach((edge) => {
      const input = inputFor(edge);
      const zone = graphZone(edge, input);
      const ring = graphRing(edge, input);
      [edge.subject, edge.object].forEach((entity) => {
        if (entity === center) return;
        if (!nodeZone.has(entity) || nodeZone.get(entity) === "facts") nodeZone.set(entity, zone);
        nodeRing.set(entity, Math.min(nodeRing.get(entity) || ring, ring));
      });
    });
    const centerX = 560;
    const centerY = 390;
    const nodes: Node[] = [
      {
        id: center,
        type: "semantic",
        position: { x: centerX - 63, y: centerY - 63 },
        data: { label: center === "user" ? "用户" : center, zone: "center", zoneLabel: "中心主体", ringLabel: "当前主体" },
        className: "entity-node semantic-center",
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
      },
    ];
    const grouped = new Map<(typeof graphZones)[number]["id"], string[]>();
    labels.filter((item) => item !== center).forEach((item) => {
      const zone = nodeZone.get(item) || "facts";
      const list = grouped.get(zone) || [];
      list.push(item);
      grouped.set(zone, list);
    });
    grouped.forEach((items, zoneId) => {
      const zone = zoneById.get(zoneId) || graphZones[graphZones.length - 1];
      items.forEach((title, index) => {
        const ring = nodeRing.get(title) || 2;
        const radius = ring === 1 ? 185 : ring === 2 ? 285 : 385;
        const spread = Math.min(0.68, Math.max(0.18, items.length * 0.12));
        const angle = zone.angle + (index - (items.length - 1) / 2) * (spread / Math.max(1, items.length - 1));
        nodes.push({
          id: title,
          type: "semantic",
          position: {
            x: centerX + Math.cos(angle) * radius - 88,
            y: centerY + Math.sin(angle) * radius - 36,
          },
          data: {
            label: title === "user" ? "用户" : title,
            zone: zone.id,
            zoneLabel: zone.label,
            ringLabel: ring === 1 ? "当前 / 有日期支持" : ring === 2 ? "历史 / 时间不完整" : "计划 / 假设 / 待确认",
          },
          className: `entity-node semantic-zone-${zone.id}`,
          sourcePosition: Position.Right,
          targetPosition: Position.Left,
        });
      });
    });
    graphZones.forEach((zone) => {
      nodes.push({
        id: `zone:${zone.id}`,
        type: "zoneLabel",
        position: {
          x: centerX + Math.cos(zone.angle) * 470 - 55,
          y: centerY + Math.sin(zone.angle) * 470 - 16,
        },
        data: { label: zone.label, color: zone.color },
        selectable: false,
        draggable: false,
      });
    });
    return {
      nodes,
      edges: all.map((e) => ({
        id: e.edge_id,
        source: e.subject,
        target: e.object,
        label: `${e.predicate} · ${label(e.temporal_status)}`,
        type: "smoothstep",
        markerEnd: { type: MarkerType.ArrowClosed },
        style: {
          stroke: pathIds.has(e.edge_id) ? "#4476e9" : "#b6c0ce",
          strokeWidth: 2,
          strokeDasharray:
            e.temporal_status !== "supported" ? "6 5" : undefined,
        },
      })),
    };
  }, [graph, graphLayout]);
  const visibleAssertions =
    scene?.assertions.filter(
      (a) => event && new Date(a.known_at) <= new Date(event.recorded_at),
    ) || [];
  const detailValue = detail?.value ?? currentStage?.items;
  const title = views.find((v) => v.id === view)?.title;
  const auditMessages =
    view === "graph"
      ? Array.from(
          new Map<string, Raw>(
            (graph?.snapshot.inputs || []).map((i: Raw) => [
              i.source.episode_id,
              {
                id: i.source.episode_id,
                text: i.source.source_text,
                recorded_at: i.source.recorded_at,
              },
            ]),
          ).values(),
        )
      : scene?.events || [];
  function saveNote() {
    try {
      localStorage.setItem(
        noteKey,
        pretty({
          note,
          decision: draft,
          query_id: selectedQuery.query.query_id,
          archive_sha256: catalog?.archive_sha256,
          updated_at: new Date().toISOString(),
        }),
      );
      setSaved("已保存在此浏览器；未修改正式审批");
    } catch {
      setSaved("浏览器存储不可用，请导出笔记");
    }
  }
  return (
    <div className={`app ${reduced ? "reduce-motion" : ""}`}>
      <aside className="navigation">
        <a
          href="#"
          className="brand"
          onClick={(e) => {
            e.preventDefault();
            setView("flow");
          }}
        >
          <span className="brand-mark">
            <Icon name="layers" size={22} />
          </span>
          <span>
            Temporal<span className="brand-light">Memory</span>
            <small>RESEARCH WORKSPACE</small>
          </span>
        </a>
        <button className="command-button" onClick={() => setCommand(true)}>
          <Icon name="search" />
          <span>快速前往</span>
          <kbd>Ctrl K</kbd>
        </button>
        <div className="nav-label">研究工作空间</div>
        <nav>
          {views.map((v) => (
            <button
              key={v.id}
              data-view={v.id}
              className={view === v.id ? "selected" : ""}
              onClick={() => {
                setView(v.id);
                setFlowKind("write");
                selectEvent(0);
              }}
            >
              <Icon name={v.icon} />
              {v.title}
              {view === v.id && <span className="nav-dot" />}
            </button>
          ))}
        </nav>
        <div className="nav-bottom">
          <div className="local-status">
            <span /> 本地 · 只读归档
          </div>
          <p>追溯每一次记忆演化</p>
          <a href="/legacy" target="_blank" rel="noreferrer">
            <Icon name="review" size={15} /> 原有审批工具 ↗
          </a>
          <button
            className="motion-switch"
            onClick={() => {
              setReduced(!reduced);
              setPlaying(false);
            }}
          >
            {reduced ? "✓ " : ""}减少动画
          </button>
          <span className="version">WORKBENCH / v1.0</span>
        </div>
      </aside>
      <div className="workspace">
        <header className="topbar">
          <div className="breadcrumb">
            研究空间 <Icon name="arrow" size={13} />
            <b>{title}</b>
          </div>
          <div className="top-right">
            <span className="read-only">只读回放</span>
            <span className="avatar">TM</span>
          </div>
        </header>
        <section className="page-heading">
          <div>
            <div className="eyebrow">TEMPORAL MEMORY LAB</div>
            <h1>{view === "flow" ? "让记忆的每一步，都有据可循。" : title}</h1>
            <p>
              {view === "flow"
                ? "从原始对话到记忆决策，展开真实记录中的处理过程。"
                : view === "graph"
                  ? "冻结查询的证据投影 · 图是已有断言的视图，不是另一套事实库。"
                  : view === "time"
                    ? "观察、获知与事实有效时间分别保留。未知边界不自动延伸。"
                    : "预测、原始参考与审批结论分栏查看；批准题目不等于批准预测。"}
            </p>
          </div>
          <button className="button quiet" onClick={() => setHistory(true)}>
            <Icon name="source" />
            {view === "graph" ? "截止前来源审查" : "完整消息审查"}
          </button>
        </section>
        <div className="run-bar">
          <span className="small-label">记录来源</span>
          {view === "graph" ? (
            <>
              <span className="mode-tag">冻结图谱 · 独立离线重分析</span>
              <span className="run-version">
                state-graph-v1 · {graph?.snapshot.query.user_id || "读取中"}
              </span>
            </>
          ) : (
            <>
              <select
                aria-label="选择运行"
                value={run}
                onChange={(e) => setRun(e.target.value)}
              >
                {catalog?.runs.map((r: Raw) => (
                  <option key={r.id} value={r.id}>
                    {r.id} · {r.title}
                  </option>
                ))}
              </select>
              <span className="mode-tag">{scene?.mode || "读取归档…"}</span>
              <span className="run-version">
                {catalog?.runs.find((r: Raw) => r.id === run)?.version}
              </span>
            </>
          )}
          <span className="spacer" />
          <span className="api-zero">
            新增 API 调用 <b>0</b>
          </span>
        </div>
        {error && (
          <div className="error" role="alert">
            读取失败：{error}
            <button onClick={() => window.location.reload()}>重新加载</button>
          </div>
        )}
        {!catalog || !scene ? (
          <div className="empty" role="status">
            {error ? "请检查本地归档与服务。" : "正在校验并读取归档…"}
          </div>
        ) : (
          <>
            {view === "flow" && event && (
              <div className="flow-layout">
                <aside className="event-panel">
                  <div className="panel-heading">
                    <b>{flowKind === "write" ? "会话事件" : "保存的查询"}</b>
                    <span>{flowEvents.length} 条</span>
                  </div>
                  {scene.query_events && (
                    <div className="flow-kind">
                      <button
                        className={flowKind === "write" ? "selected" : ""}
                        onClick={() => {
                          setFlowKind("write");
                          selectEvent(0);
                        }}
                      >
                        写入回放
                      </button>
                      <button
                        className={flowKind === "query" ? "selected" : ""}
                        onClick={() => {
                          setFlowKind("query");
                          selectEvent(0);
                        }}
                      >
                        查询回放
                      </button>
                    </div>
                  )}
                  <label className="search-field">
                    <Icon name="search" size={15} />
                    <input
                      aria-label="搜索事件"
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="搜索原文或事件 ID"
                    />
                  </label>
                  <div className="event-list">
                    {flowEvents.map(
                      (e, i) =>
                        (!search ||
                          (e.text + e.id)
                            .toLowerCase()
                            .includes(search.toLowerCase())) && (
                          <button
                            key={e.id}
                            data-event={i}
                            className={`event-item ${i === eventIndex ? "selected" : ""}`}
                            onClick={() => selectEvent(i)}
                          >
                            <div>
                              <span className="event-id">
                                {e.id.split("-").slice(-1)}
                              </span>
                              <time>{e.recorded_at.slice(5, 10)}</time>
                            </div>
                            <p>{e.text}</p>
                            <span className="event-meta">
                              {i === eventIndex ? "正在查看" : label(e.status)}
                              <Icon name="arrow" size={12} />
                            </span>
                          </button>
                        ),
                    )}
                  </div>
                  <div className="source-lock">
                    <Icon name="layers" size={16} />
                    <span>
                      原始记录已冻结
                      <small>SHA256 · {scene.sha256.slice(0, 12)}</small>
                    </span>
                  </div>
                </aside>
                <section className="flow-center">
                  <div className="canvas-heading">
                    <div>
                      <b>
                        {flowKind === "write"
                          ? "写入数据流"
                          : "查询数据流 · Ours"}
                      </b>
                      <span>阶段归类 · 展开保存产物</span>
                    </div>
                    <span className="canvas-key">
                      <i />
                      产物记录 <i className="dash" />
                      未执行
                    </span>
                  </div>
                  <div className="canvas">
                    <ReactFlow
                      key={event.id + [...expanded].join(",")}
                      nodes={flow.nodes}
                      edges={flow.edges}
                      nodeTypes={nodeTypes}
                      fitView
                      fitViewOptions={{ padding: 0.17 }}
                      minZoom={0.25}
                      maxZoom={1.6}
                      nodesDraggable={false}
                      onNodeClick={(_, node) => {
                        const [id, item] = node.id.split(":");
                        const i = event.stages.findIndex((s) => s.id === id);
                        setPlaying(false);
                        if (item == null) {
                          setStep(i);
                          setDetail(null);
                        } else {
                          setStep(i);
                          setDetail({
                            title: `${event.stages[i].label} · 记录 ${Number(item) + 1}`,
                            value: event.stages[i].items[Number(item)],
                          });
                        }
                        setTab("detail");
                      }}
                    >
                      <Background color="#d8e0ec" gap={22} size={1} />
                      <FitOnResize />
                      <Controls showInteractive={false} />
                    </ReactFlow>
                  </div>
                  <div className="event-timeline" aria-label="事件时间线">
                    {flowEvents.map((e, i) => (
                      <button
                        key={e.id}
                        className={i === eventIndex ? "selected" : ""}
                        onClick={() => selectEvent(i)}
                      >
                        {e.id.split("-").pop()}
                        <span>{e.recorded_at.slice(5, 10)}</span>
                      </button>
                    ))}
                  </div>
                  <div className="playback">
                    <button
                      className="play-button"
                      aria-label={playing ? "暂停回放" : "播放回放"}
                      onClick={() => {
                        setDetail(null);
                        if (step === 7) setStep(0);
                        setPlaying(!playing);
                      }}
                    >
                      <Icon name={playing ? "pause" : "play"} size={16} />
                    </button>
                    <button
                      className="icon-button"
                      aria-label="单步前进"
                      onClick={() => {
                        setDetail(null);
                        setPlaying(false);
                        setStep((s) => Math.min(7, s + 1));
                      }}
                    >
                      <Icon name="step" size={17} />
                    </button>
                    <input
                      aria-label="回放阶段"
                      type="range"
                      min="0"
                      max="7"
                      value={step}
                      onChange={(e) => {
                        setDetail(null);
                        setPlaying(false);
                        setStep(Number(e.target.value));
                      }}
                    />
                    <span>{step + 1} / 8</span>
                    <select
                      aria-label="回放倍速"
                      value={speed}
                      onChange={(e) => setSpeed(Number(e.target.value))}
                    >
                      <option value={0.5}>0.5×</option>
                      <option value={1}>1×</option>
                      <option value={2}>2×</option>
                    </select>
                  </div>
                  <div className="playback-note">
                    演示节奏，不代表真实耗时 · 事件实测{" "}
                    {metric(event.elapsed_ms)} · 不重新执行模型
                    <br />
                    同类产物归入阶段；候选间的交错与重试以保存记录为准
                  </div>
                </section>
                <aside className="inspector">
                  <div className="panel-heading">
                    <b>步骤详情</b>
                    <span className="small-label">INSPECTOR</span>
                  </div>
                  <div className="tabs">
                    <button
                      className={tab === "detail" ? "selected" : ""}
                      onClick={() => setTab("detail")}
                    >
                      输入与输出
                    </button>
                    <button
                      className={tab === "source" ? "selected" : ""}
                      onClick={() => setTab("source")}
                    >
                      原始证据
                    </button>
                  </div>
                  <div className="inspector-body">
                    {tab === "source" ? (
                      <>
                        <h2>
                          {flowKind === "query" ? "原始问题" : "消息原文"}
                        </h2>
                        <blockquote>{event.text}</blockquote>
                        <dl>
                          <dt>事件 ID</dt>
                          <dd>{event.id}</dd>
                          <dt>
                            {flowKind === "query"
                              ? "查询获知截止"
                              : "系统获知时间"}
                          </dt>
                          <dd>{shortDate(event.recorded_at)}</dd>
                          <dt>来源 Episode</dt>
                          <dd>{event.episode_id || "查询不是消息断言"}</dd>
                        </dl>
                        <p className="notice">
                          消息时间不等于事实开始或结束时间。
                        </p>
                        <Json
                          value={event.processing_events || []}
                          title="实际记录的阶段顺序"
                        />
                      </>
                    ) : (
                      <>
                        <div className="eyebrow">
                          STEP {String(step + 1).padStart(2, "0")}
                        </div>
                        <h2>{detail?.title || currentStage?.label}</h2>
                        <Badge value={currentStage?.status || "unrecorded"} />
                        <p className="detail-note">
                          {currentStage?.note ||
                            "以下字段直接来自保存的运行记录。"}
                        </p>
                        <button
                          className="source-quote"
                          onClick={() => setTab("source")}
                        >
                          <span>
                            <Icon name="source" size={15} /> 查看原文 ·{" "}
                            {event.id.split("-").pop()}
                          </span>
                          <p>{event.text}</p>
                        </button>
                        {currentStage && (
                          <div className="detail-metrics">
                            <div>
                              <span>保存的条目</span>
                              <b>{currentStage.items.length}</b>
                            </div>
                            <div>
                              <span>阶段耗时</span>
                              <b>{metric(currentStage.elapsed_ms)}</b>
                            </div>
                          </div>
                        )}
                        <ArtifactSummary value={detailValue} />
                        {!currentStage?.items.length && !detail ? (
                          <p className="notice">
                            {currentStage?.status === "skipped"
                              ? "此运行没有执行该阶段。切换到相应版本的记录查看。"
                              : currentStage?.status === "recorded"
                                ? "记录为空集合，本阶段未返回条目。"
                                : "无可回放明细；不推断成功、失败或零耗时。"}
                          </p>
                        ) : (
                          <Json
                            value={detailValue}
                            open
                            title="查看保存字段 / 原始响应"
                          />
                        )}
                      </>
                    )}
                    <div className="provenance">
                      <b>来源定位</b>
                      <code>{scene.artifact}</code>
                      <small>{scene.sha256}</small>
                      <span>模型：{scene.model}</span>
                    </div>
                  </div>
                </aside>
              </div>
            )}
            {view === "time" && event && (
              <section className="content-scroll timeline-view">
                <div className="section-title">
                  <div>
                    <h2>记忆时间线</h2>
                    <p>
                      仅显示所选获知截止之前的断言；完整消息可在独立审查区域查看。
                    </p>
                  </div>
                  <select
                    aria-label="时间线获知截止"
                    value={eventIndex}
                    onChange={(e) => selectEvent(Number(e.target.value))}
                  >
                    {scene.events.map((e, i) => (
                      <option key={e.id} value={i}>
                        {shortDate(e.recorded_at)} · {e.id.split("-").pop()}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="timeline-banner">
                  <Icon name="time" />
                  <span>
                    known_as_of <b>{shortDate(event.recorded_at)}</b>
                  </span>
                  <span>{visibleAssertions.length} 条可见断言</span>
                </div>
                <div className="assertion-grid">
                  {visibleAssertions.map((a, i) => (
                    <article className="assertion-card" key={a.assertion_id}>
                      <div className="card-index">
                        断言 {String(i + 1).padStart(2, "0")}
                        <Badge value={a.memory.modality} />
                      </div>
                      <h3>
                        {a.memory.subject} <span>{a.memory.predicate}</span>{" "}
                        {a.memory.object}
                      </h3>
                      <blockquote>{a.evidence.evidence_text}</blockquote>
                      <dl>
                        <dt>获知时间</dt>
                        <dd>{shortDate(a.known_at)}</dd>
                        <dt>有效起始</dt>
                        <dd>{a.memory.valid_from || "未知"}</dd>
                        <dt>有效截止</dt>
                        <dd>{a.memory.valid_to || "未知，不代表持续有效"}</dd>
                        <dt>条件 / 极性</dt>
                        <dd>
                          {a.memory.condition || a.condition_scope || "未记录"}{" "}
                          / {a.polarity}
                        </dd>
                        <dt>当前观察</dt>
                        <dd>
                          {a.current_observation ? "是；不推断连续区间" : "否"}
                        </dd>
                      </dl>
                      <button
                        className="text-button"
                        onClick={() => sourceJump(a.episode_id)}
                      >
                        跳转原始消息 ↗
                      </button>
                      <Json value={a} />
                    </article>
                  ))}
                </div>
                {run === "state-demo" && (
                  <>
                    <h2>已保存的独立状态查询</h2>
                    <p className="notice">
                      查询有各自的获知截止，与上方断言筛选分别标注；不重新裁定。
                    </p>
                    {scene.queries
                      .filter(
                        (q) =>
                          new Date(q.decision.resolution.request.known_as_of) <=
                          new Date(event.recorded_at),
                      )
                      .map((q, i) => (
                        <Json
                          key={i}
                          value={q}
                          title={`${label(q.decision.resolution.request.mode)} · ${q.decision.resolution.request.valid_on || "最新"} · ${label(q.decision.resolution.status)} ${q.decision.resolution.value || ""} · 截止 ${shortDate(q.decision.resolution.request.known_as_of)}`}
                        />
                      ))}
                  </>
                )}
              </section>
            )}
            {view === "graph" && (
              <section className="graph-view">
                <div className="graph-toolbar">
                  <div>
                    <b>冻结查询</b>
                    <select
                      aria-label="选择图谱快照"
                      value={graphId}
                      onChange={(e) => setGraphId(e.target.value)}
                    >
                      {catalog.graphs.map((g: Raw) => (
                        <option key={g.id} value={g.id}>
                          {g.id.startsWith("probe_")
                            ? `事件探针 · ${shortDate(g.query.known_as_of)} · ${g.query.predicates.join(",")}`
                            : g.id}{" "}
                          · {label(g.query.mode)}
                        </option>
                      ))}
                    </select>
                    <label className="graph-layout-control">
                      <span>布局</span>
                      <select
                        aria-label="选择知识图谱布局"
                        value={graphLayout}
                        onChange={(e) =>
                          setGraphLayout(e.target.value as "linear" | "radial")
                        }
                      >
                        <option value="radial">语义环绕</option>
                        <option value="linear">关系罗列</option>
                      </select>
                    </label>
                  </div>
                  <span className="mode-tag">
                    独立离线重分析 · state-graph-v1
                  </span>
                </div>
                {!graph ? (
                  <div className="empty">读取图快照…</div>
                ) : (
                  <>
                    <div className="graph-meta">
                      <span>
                        获知截止{" "}
                        <b>{shortDate(graph.snapshot.query.known_as_of)}</b>
                      </span>
                      <span>
                        事实日期{" "}
                        <b>
                          {graph.snapshot.query.valid_on || "未指定 / 最新已知"}
                        </b>
                      </span>
                      <Badge value={graph.answer.status} />
                      <span>
                        展示资格边 {graph.snapshot.edges.length} · 返回路径{" "}
                        {graph.answer.paths.length}
                      </span>
                    </div>
                    <div className="graph-body">
                      <div className="graph-canvas">
                        <ReactFlow
                          key={`${graphId}-${graphLayout}`}
                          nodes={graphFlow.nodes}
                          edges={graphFlow.edges}
                          fitView
                          minZoom={0.3}
                          maxZoom={1.8}
                          nodesDraggable={false}
                          onEdgeClick={(_, edge) => {
                            const e = graph.snapshot.edges.find(
                              (e: Raw) => e.edge_id === edge.id,
                            );
                            setDetail({
                              title: `${e.subject} → ${e.object}`,
                              value: e,
                              inputs: graph.snapshot.inputs.filter((i: Raw) =>
                                e.assertion_ids.includes(i.record.assertion_id),
                              ),
                            });
                          }}
                          onNodeClick={(_, node) => {
                            const es = graph.snapshot.edges.filter(
                              (e: Raw) =>
                                e.subject === node.id || e.object === node.id,
                            );
                            setDetail({
                              title: node.data.label,
                              value: es,
                              inputs: graph.snapshot.inputs.filter((i: Raw) =>
                                es.some((e: Raw) =>
                                  e.assertion_ids.includes(
                                    i.record.assertion_id,
                                  ),
                                ),
                              ),
                            });
                          }}
                        >
                          <Background gap={26} color="#d8e0ec" />
                          <FitOnResize />
                          <Controls showInteractive={false} />
                        </ReactFlow>
                        {!graph.snapshot.edges.length && (
                          <div className="graph-empty">
                            没有符合本查询资格的事实边
                            <br />
                            <small>查看右侧信息缺口与排除依据</small>
                          </div>
                        )}
                        <div className="graph-legend">
                          内环：当前支持 · 中环：历史/时间不完整 · 外环：计划/待确认 ·
                          蓝色：返回路径中的事实边
                        </div>
                      </div>
                      <aside className="graph-inspector">
                        <h2>{detail?.title || "证据路径与边界"}</h2>
                        <p className="notice">
                          最新状态有支持，不证明路径上的事实在同一时刻成立。状态演化仅用于审计。
                        </p>
                        {detail ? (
                          <>
                            <Json
                              value={detail.value}
                              open
                              title="关系与裁定依据"
                            />
                            {detail.inputs?.map((i: Raw) => (
                              <article
                                key={i.record.assertion_id}
                                className="evidence"
                              >
                                <strong>{i.source.episode_id}</strong>
                                <blockquote>{i.source.source_text}</blockquote>
                                <small>
                                  获知：{shortDate(i.source.recorded_at)}
                                </small>
                                <button
                                  className="text-button"
                                  onClick={() => setHistory(true)}
                                >
                                  在截止前来源审查中查看 ↗
                                </button>
                                <Json value={i.annotation} title="时间注释" />
                              </article>
                            ))}
                            <button
                              className="text-button"
                              onClick={() => setDetail(null)}
                            >
                              返回路径概览
                            </button>
                          </>
                        ) : (
                          <>
                            <div className="budget">
                              <b>本答案实际证据预算</b>
                              <span>
                                事实 {graph.answer.budget.fact_count} /{" "}
                                {graph.snapshot.query.fact_budget}
                              </span>
                              <span>
                                断言 {graph.answer.budget.assertion_count} /{" "}
                                {graph.snapshot.query.assertion_budget}
                              </span>
                              <span>
                                原文 {graph.answer.budget.source_chars} /{" "}
                                {graph.snapshot.query.context_char_budget} 字符
                              </span>
                            </div>
                            {graph.answer.paths.map((p: Raw, i: number) => (
                              <Json
                                key={i}
                                value={p}
                                title={`路径 ${i + 1} · ${label(p.status)} · ${p.steps.length} 条事实`}
                              />
                            ))}
                            <Json
                              value={graph.answer.reasons}
                              title="信息缺口与查询理由"
                              open
                            />
                            <Json
                              value={graph.snapshot.exclusions}
                              title="排除 / 非事实断言"
                            />
                            <Json
                              value={graph.snapshot.transitions}
                              title="状态演化审计（不可遍历）"
                            />
                            <Json
                              value={graph.snapshot.resolutions}
                              title="共享状态裁定"
                            />
                            <Json
                              value={graph.snapshot.query}
                              title="完整查询与条件"
                            />
                          </>
                        )}
                        <div className="provenance">
                          <b>独立快照，不属于左侧选定的旧模型运行</b>
                          <code>{graph.artifact}</code>
                          <small>{graph.sha256}</small>
                        </div>
                      </aside>
                    </div>
                  </>
                )}
              </section>
            )}
            {view === "review" && (
              <section className="content-scroll review-view">
                {run === "state-demo" ? (
                  <div className="empty">
                    Mock 状态示例没有实验 gold 或审批题目。请选择 S1、S2 或 S6。
                  </div>
                ) : !review ? (
                  <div className="empty">读取冻结预测与原始参考…</div>
                ) : (
                  <>
                    <div className="section-title">
                      <div>
                        <h2>逐题审查</h2>
                        <p>
                          {review.run} · {review.protocol}
                        </p>
                      </div>
                      <a
                        className="button"
                        href="/legacy"
                        target="_blank"
                        rel="noreferrer"
                      >
                        完整审批 / 导入与导出 ↗
                      </a>
                    </div>
                    <div className="review-notice">
                      全局 19 题为用户采纳 AI
                      建议后的限定批准范围；非独立人工盲审，不能据此证明算法优势。此页显示已有预测，未重新评分。
                    </div>
                    <div className="query-tabs">
                      {review.rows.map((r: Raw, i: number) => (
                        <button
                          className={queryIndex === i ? "selected" : ""}
                          key={r.query.query_id}
                          onClick={() => setQueryIndex(i)}
                        >
                          {r.query.query_id.split("-").pop()}
                          <span>
                            {r.adjudication
                              ? label(r.adjudication.user_decision)
                              : "未批准"}
                          </span>
                        </button>
                      ))}
                    </div>
                    {selectedQuery && (
                      <>
                        <div className="question">
                          <span>
                            {selectedQuery.query.query_id} ·{" "}
                            {selectedQuery.query.query_type}
                          </span>
                          <h2>{selectedQuery.query.question}</h2>
                          <p>
                            获知截止{" "}
                            {shortDate(selectedQuery.query.known_as_of)}
                            　/　事实日期{" "}
                            {selectedQuery.query.valid_at || "未指定"}
                          </p>
                        </div>
                        <div className="compare-grid">
                          {Object.entries(selectedQuery.predictions).map(
                            ([v, raw]) => {
                              const p = raw as Raw | null;
                              return (
                                <article className="prediction" key={v}>
                                  <h3>
                                    {v === "Ours_no_path_time"
                                      ? "Ablation · 无路径时间检查"
                                      : v}
                                    <span>保存预测</span>
                                  </h3>
                                  <strong className="answer">
                                    {p?.value == null
                                      ? p?.answer_kind ||
                                        p?.status ||
                                        "缺失预测"
                                      : Array.isArray(p.value)
                                        ? p.value.join("、")
                                        : String(p.value)}
                                  </strong>
                                  <p>
                                    {p?.explanation ||
                                      p?.error_code ||
                                      "未记录解释"}
                                  </p>
                                  <div className="evidence-tags">
                                    {p?.evidence_event_ids?.map(
                                      (eid: string) => (
                                        <button
                                          key={eid}
                                          onClick={() => {
                                            const source =
                                              selectedQuery.visible_sources.find(
                                                (e: Raw) => e.event_id === eid,
                                              );
                                            setDetail({
                                              title: eid,
                                              value: source || {
                                                error: "此引用不在获知截止内",
                                              },
                                            });
                                          }}
                                        >
                                          {eid.split("-").pop()} ↗
                                        </button>
                                      ),
                                    )}
                                  </div>
                                  {selectedQuery.evidence_violations[v].length >
                                    0 && (
                                    <p className="error">
                                      存在截止后或不可用引用
                                    </p>
                                  )}
                                  <small>{metric(p?.elapsed_ms)}</small>
                                  <Json value={p} />
                                </article>
                              );
                            },
                          )}
                        </div>
                        <div className="review-lower">
                          <article className="reference">
                            <div className="eyebrow">
                              REFERENCE · 原包未改写
                            </div>
                            <h3>原始参考答案</h3>
                            <Json
                              value={selectedQuery.query.expected}
                              open
                              title="参考字段（不是模型输入）"
                            />
                            <h3>已有审批结论</h3>
                            <Badge
                              value={
                                selectedQuery.adjudication?.user_decision ||
                                "pending"
                              }
                            />
                            <p>
                              {selectedQuery.adjudication?.reason ||
                                "无审批记录"}
                            </p>
                            <p className="muted">
                              {selectedQuery.adjudication?.suggested_change}
                            </p>
                          </article>
                          <article className="notes">
                            <h3>
                              我的审查笔记 <span>本地草稿</span>
                            </h3>
                            <label>
                              草稿结论
                              <select
                                aria-label="草稿结论"
                                value={draft}
                                onChange={(e) => setDraft(e.target.value)}
                              >
                                {["pending", "pass", "revise", "defer"].map(
                                  (s) => (
                                    <option key={s} value={s}>
                                      {label(s)}
                                    </option>
                                  ),
                                )}
                              </select>
                            </label>
                            <textarea
                              aria-label="审查笔记"
                              value={note}
                              onChange={(e) => setNote(e.target.value)}
                              placeholder="记录证据、疑问和建议。不会改变 gold、批准范围或原实验。"
                            />
                            <div className="note-actions">
                              <button
                                className="button primary"
                                onClick={saveNote}
                              >
                                保存笔记
                              </button>
                              <button
                                className="button"
                                onClick={() =>
                                  download("TemporalMemory-review-note.json", {
                                    version: "workbench-note-v1",
                                    archive_sha256: catalog.archive_sha256,
                                    run: review.run,
                                    query_id: selectedQuery.query.query_id,
                                    decision: draft,
                                    note,
                                    formal_approval: false,
                                    changes_track_a: false,
                                  })
                                }
                              >
                                <Icon name="export" size={15} />
                                导出
                              </button>
                            </div>
                            <p role="status" className="muted">
                              {saved ||
                                "正式审批请使用保留的完整审批工具；本页笔记单独保存。"}
                            </p>
                          </article>
                        </div>
                        {detail && (
                          <div className="reference-preview">
                            <button
                              aria-label="关闭证据详情"
                              onClick={() => setDetail(null)}
                            >
                              <Icon name="close" />
                            </button>
                            <h3>{detail.title}</h3>
                            <Json
                              value={detail.value}
                              open
                              title="截止前可见原文"
                            />
                          </div>
                        )}
                      </>
                    )}
                  </>
                )}
              </section>
            )}
          </>
        )}
        <footer className="statusbar">
          <span>
            <i />
            档案回放 · 不写入实验库
          </span>
          <span>
            {catalog?.archive_sha256
              ? `完整性已校验 · ${catalog.archive_sha256.slice(0, 10)}`
              : "正在校验…"}
          </span>
          <span>在线写入与实时事件将在第三批接入</span>
        </footer>
      </div>
      {command && (
        <div className="modal-backdrop" onClick={() => setCommand(false)}>
          <section
            className="command-modal"
            role="dialog"
            aria-modal="true"
            aria-label="快速前往"
            onClick={(e) => e.stopPropagation()}
          >
            <h2>
              快速前往{" "}
              <button
                aria-label="关闭快捷入口"
                onClick={() => setCommand(false)}
              >
                <Icon name="close" />
              </button>
            </h2>
            {views.map((v, i) => (
              <button
                autoFocus={i === 0}
                key={v.id}
                onClick={() => {
                  setView(v.id);
                  setFlowKind("write");
                  selectEvent(0);
                  setCommand(false);
                }}
              >
                <Icon name={v.icon} />
                {v.title}
                <Icon name="arrow" size={14} />
              </button>
            ))}
            <small>Esc 关闭 · Tab 切换 · Enter 打开</small>
          </section>
        </div>
      )}
      {history && (
        <div className="modal-backdrop" onClick={() => setHistory(false)}>
          <section
            className="history-modal"
            role="dialog"
            aria-modal="true"
            aria-label="完整消息审查"
            onClick={(e) => e.stopPropagation()}
          >
            <h2>
              {view === "graph" ? "截止前来源审查" : "完整消息审查"}{" "}
              <button
                autoFocus
                aria-label="关闭消息审查"
                onClick={() => setHistory(false)}
              >
                <Icon name="close" />
              </button>
            </h2>
            <p className="notice">
              {view === "graph"
                ? "仅列本冻结快照中获知截止前可见的原文；审计来源全集不等于答案预算内的引用集合。"
                : "此区域包含本场景的完整消息，可能晚于当前查询截止；这些消息不会自动加入查询证据。"}
            </p>
            {auditMessages.map((e) => (
              <article key={e.id}>
                <strong>{e.id}</strong>
                <time>{shortDate(e.recorded_at)}</time>
                <blockquote>{e.text}</blockquote>
              </article>
            ))}
          </section>
        </div>
      )}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
