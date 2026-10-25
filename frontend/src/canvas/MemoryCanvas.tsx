import { useEffect, useMemo, useRef, useState } from "react";
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  BackgroundVariant,
  Handle,
  Position,
  MarkerType,
  BaseEdge,
  EdgeLabelRenderer,
  getBezierPath,
  applyNodeChanges,
  useReactFlow,
  type Node,
  type NodeProps,
  type EdgeProps,
  type Edge,
} from "@xyflow/react";
import { Icon } from "./Icon";
import type { GraphView } from "./api";
import { entityLabel, predicateLabel } from "./presentation";
import {
  dateSupport,
  isHistorical,
  kindLabel,
  shortDate,
  type Memory,
  type Mode,
  type Relation,
  type Scenario,
} from "./model";

type CardData = {
  memory?: Memory;
  label?: string;
  entity?: boolean;
  role?: string;
  historical?: boolean;
  highlighted?: boolean;
  faded?: boolean;
  strict?: boolean;
  date?: string;
  draft?: boolean;
  compact?: boolean;
  timeLabel?: string;
};
type CanvasNode = Node<CardData>;
function Ports() {
  return (
    <>
      <Handle id="in-left" type="target" position={Position.Left} />
      <Handle id="in-right" type="target" position={Position.Right} />
      <Handle id="out-left" type="source" position={Position.Left} />
      <Handle id="out-right" type="source" position={Position.Right} />
    </>
  );
}
function MemoryNode({ data, selected }: NodeProps<CanvasNode>) {
  const m = data.memory;
  if (data.entity)
    return (
      <div className={`entity-node ${selected ? "selected" : ""}`}>
        <Ports />
        <div className={`entity-avatar ${data.label === "林舟" ? "person-avatar" : ""}`}>
          {data.label === "林舟" ? "林" : <Icon name="graph" size={22} />}
        </div>
        <div>
          <strong>{data.label}</strong>
          <span>{data.label === "林舟" ? "记忆的主人" : data.role || "关联实体"}</span>
        </div>
      </div>
    );
  if (!m) return null;
  const tone =
    m.kind === "uncertain"
      ? "amber"
      : m.kind === "plan"
        ? "lavender"
        : m.kind === "preference"
          ? "blue"
          : "mint";
  const status = m.serverStatus ?? (data.draft
    ? "候选 · 尚未提交"
    : data.strict
      ? { supported: "该日有证据", unknown: "时间不确定", outside: "该日不适用" }[dateSupport(m, data.date!)]
      : data.historical
        ? "历史观察"
        : m.kind === "uncertain"
          ? "尚待确认"
          : m.kind === "plan"
            ? "未来计划"
            : "最新已知");
  return (
    <div
      className={`memory-node ${tone} ${selected ? "selected" : ""} ${data.historical ? "historical" : ""} ${data.highlighted ? "highlighted" : ""} ${data.faded ? "faded" : ""} ${data.draft ? "draft-node" : ""} ${data.compact ? "compact-node" : ""}`}
    >
      {data.timeLabel && <div className="node-time-label">{data.timeLabel}</div>}
      <Ports />
      <div className="memory-node-top">
        <span className="node-symbol">
          <Icon
            name={
              m.predicate === "居住在"
                ? "pin"
                : m.kind === "preference"
                  ? "code"
                  : m.kind === "plan"
                    ? "flag"
                    : m.kind === "uncertain"
                      ? "question"
                      : "book"
            }
            size={16}
          />
        </span>
        <span>{m.serverKind || kindLabel[m.kind]}</span>
        <span className="node-menu">···</span>
      </div>
      <strong title={m.title}>{m.title}</strong>
      {m.serverEvidence && <p className="node-evidence" title={m.serverEvidence}>“{m.serverEvidence}”</p>}
      <div className="node-foot">
        <span className="node-state">
          <i />
          {status}
        </span>
        <time>{shortDate(m.recorded)}</time>
      </div>
    </div>
  );
}
function SoftEdge(props: EdgeProps) {
  const [path, x, y] = getBezierPath(props);
  return (
    <>
      <BaseEdge id={props.id} path={path} style={props.style} markerEnd={props.markerEnd} interactionWidth={20} />
      {props.animated && (
        <circle r="3" fill={props.style?.stroke || "#7D86F8"} className="flow-particle">
          <animateMotion dur="2.8s" repeatCount="indefinite" path={path} />
        </circle>
      )}
      {props.label && (
        <EdgeLabelRenderer>
          <button
            className={`relation-label nodrag nopan ${props.selected ? "selected" : ""}`}
            style={{ transform: `translate(-50%, -50%) translate(${x}px,${y}px)` }}
            onClick={() => (props.data?.inspect as (() => void) | undefined)?.()}
          >
            {props.label}
          </button>
        </EdgeLabelRenderer>
      )}
    </>
  );
}
const nodeTypes = { memory: MemoryNode };
const edgeTypes = { soft: SoftEdge };
const positions: Record<string, { x: number; y: number }> = {
  python: { x: 40, y: 20 },
  go: { x: 20, y: 215 },
  suzhou: { x: 65, y: 410 },
  project: { x: 380, y: -10 },
  hangzhou: { x: 390, y: 430 },
  graph: { x: 740, y: 20 },
  paper: { x: 775, y: 215 },
  conference: { x: 740, y: 410 },
  book: { x: 1090, y: 20 },
  rust: { x: 1090, y: 215 },
  shanghai: { x: 1090, y: 410 },
  chengdu: { x: 1400, y: 20 },
};
type Props = {
  memories: Memory[];
  relations: Relation[];
  mode: Mode;
  selected: string | null;
  onSelect: (id: string | null) => void;
  onRelation: (relation: Relation) => void;
  highlights: string[];
  strict: boolean;
  date: string;
  axis: "record" | "valid";
  draft: Scenario | null;
  stage: number;
  reduced: boolean;
  focusId: string | null;
  online?: boolean;
  serverGraph?: GraphView | null;
};
function CanvasInner(props: Props) {
  const { memories, mode, selected, onSelect, strict, date, axis } = props;
  const { fitView, zoomIn, zoomOut, setCenter, getNode } = useReactFlow();
  const [zoom, setZoom] = useState(1);
  const [nodes, setNodes] = useState<CanvasNode[]>([]);
  const flowRef = useRef<HTMLDivElement>(null);
  const baseNodes = useMemo<CanvasNode[]>(() => {
    if (props.online && mode === "graph") {
      const roles: Record<string, string> = {subject: "陈述主体", language: "编程语言", project: "项目", place: "地点", activity: "活动"};
      let claimRow = 0, subjectRow = 0, objectRow = 0;
      return (props.serverGraph?.nodes || []).map((node, i) => {
        const memory = node.kind === "memory" ? memories.find(m => m.id === node.memory_id) : undefined;
        return {
          id: node.id, type: "memory",
          position: node.kind === "memory" ? {x: 330, y: claimRow++ * 210} : node.kind === "entity"
            ? {x: node.role === "subject" ? 0 : 690, y: (node.role === "subject" ? subjectRow++ : objectRow++) * 210 + 40}
            : {x: (i % 3) * 330, y: Math.floor(i / 3) * 200},
          selected: node.id === selected,
          data: memory ? {memory, historical: memory.serverHistorical, highlighted: props.highlights.includes(memory.id), strict, date}
            : {entity: true, label: entityLabel(node.label), role: roles[node.role || ""]},
          ariaLabel: memory ? `${memory.title}，查看记忆与来源` : `${node.label}，图谱实体`,
        };
      });
    }
    const anchors = memories.map((m) => (axis === "record" ? m.recorded : m.valid?.[0] || m.observed));
    const origin = props.online ? Math.min(...anchors.filter(Boolean).map(a => Date.parse(a!))) : Date.parse("2026-09-01");
    const lanes: number[][] = [[], [], []];
    const rows: CanvasNode[] = memories.map((m, i) => {
      const anchor = anchors[i];
      const x = anchor ? ((Date.parse(anchor) - origin) / 86400000) * 35 : i * 275;
      let lane = 0;
      while ((props.online || lane < 2) && lanes[lane]?.some((previous) => Math.abs(previous - x) < 260)) lane++;
      lanes[lane] ??= [];
      lanes[lane].push(x);
      const customIndex = Number(m.id.match(/(\d+)$/)?.[1] || "0");
      const spatial = props.online ? {x: (i % 3) * 310, y: Math.floor(i / 3) * 190 + 20} : positions[m.id] || {
        x: 1400 + Math.floor(customIndex / 3) * 290,
        y: (customIndex % 3) * 200 + 20,
      };
      const pos =
        mode === "timeline"
          ? { x, y: !anchor ? 600 : lane * 180 + 50 }
          : mode === "graph" && spatial.x >= 1090
            ? { x: spatial.x + 280, y: spatial.y }
            : spatial;
      return {
        id: m.id,
        type: "memory",
        position: pos,
        selected: selected === m.id,
        data: {
          memory: m,
          historical: props.online ? m.serverHistorical : isHistorical(m, memories),
          highlighted: props.highlights.includes(m.id),
          faded: props.highlights.length > 0 && !props.highlights.includes(m.id),
          strict,
          date,
          compact: mode === "graph",
          timeLabel:
            mode === "timeline"
              ? axis === "record"
                ? m.recorded
                : m.valid
                  ? `${m.valid[0]} → ${m.valid[1]}`
                  : m.observed
                    ? `${m.observed} · 观察点`
                    : "有效边界未知 · 无时间坐标"
              : undefined,
        },
        ariaLabel: `${m.title}，${kindLabel[m.kind]}，查看证据`,
      };
    });
    if (!props.online && mode !== "timeline" && !props.draft)
      rows.push({
        id: "person",
        type: "memory",
        position: { x: 415, y: 230 },
        selected: selected === "person",
        data: { entity: true, label: "林舟" },
        ariaLabel: "林舟，查看关联记忆",
      } as CanvasNode);
    if (!props.online && mode === "graph") {
      if (memories.some((m) => m.subject === "TemporalMemory" || m.object === "TemporalMemory"))
        rows.push({
          id: "tm",
          type: "memory",
          position: { x: 740, y: -150 },
          selected: selected === "tm",
          data: { entity: true, label: "TemporalMemory" },
        } as CanvasNode);
      if (memories.some((m) => m.object === "时序知识图谱"))
        rows.push({
          id: "tkg",
          type: "memory",
          position: { x: 1070, y: 30 },
          selected: selected === "tkg",
          data: { entity: true, label: "时序知识图谱" },
        } as CanvasNode);
    }
    if (props.draft?.memory && mode !== "timeline")
      rows.push({
        id: "candidate",
        type: "memory",
        position: { x: 405, y: 220 },
        data: { memory: props.draft.memory, draft: true, highlighted: true },
      } as CanvasNode);
    return rows;
  }, [memories, mode, selected, strict, date, axis, props.highlights, props.draft, props.online, props.serverGraph]);
  // Keep dragged positions while updating data. A mode switch intentionally changes layout.
  const [layoutMode, setLayoutMode] = useState(`${mode}-${axis}`);
  useEffect(() => {
    const layout = `${mode}-${axis}`;
    setNodes((old) =>
      baseNodes.map((n) => ({
        ...n,
        position: layoutMode === layout ? old.find((p) => p.id === n.id)?.position || n.position : n.position,
      })),
    );
    setLayoutMode(layout);
  }, [baseNodes, mode, axis, layoutMode]);
  const ids = baseNodes.map((m) => m.id).join("|");
  useEffect(() => {
    if (!flowRef.current) return;
    let timer: ReturnType<typeof setTimeout>;
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(() => fitView({padding: 0.14, duration: props.reduced ? 0 : 200, maxZoom: 1.05}), 120);
    });
    observer.observe(flowRef.current);
    return () => {observer.disconnect(); clearTimeout(timer);};
  }, [fitView, props.reduced]);
  useEffect(() => {
    const timer = setTimeout(
      () =>
        fitView({
          padding: mode === "timeline" ? 0.14 : 0.12,
          duration: props.reduced ? 0 : 600,
          maxZoom: mode === "timeline" ? 0.85 : 1.05,
        }),
      90,
    );
    return () => clearTimeout(timer);
  }, [mode, axis, ids, fitView, props.reduced]);
  useEffect(() => {
    if (!props.focusId) return;
    const node = getNode(props.focusId);
    if (node)
      setCenter(node.position.x + (node.measured?.width || 230) / 2, node.position.y + 65, {
        zoom: 1.15,
        duration: props.reduced ? 0 : 500,
      });
  }, [props.focusId, getNode, setCenter, props.reduced]);
  const edges = useMemo<Edge[]>(() => {
    if (props.online) return mode !== "graph" ? [] : (props.serverGraph?.edges || []).map(e => ({
      id: e.id, source: e.source, target: e.target, type: "soft", label: e.display_label || predicateLabel(e.predicate),
      sourceHandle: (nodes.find(n => n.id === e.target)?.position.x || 0) >= (nodes.find(n => n.id === e.source)?.position.x || 0) ? "out-right" : "out-left",
      targetHandle: (nodes.find(n => n.id === e.target)?.position.x || 0) >= (nodes.find(n => n.id === e.source)?.position.x || 0) ? "in-left" : "in-right",
      markerEnd: {type: MarkerType.ArrowClosed, color: "#929af4"},
      animated: !props.reduced && (e.source === selected || e.target === selected),
      style: {stroke: "#929af4", strokeWidth: 1.5,
        strokeDasharray: (e.kind === "assertion_reference"
          ? ["needs_review", "pending", "conflicting", "correction_pending"].includes(e.memory_status || "") || (strict && e.temporal_status !== "supported")
          : e.temporal_status !== "supported" || e.condition_status !== "supported") ? "5 6" : undefined},
      data: {inspect: () => props.onRelation({id: e.id, source: e.source, target: e.target, label: e.predicate, evidence: e.assertion_ids})},
    }));
    if (mode === "timeline") return [];
    const result: Edge[] = [];
    const relation = (
      id: string,
      source: string,
      target: string,
      label: string,
      evidence: string[],
      temporary = false,
    ) => {
      const active =
        evidence.some((e) => props.highlights.includes(e)) || selected === source || selected === target;
      const uncertain = evidence.some((id) => {
        const m = memories.find((m) => m.id === id);
        return (
          m &&
          (m.kind === "plan" || m.kind === "uncertain" || (strict && dateSupport(m, date) !== "supported"))
        );
      });
      const toRight =
        (nodes.find((n) => n.id === target)?.position.x || 0) >=
        (nodes.find((n) => n.id === source)?.position.x || 0);
      result.push({
        id,
        source,
        target,
        sourceHandle: toRight ? "out-right" : "out-left",
        targetHandle: toRight ? "in-left" : "in-right",
        type: "soft",
        label: temporary ? "模拟分析" : mode === "graph" || active ? label : undefined,
        animated: !props.reduced && (active || temporary),
        selected: active,
        style: {
          stroke: temporary ? "#E8AD61" : active ? "#929af4" : "#ced6e6",
          strokeWidth: active ? 1.8 : 1.2,
          strokeDasharray: temporary || uncertain ? "5 6" : undefined,
          opacity: props.highlights.length && !active ? 0.35 : 1,
        },
        data: { inspect: () => props.onRelation({ id, source, target, label, evidence }) },
      });
    };
    if (!props.draft)
      for (const m of memories) {
        if (m.subject === "林舟") relation(`person-${m.id}`, "person", m.id, m.predicate, [m.id]);
      }
    for (const r of props.relations)
      if (memories.some((m) => m.id === r.source) && memories.some((m) => m.id === r.target))
        relation(r.id, r.source, r.target, r.label, r.evidence);
    if (mode === "graph") {
      if (memories.some((m) => m.id === "project"))
        relation("project-tm", "project", "tm", "研究对象", ["project"]);
      if (memories.some((m) => m.id === "graph")) {
        relation("tm-graph", "tm", "graph", "采用", ["graph"]);
        relation("graph-tkg", "graph", "tkg", "技术对象", ["graph"]);
      }
    }
    if (props.draft?.memory && props.stage >= 2)
      for (const target of props.draft.targets)
        if (memories.some((m) => m.id === target))
          relation(`draft-${target}`, "candidate", target, "分析候选", [target], true);
    return result;
  }, [
    mode,
    memories,
    nodes,
    props.relations,
    props.draft,
    props.stage,
    props.highlights,
    selected,
    strict,
    date,
    props.reduced,
    props.onRelation,
    props.online,
    props.serverGraph,
  ]);
  return (
    <>
      <ReactFlow
        ref={flowRef}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodesChange={(changes) => setNodes((n) => applyNodeChanges(changes, n))}
        onNodeClick={(_, n) => n.id !== "candidate" && onSelect(n.id)}
        onPaneClick={() => onSelect(null)}
        onEdgeClick={(_, edge) => (edge.data?.inspect as () => void)?.()}
        onMove={(_, v) => setZoom(v.zoom)}
        fitView
        fitViewOptions={{ padding: 0.12 }}
        minZoom={0.25}
        maxZoom={1.8}
        nodesConnectable={false}
        deleteKeyCode={null}
        colorMode="light"
        ariaLabelConfig={{
          "node.a11yDescription.default": "按 Enter 选择记忆，使用方向键移动节点。",
          "controls.zoomIn.ariaLabel": "放大",
        }}
      >
        <Background variant={BackgroundVariant.Dots} gap={24} size={1} color="#dce1f0" />
      </ReactFlow>
      {(props.online && mode === "graph" ? !props.serverGraph?.nodes.length : memories.length === 0) && (
        <div className="empty-canvas">
          <Icon name="time" size={30} />
          <h3>这个时间，还没有记忆</h3>
          <p>试着调整获知截止或筛选条件。</p>
        </div>
      )}
      <div className="canvas-tools glass">
        <button onClick={() => zoomOut({ duration: 200 })} aria-label="缩小">
          <Icon name="minus" />
        </button>
        <span>{Math.round(zoom * 100)}%</span>
        <button onClick={() => zoomIn({ duration: 200 })} aria-label="放大">
          <Icon name="plus" />
        </button>
        <i />
        <button
          onClick={() => fitView({ padding: 0.12, duration: props.reduced ? 0 : 400 })}
          aria-label="适应画布"
        >
          <Icon name="focus" />
        </button>
      </div>
    </>
  );
}
export function MemoryCanvas(props: Props) {
  return (
    <ReactFlowProvider>
      <CanvasInner {...props} />
    </ReactFlowProvider>
  );
}
