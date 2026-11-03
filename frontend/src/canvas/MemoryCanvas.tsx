import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import { memoryClusters, clusterPositions, clusterHeight, CLUSTER_WIDTH, CLUSTER_PREVIEW } from "./clusters";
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
  cluster?: {title: string; caption: string; color: string; count: number; shown: number; height: number;
    expanded: boolean; automatic: boolean; toggle: () => void};
  memory?: Memory;
  label?: string;
  entityKey?: string;
  entity?: boolean;
  role?: string;
  graphRole?: string;
  graphLayer?: "center" | "fact" | "entity";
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
  if (data.cluster) {
    const c = data.cluster;
    return <section className={`memory-cluster ${data.faded ? "cluster-muted" : ""}`} style={{width: CLUSTER_WIDTH, height: c.height,
      "--cluster-color": c.color} as React.CSSProperties} aria-label={`${c.title}，${c.count} 条记忆`}>
      <header className="cluster-heading"><div><span className="cluster-kicker">MEMORY CLUSTER <i/> {c.count} 条</span>
        <h3>{c.title}</h3><p>{c.caption}</p></div>
        {c.count > CLUSTER_PREVIEW && <button className="cluster-toggle nodrag nopan" onClick={c.toggle}
          disabled={c.automatic} aria-expanded={c.expanded} aria-label={`${c.expanded ? "收起" : "展开"}${c.title}`}>
          {c.automatic ? "已定位相关记忆" : c.expanded ? "收起" : `展开全部 ${c.count}`}<span aria-hidden="true">{c.expanded ? "−" : "+"}</span>
        </button>}</header>
      <div className="cluster-footer">{c.shown < c.count ? `另有 ${c.count - c.shown} 条 · 展开查看历史与更多内容` : "话题相关，不代表同时成立"}</div>
    </section>;
  }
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
      <div className={`entity-node ${data.center ? "radial-center" : ""} ${data.graphLayer ? `graph-layer-${data.graphLayer}` : ""} ${selected ? "selected" : ""} ${data.highlighted ? "highlighted" : ""} ${data.faded ? "faded" : ""}`}>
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
  const status = m.correctionPending ? "更正涉及的旧值 · 待处理" : m.serverStatus ?? (data.draft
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
      className={`memory-node ${tone} ${data.graphZone ? `graph-zone-${data.graphZone}` : ""} ${data.graphRing ? `graph-ring-${data.graphRing}` : ""} ${data.graphLayer ? `graph-layer-${data.graphLayer}` : ""} ${selected ? "selected" : ""} ${data.historical ? "historical" : ""} ${m.correctionPending ? "correction-pending" : ""} ${data.highlighted ? "highlighted" : ""} ${data.faded ? "faded" : ""} ${data.draft ? "draft-node" : ""} ${data.compact ? "compact-node" : ""}`}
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
            style={{ transform: `translate(-50%, -50%) translate(${x}px,${y}px)`, opacity: props.style?.opacity }}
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
  kind?: string;
  assertion_ids?: string[];
  memory_status?: string;
};

type LayoutItem = {
  node: CanvasNode;
  zone: (typeof graphZones)[number];
  x: number;
  y: number;
  targetX: number;
  targetY: number;
  layer: "fact" | "entity";
};

function stableJitter(value: string) {
  let hash = 0;
  for (let i = 0; i < value.length; i += 1) hash = (hash * 31 + value.charCodeAt(i)) | 0;
  return ((Math.abs(hash) % 1000) / 1000 - 0.5);
}

function relaxLayer(items: LayoutItem[], width: number, height: number, minRadius: number) {
  // This is deliberately constrained: attraction keeps a node in its semantic
  // sector; the final passes only separate cards, without pulling them back together.
  for (let iteration = 0; iteration < 36; iteration += 1) {
    for (const item of items) {
      const attraction = iteration < 24 ? 0.035 : 0;
      item.x += (item.targetX - item.x) * attraction;
      item.y += (item.targetY - item.y) * attraction;
    }
    for (let i = 0; i < items.length; i += 1) {
      for (let j = i + 1; j < items.length; j += 1) {
        const left = items[i];
        const right = items[j];
        const dx = (right.x + width / 2) - (left.x + width / 2);
        const dy = (right.y + height / 2) - (left.y + height / 2);
        const overlapX = width + 48 - Math.abs(dx);
        const overlapY = height + 36 - Math.abs(dy);
        if (overlapX <= 0 || overlapY <= 0) continue;
        const px = overlapX < overlapY ? (Math.sign(dx) || 1) * (overlapX / 2 + 1) : 0;
        const py = overlapX >= overlapY ? (Math.sign(dy) || 1) * (overlapY / 2 + 1) : 0;
        left.x -= px;
        left.y -= py;
        right.x += px;
        right.y += py;
      }
    }
    for (const item of items) {
      const cx = item.x + width / 2 - 600;
      const cy = item.y + height / 2 - 410;
      const radius = Math.max(1, Math.hypot(cx, cy));
      if (radius >= minRadius) continue;
      const scale = minRadius / radius;
      if (scale > 1) {
        item.x = 600 + cx * scale - width / 2;
        item.y = 410 + cy * scale - height / 2;
      }
    }
  }
}

