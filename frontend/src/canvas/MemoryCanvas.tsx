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
  graphRole?: string;
  historical?: boolean;
  highlighted?: boolean;
  faded?: boolean;
  strict?: boolean;
  date?: string;
  draft?: boolean;
  compact?: boolean;
  timeLabel?: string;
  center?: boolean;
  graphZone?: GraphZoneId;
  graphRing?: 1 | 2 | 3;
  graphZoneLabel?: string;
  graphZoneColor?: string;
  graphRingGuide?: number;
};
type CanvasNode = Node<CardData>;
type GraphZoneId = "profile" | "preference" | "skills" | "projects" | "events" | "plans" | "facts";
const graphZones: {id: GraphZoneId; label: string; color: string; angle: number}[] = [
  {id: "profile", label: "画像与身份", color: "#7d9bc7", angle: -Math.PI * 0.5},
  {id: "preference", label: "偏好与习惯", color: "#c18aaf", angle: -Math.PI * 0.1},
  {id: "skills", label: "技能与工具", color: "#6ba79d", angle: Math.PI * 0.25},
  {id: "projects", label: "项目与关联", color: "#d19d61", angle: Math.PI * 0.58},
  {id: "events", label: "事件与历史", color: "#8e91c8", angle: Math.PI * 0.9},
  {id: "plans", label: "计划与假设", color: "#c9a35f", angle: Math.PI * 1.28},
  {id: "facts", label: "事实与状态", color: "#7895b4", angle: Math.PI * 1.67},
];
const graphZoneFor = (memory?: Memory, edgePredicate = "", modality = "") : GraphZoneId => {
  const predicate = `${memory?.predicate || edgePredicate}`.toLowerCase();
  const kind = `${memory?.kind || ""} ${modality}`.toLowerCase();
  if (kind.includes("plan") || kind.includes("hypothesis") || predicate.includes("plan")) return "plans";
  if (/like|prefer|喜欢|偏好|兴趣|爱吃/.test(predicate) || memory?.kind === "preference") return "preference";
  if (/participat|project|task|member|项目|参与|负责/.test(predicate)) return "projects";
  if (/use|tool|skill|language|使用|工具|技能|语言/.test(predicate)) return "skills";
  if (/live|residen|office|workplace|identity|居住|办公|身份/.test(predicate)) return "profile";
  if (/event|change|move|attend|history|事件|搬|参加|历史/.test(predicate)) return "events";
  return "facts";
};
const graphRingFor = (memory?: Memory, temporalStatus = "", conditionStatus = "") : 1 | 2 | 3 => {
  const kind = `${memory?.kind || ""} ${memory?.serverKind || ""}`.toLowerCase();
  if (kind.includes("plan") || kind.includes("hypothesis") || kind.includes("uncertain")) return 3;
  if (memory?.serverHistorical || memory?.serverSupported === false || temporalStatus !== "supported" || conditionStatus !== "supported") return 2;
  return 1;
};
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
  if (data.graphRingGuide)
    return <div className="graph-ring-guide" style={{width: data.graphRingGuide * 2, height: data.graphRingGuide * 2}} />;
  if (data.graphZoneLabel)
    return (
      <div
        className="graph-zone-label"
        style={{borderColor: data.graphZoneColor, color: data.graphZoneColor}}
      >
        {data.graphZoneLabel}
      </div>
    );
  const m = data.memory;
  if (data.entity)
    return (
      <div className={`entity-node ${data.center ? "radial-center" : ""} ${selected ? "selected" : ""}`}>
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
      className={`memory-node ${tone} ${data.graphZone ? `graph-zone-${data.graphZone}` : ""} ${data.graphRing ? `graph-ring-${data.graphRing}` : ""} ${selected ? "selected" : ""} ${data.historical ? "historical" : ""} ${data.highlighted ? "highlighted" : ""} ${data.faded ? "faded" : ""} ${data.draft ? "draft-node" : ""} ${data.compact ? "compact-node" : ""}`}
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
type GraphLayoutEdge = {
  source: string;
  target: string;
  predicate?: string;
  temporal_status?: string;
  condition_status?: string;
};
function radialGraphNodes(nodes: CanvasNode[], edges: GraphLayoutEdge[]): CanvasNode[] {
  const center = nodes.find((node) => node.data.entity && (node.data.graphRole === "subject" || node.id === "person" || node.id === "user")) || nodes.find((node) => node.data.entity);
  if (!center) return nodes;
  const centerX = 560;
  const centerY = 370;
  const edgeFor = (id: string) => edges.find((edge) => edge.source === id || edge.target === id);
  const zoneForNode = (node: CanvasNode): GraphZoneId => {
    const edge = edgeFor(node.id);
    return graphZoneFor(node.data.memory, edge?.predicate, "");
  };
  const ringForNode = (node: CanvasNode): 1 | 2 | 3 => {
    const edge = edgeFor(node.id);
    return graphRingFor(node.data.memory, edge?.temporal_status, edge?.condition_status);
  };
  const candidates = nodes
    .filter((node) => node.id !== center.id && !node.data.graphZoneLabel)
    .map((node) => ({node, zone: graphZones.find((item) => item.id === zoneForNode(node)) || graphZones.at(-1)!, ring: node.data.entity ? 2 : ringForNode(node)}))
    .sort((a, b) => a.ring - b.ring || Number(a.node.data.entity) - Number(b.node.data.entity));
  const placed: {node: CanvasNode; x: number; y: number; zone: typeof graphZones[number]; ring: 1 | 2 | 3}[] = [];
  const cardWidth = 244;
  const cardHeight = 154;
  const radii: Record<1 | 2 | 3, number> = {1: 245, 2: 405, 3: 565};
  const angleOffsets = [0, -0.24, 0.24, -0.48, 0.48, -0.72, 0.72, -0.96, 0.96];
  const overlaps = (x: number, y: number) => placed.some((item) =>
    Math.abs((x + cardWidth / 2) - (item.x + cardWidth / 2)) < cardWidth + 22 &&
    Math.abs((y + cardHeight / 2) - (item.y + cardHeight / 2)) < cardHeight + 22,
  );
  for (const candidate of candidates) {
    let accepted = false;
    for (let lane = 0; lane < 7 && !accepted; lane += 1) {
      const radius = radii[candidate.ring] + lane * 155;
      for (const offset of angleOffsets) {
        const angle = candidate.zone.angle + offset;
        const x = centerX + Math.cos(angle) * radius - cardWidth / 2;
        const y = centerY + Math.sin(angle) * radius - cardHeight / 2;
        if (overlaps(x, y)) continue;
        placed.push({node: candidate.node, x, y, zone: candidate.zone, ring: candidate.ring});
        accepted = true;
        break;
      }
    }
    if (!accepted) {
      const radius = radii[candidate.ring] + placed.length * 30;
      placed.push({node: candidate.node, x: centerX + radius - cardWidth / 2, y: centerY - cardHeight / 2, zone: candidate.zone, ring: candidate.ring});
    }
  }
  const positionsById = new Map(placed.map((item) => [item.node.id, item]));
  const positioned: CanvasNode[] = nodes.map((node) => {
    if (node.id === center.id)
      return {...node, zIndex: 3, position: {x: centerX - 115, y: centerY - 70}, data: {...node.data, center: true}};
    if (node.data.graphZoneLabel) return node;
    const item = positionsById.get(node.id);
    if (!item) return node;
    return {...node, zIndex: 2, position: {x: item.x, y: item.y}, data: {...node.data, graphZone: item.zone.id, graphRing: item.ring}};
  });
  const activeZones = [...new Set(placed.map((item) => item.zone.id))];
  const labelRadius = Math.max(650, ...placed.map((item) => Math.hypot(item.x + cardWidth / 2 - centerX, item.y + cardHeight / 2 - centerY) + 90));
  const ringGuides: CanvasNode[] = ([245, 405, 565] as const).map((radius) => ({
    id: `graph-ring-${radius}`,
    type: "memory",
    position: {x: centerX - radius, y: centerY - radius},
    selectable: false,
    draggable: false,
    zIndex: 0,
    data: {graphRingGuide: radius},
  }));
  const zoneLabels: CanvasNode[] = graphZones.filter((zone) => activeZones.includes(zone.id)).map((zone) => ({
    id: `graph-zone-${zone.id}`,
    type: "memory",
    position: {x: centerX + Math.cos(zone.angle) * labelRadius - 58, y: centerY + Math.sin(zone.angle) * labelRadius - 16},
    selectable: false,
    draggable: false,
    data: {graphZoneLabel: zone.label, graphZoneColor: zone.color},
  }));
  return [...ringGuides, ...positioned, ...zoneLabels];
}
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
  const [graphLayout, setGraphLayout] = useState<"radial" | "linear">("radial");
  const flowRef = useRef<HTMLDivElement>(null);
  const baseNodes = useMemo<CanvasNode[]>(() => {
    if (props.online && mode === "graph") {
      const roles: Record<string, string> = {subject: "陈述主体", language: "编程语言", project: "项目", place: "地点", activity: "活动"};
      let claimRow = 0, subjectRow = 0, objectRow = 0;
      const graphNodes = (props.serverGraph?.nodes || []).map((node, i) => {
        const memory = node.kind === "memory" ? memories.find(m => m.id === node.memory_id) : undefined;
        return {
          id: node.id, type: "memory",
          position: node.kind === "memory" ? {x: 330, y: claimRow++ * 210} : node.kind === "entity"
            ? {x: node.role === "subject" ? 0 : 690, y: (node.role === "subject" ? subjectRow++ : objectRow++) * 210 + 40}
            : {x: (i % 3) * 330, y: Math.floor(i / 3) * 200},
          selected: node.id === selected,
          data: memory ? {memory, historical: memory.serverHistorical, highlighted: props.highlights.includes(memory.id), strict, date}
            : {entity: true, label: entityLabel(node.label), role: roles[node.role || ""], graphRole: node.role},
          ariaLabel: memory ? `${memory.title}，查看记忆与来源` : `${node.label}，图谱实体`,
        };
      });
      return graphLayout === "radial"
        ? radialGraphNodes(graphNodes, props.serverGraph?.edges || [])
        : graphNodes;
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
    return mode === "graph" && graphLayout === "radial"
      ? radialGraphNodes(rows, props.relations.map((relation) => ({source: relation.source, target: relation.target, predicate: relation.label})))
      : rows;
  }, [memories, mode, selected, strict, date, axis, props.highlights, props.draft, props.online, props.serverGraph, props.relations, graphLayout]);
  // Keep dragged positions while updating data. A mode switch intentionally changes layout.
  const [layoutMode, setLayoutMode] = useState(`${mode}-${axis}-${graphLayout}`);
  useEffect(() => {
    const layout = `${mode}-${axis}-${graphLayout}`;
    setNodes((old) =>
      baseNodes.map((n) => ({
        ...n,
        position: layoutMode === layout && !(mode === "graph" && graphLayout === "radial")
          ? old.find((p) => p.id === n.id)?.position || n.position
          : n.position,
      })),
    );
    setLayoutMode(layout);
  }, [baseNodes, mode, axis, graphLayout, layoutMode]);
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
        {mode === "graph" && (
          <button
            className="graph-layout-button"
            onClick={() => setGraphLayout((value) => value === "radial" ? "linear" : "radial")}
            aria-label={graphLayout === "radial" ? "切换为关系罗列布局" : "切换为语义环绕布局"}
            title={graphLayout === "radial" ? "切换为关系罗列布局" : "切换为语义环绕布局"}
          >
            {graphLayout === "radial" ? "环绕" : "罗列"}
          </button>
        )}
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