function radialGraphNodes(nodes: CanvasNode[], edges: GraphLayoutEdge[]): CanvasNode[] {
  const center = nodes.find((node) => node.data.entity && (node.data.entityKey === "user" || node.id === "person" || node.id === "user"))
    || nodes.find((node) => node.data.entity && node.data.graphRole === "subject")
    || nodes.find((node) => node.data.entity);
  if (!center) return nodes;
  const centerX = 600;
  const centerY = 410;
  const facts = nodes.filter((node) => node.data.memory && !node.data.graphZoneLabel);
  const entities = nodes.filter((node) => node.data.entity && node.id !== center.id && !node.data.graphZoneLabel);
  const factById = new Map(facts.map((node) => [node.id, node]));
  const edgeFor = (id: string) => edges.filter((edge) => edge.source === id || edge.target === id);
  const zoneForFact = (node: CanvasNode): (typeof graphZones)[number] => {
    const edge = edgeFor(node.id)[0];
    return graphZones.find((item) => item.id === graphZoneFor(node.data.memory, edge?.predicate, "")) || graphZones.at(-1)!;
  };
  const zoneForEntity = (node: CanvasNode): (typeof graphZones)[number] => {
    const connected = edgeFor(node.id)
      .map((edge) => factById.get(edge.source) || factById.get(edge.target))
      .filter(Boolean) as CanvasNode[];
    if (!connected.length) return graphZones[Math.abs(Math.floor(stableJitter(node.id) * 100)) % graphZones.length];
    const vectors = connected.map((fact) => {
      const zone = zoneForFact(fact);
      return {x: Math.cos(zone.angle), y: Math.sin(zone.angle)};
    });
    const x = vectors.reduce((sum, value) => sum + value.x, 0);
    const y = vectors.reduce((sum, value) => sum + value.y, 0);
    const angle = Math.atan2(y, x);
    return graphZones.reduce((best, zone) => {
      const distance = Math.abs(Math.atan2(Math.sin(angle - zone.angle), Math.cos(angle - zone.angle)));
      const bestDistance = Math.abs(Math.atan2(Math.sin(angle - best.angle), Math.cos(angle - best.angle)));
      return distance < bestDistance ? zone : best;
    }, graphZones[0]);
  };
  const groupByZone = <T extends {zone: (typeof graphZones)[number]}>(items: T[]) => {
    const grouped = new Map<string, T[]>();
    for (const item of items) grouped.set(item.zone.id, [...(grouped.get(item.zone.id) || []), item]);
    return grouped;
  };
  const factCandidates = facts.map((node) => ({node, zone: zoneForFact(node)}));
  const entityCandidates = entities.map((node) => ({node, zone: zoneForEntity(node)}));
  const placed: LayoutItem[] = [];
  let entityRadius = 780;
  const place = (candidates: {node: CanvasNode; zone: (typeof graphZones)[number]}[], layer: "fact" | "entity") => {
    const groups = groupByZone(candidates);
    for (const zone of graphZones) {
      const group = groups.get(zone.id) || [];
      if (!group.length) continue;
      const perLane = layer === "fact" ? 3 : 4;
      const laneCount = Math.ceil(group.length / perLane);
      const actualPerLane = Math.ceil(group.length / laneCount);
      group.forEach((candidate, index) => {
        const lane = Math.floor(index / actualPerLane);
        const laneIndex = index % actualPerLane;
        const width = layer === "fact" ? 236 : 190;
        const height = layer === "fact" ? 174 : 90;
        const spacing = layer === "fact" ? 0.43 : 0.34;
        const angle = zone.angle + (laneIndex - (actualPerLane - 1) / 2) * spacing + stableJitter(candidate.node.id) * 0.06;
        const radius = (layer === "fact" ? 440 : entityRadius) + lane * (layer === "fact" ? 230 : 190);
        const targetX = centerX + Math.cos(angle) * radius - width / 2;
        const targetY = centerY + Math.sin(angle) * radius - height / 2;
        placed.push({node: candidate.node, zone, x: targetX, y: targetY, targetX, targetY, layer});
      });
    }
  };
  place(factCandidates, "fact");
  relaxLayer(placed, 236, 174, 400);
  entityRadius = Math.max(entityRadius, ...placed.map(item => Math.hypot(item.x + 118 - centerX, item.y + 87 - centerY) + 310));
  place(entityCandidates, "entity");
  relaxLayer(placed.filter((item) => item.layer === "entity"), 190, 90, entityRadius);
  const positionsById = new Map(placed.map((item) => [item.node.id, item]));
  const positioned: CanvasNode[] = nodes.map((node) => {
    if (node.id === center.id)
      return {...node, zIndex: 5, position: {x: centerX - 115, y: centerY - 70}, data: {...node.data, center: true, graphLayer: "center"}};
    if (node.data.graphZoneLabel) return node;
    const item = positionsById.get(node.id);
    if (!item) return node;
    return {...node, zIndex: item.layer === "fact" ? 3 : 2, position: {x: item.x, y: item.y}, data: {...node.data,
      graphZone: item.zone.id, graphRing: item.layer === "fact" ? 2 : 3, graphLayer: item.layer}};
  });
  const activeZones = [...new Set(placed.map((item) => item.zone.id))];
  const labelRadius = Math.max(980, ...placed.map((item) => Math.hypot(item.x + 118 - centerX, item.y + 87 - centerY) + 160));
  const ringGuides: CanvasNode[] = [440, entityRadius].map((radius) => ({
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
  clusterContext?: Memory[];
  expandMatches?: boolean;
  memories: Memory[];
  relations: Relation[];
  mode: Mode;
  selected: string | null;
  onSelect: (id: string | null) => void;
  onRelation: (relation: Relation) => void;
  highlights: string[];
  highlightedAssertions?: string[];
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
  const { fitView: fitAll, zoomIn, zoomOut, setCenter, getNode, getNodes } = useReactFlow();
  // Decorative rings and sector labels must not shrink the readable card viewport.
  const fitView = useCallback((options: Parameters<typeof fitAll>[0]) => fitAll({...options,
    nodes: getNodes().filter(n => n.data.memory || n.data.entity || n.data.cluster),
  }), [fitAll, getNodes]);
  const [zoom, setZoom] = useState(1);
  const [nodes, setNodes] = useState<CanvasNode[]>([]);
  const [graphLayout, setGraphLayout] = useState<"radial" | "linear">("radial");
  const [expandedClusters, setExpandedClusters] = useState<Set<string>>(() => new Set());
  const [allMemories, setAllMemories] = useState(false);
  const flowRef = useRef<HTMLDivElement>(null);
  const baseNodes = useMemo<CanvasNode[]>(() => {
    if (mode === "space") {
      const focusedMemory = memories.find(m => m.id === selected);
      const focusHighlights = props.highlights.length ? props.highlights : focusedMemory
        ? memories.filter(m => m.id === selected || m.object === focusedMemory.object || m.subject === focusedMemory.object
          || m.condition === focusedMemory.object).map(m => m.id) : [];
      const groups = memoryClusters(memories, props.clusterContext || memories);
      const layouts = groups.map(group => {
        const automatic = !!props.expandMatches || group.memories.some(m => focusHighlights.includes(m.id) || m.id === selected);
        const expanded = allMemories || automatic || expandedClusters.has(group.id);
        const shown = expanded ? group.memories : group.memories.slice(0, CLUSTER_PREVIEW);
        return {...group, automatic, expanded, shown, height: clusterHeight(shown.length)};
      });
      const positions = clusterPositions(layouts);
      const result: CanvasNode[] = [];
      for (const group of layouts) {
        result.push({id: group.id, type: "memory", position: positions.get(group.id)!,
          draggable: false, selectable: false, focusable: false, zIndex: -1,
          style: {width: CLUSTER_WIDTH, height: group.height}, data: {
            faded: focusHighlights.length > 0 && !group.memories.some(m => focusHighlights.includes(m.id)),
            cluster: {title: group.title, caption: group.caption, color: group.color, count: group.memories.length,
              shown: group.shown.length, height: group.height, expanded: group.expanded,
              automatic: group.automatic || allMemories, toggle: () => setExpandedClusters(old => {
                const next = new Set(old); if (next.has(group.id)) next.delete(group.id); else next.add(group.id); return next;
              })},
          }});
        group.shown.forEach((memory, i) => result.push({id: memory.id, type: "memory", parentId: group.id, extent: "parent",
          position: {x: 28 + (i % 2) * 264, y: 94 + Math.floor(i / 2) * 184}, selected: selected === memory.id,
          ariaLabel: `${memory.title}，查看记忆与来源`, data: {memory,
            historical: props.online ? memory.serverHistorical : isHistorical(memory, memories),
            highlighted: focusHighlights.includes(memory.id), faded: focusHighlights.length > 0 && !focusHighlights.includes(memory.id), strict, date}}));
      }
      if (props.draft?.memory) result.push({id: "candidate", type: "memory", position: {x: 0, y: -210},
        data: {memory: props.draft.memory, draft: true, highlighted: true}});
      return result;
    }
    const focusNodes = (rows: CanvasNode[], links: GraphLayoutEdge[]) => {
      const cited = new Set(rows.filter(n => n.data.memory && props.highlights.includes(n.data.memory.id)).map(n => n.id));
      const related = new Set(cited);
      for (const edge of links) {
        if (cited.has(edge.source) || cited.has(edge.target) || edge.assertion_ids?.some(id => props.highlights.includes(id) || props.highlightedAssertions?.includes(id))) {
          related.add(edge.source);
          related.add(edge.target);
        }
      }
      const focused = props.highlights.length > 0;
      return rows.map(n => ({...n, data: {...n.data,
        highlighted: related.has(n.id) || n.data.draft,
        faded: focused && !related.has(n.id) && !n.data.draft,
      }}));
    };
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
            : {entity: true, entityKey: node.label, label: entityLabel(node.label), role: roles[node.role || ""], graphRole: node.role},
          ariaLabel: memory ? `${memory.title}，查看记忆与来源` : `${node.label}，图谱实体`,
        };
      });
      const focusedNodes = focusNodes(graphNodes, props.serverGraph?.edges || []);
      return graphLayout === "radial"
        ? radialGraphNodes(focusedNodes, props.serverGraph?.edges || [])
        : focusedNodes;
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
    const links = props.relations.map(r => ({source: r.source, target: r.target, predicate: r.label, assertion_ids: r.evidence}));
    if (!props.online) {
      for (const m of memories) if (m.subject === "林舟") links.push({source: "person", target: m.id, predicate: m.predicate, assertion_ids: [m.id]});
      links.push({source: "project", target: "tm", predicate: "研究对象", assertion_ids: ["project"]},
        {source: "tm", target: "graph", predicate: "采用", assertion_ids: ["graph"]},
        {source: "graph", target: "tkg", predicate: "技术对象", assertion_ids: ["graph"]});
    }
    const focusedNodes = focusNodes(rows, links);
    return mode === "graph" && graphLayout === "radial"
      ? radialGraphNodes(focusedNodes, links)
      : focusedNodes;
  }, [memories, mode, selected, strict, date, axis, props.highlights, props.highlightedAssertions, props.draft, props.online, props.serverGraph, props.relations, graphLayout,
    props.clusterContext, props.expandMatches, props.focusId, allMemories, expandedClusters]);
  // Keep dragged positions while updating data. A mode switch intentionally changes layout.
  const [layoutMode, setLayoutMode] = useState(`${mode}-${axis}-${graphLayout}`);
  const spaceShape = mode === "space" ? baseNodes.map(n => n.id + (n.data.cluster?.height || "")).join("|") : "";
  useEffect(() => {
    const layout = `${mode}-${axis}-${graphLayout}-${spaceShape}`;
    setNodes((old) =>
      baseNodes.map((n) => ({
        ...n,
        position: layoutMode === layout && !(mode === "graph" && graphLayout === "radial")
          ? old.find((p) => p.id === n.id)?.position || n.position
          : n.position,
      })),
    );
    setLayoutMode(layout);
  }, [baseNodes, mode, axis, graphLayout, layoutMode, spaceShape]);
  // Expansion should not zoom the user out or move the viewport away from the answer.
  const ids = baseNodes.filter(n => mode !== "space" || n.data.cluster).map((m) => m.id).join("|");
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
          ...(mode === "space" ? {maxZoom: 0.8} : {}),
        }),
      90,
    );
    return () => clearTimeout(timer);
  }, [mode, axis, ids, fitView, props.reduced]);
  useEffect(() => {
    if (!props.focusId) return;
    const node = getNode(props.focusId);
    const parent = node?.parentId ? getNode(node.parentId) : undefined;
    if (node)
      setCenter(node.position.x + (parent?.position.x || 0) + (node.measured?.width || 230) / 2, node.position.y + (parent?.position.y || 0) + 65, {
        zoom: 1.15,
        duration: props.reduced ? 0 : 500,
      });
  }, [props.focusId, getNode, setCenter, props.reduced, spaceShape]);
  const edges = useMemo<Edge[]>(() => {
    if (mode === "space") return [];
    if (props.online) {
      if (mode !== "graph") return [];
      const byId = new Map(nodes.map((node) => [node.id, node]));
      const centerId = nodes.find((node) => node.data.graphLayer === "center")?.id;
      return (props.serverGraph?.edges || []).map(e => {
        const source = byId.get(e.source);
        const target = byId.get(e.target);
        const memoryNode = source?.data.memory ? source : target?.data.memory ? target : undefined;
        const isCenterEdge = e.source === centerId || e.target === centerId;
        const isObjectEdge = !!memoryNode && (source?.data.memory ? target?.data.entity : source?.data.entity);
        const highlighted = !!memoryNode?.data.highlighted || (e.assertion_ids || []).some(id => props.highlightedAssertions?.includes(id));
        const active = props.highlights.length > 0 ? highlighted : e.source === selected || e.target === selected;
        const muted = !active && !isCenterEdge;
        const toRight = (target?.position.x || 0) >= (source?.position.x || 0);
        const uncertain = e.kind === "assertion_reference"
          ? ["needs_review", "pending", "conflicting", "correction_pending"].includes(e.memory_status || "") || (strict && e.temporal_status !== "supported")
          : e.temporal_status !== "supported" || e.condition_status !== "supported";
        return {
          id: e.id, source: e.source, target: e.target, type: "soft",
          label: active ? (e.display_label || predicateLabel(e.predicate)) : undefined,
          sourceHandle: toRight ? "out-right" : "out-left",
          targetHandle: toRight ? "in-left" : "in-right",
          markerEnd: {type: MarkerType.ArrowClosed, color: active ? "#7883ed" : "#c8d0dc"},
          animated: !props.reduced && active,
          style: {
            stroke: active ? "#7883ed" : isCenterEdge ? "#aab5d2" : "#cbd3df",
            strokeWidth: active ? 1.9 : isCenterEdge ? 1.35 : 1,
            strokeDasharray: uncertain ? "5 6" : undefined,
            opacity: props.highlights.length && !active ? 0.12 : muted ? (isObjectEdge ? 0.22 : 0.32) : 0.94,
          },
          data: {inspect: () => props.onRelation({id: e.id, source: e.source, target: e.target, label: e.predicate, evidence: e.assertion_ids})},
        };
      });
    }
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
      const active = props.highlights.length > 0
        ? evidence.some((e) => props.highlights.includes(e))
        : selected === source || selected === target;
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
          opacity: props.highlights.length && !active ? 0.12 : 1,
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
    props.highlightedAssertions,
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
        onNodeClick={(_, n) => n.id !== "candidate" && !n.data.cluster && onSelect(n.id)}
        onPaneClick={() => onSelect(null)}
        onEdgeClick={(_, edge) => (edge.data?.inspect as () => void)?.()}
        onMove={(_, v) => setZoom(v.zoom)}
        fitView
        fitViewOptions={{ padding: 0.12, nodes: baseNodes.filter(n => n.data.memory || n.data.entity || n.data.cluster) }}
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
        {mode === "space" && <button className="graph-layout-button" onClick={() => setAllMemories(value => !value)}
          aria-label={allMemories ? "恢复记忆簇概览" : "展开所有记忆簇"} aria-pressed={allMemories}>
          {allMemories ? "全部记忆" : "记忆簇"}
        </button>}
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
