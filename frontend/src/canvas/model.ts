// Isolated, browser-only fixtures. These are not experiment data or production policies.
export type Mode = "space" | "timeline" | "graph";
export type Action = "ADD" | "MERGE" | "SUPERSEDE" | "COEXIST" | "CONFIRM" | "IGNORE";
export type Memory = {
  id: string;
  subject: string;
  predicate: string;
  object: string;
  title: string;
  kind: "fact" | "preference" | "plan" | "uncertain";
  recorded: string;
  observed?: string;
  valid?: [string, string];
  target?: string;
  condition?: string;
  sources: { id: string; text: string; recorded: string }[];
  action: Action | "未记录";
  serverStatus?: string;
  serverHistorical?: boolean;
  correctionPending?: boolean;
  serverSupported?: boolean;
  serverKind?: string;
  objectType?: string;
  serverEvidence?: string;
  reason: string;
  supersededBy?: string;
};
export type Relation = { id: string; source: string; target: string; label: string; evidence: string[] };
export type Snapshot = { memories: Memory[]; relations: Relation[] };
export type Scenario = {
  id: string;
  label: string;
  text: string;
  action: Action;
  targets: string[];
  memory?: Memory;
  reason: string;
};
export const DEMO_DATE = "2026-10-23";
export const shortDate = (date: string) => date.slice(5, 10).replace("-", ".");
const source = (id: string, text: string, recorded: string) => [{ id, text, recorded }];
export const initial: Snapshot = {
  memories: [
    {
      id: "python",
      subject: "林舟",
      predicate: "喜欢",
      object: "Python",
      objectType: "programming_language",
      title: "喜欢用 Python 写代码",
      kind: "preference",
      recorded: "2026-10-01",
      observed: "2026-10-01",
      sources: source("E01", "我喜欢用 Python 写代码。", "2026-10-01"),
      action: "ADD",
      reason: "独立的偏好陈述；没有推断偏好何时开始或结束。",
    },
    {
      id: "go",
      subject: "林舟",
      predicate: "喜欢",
      object: "Go",
      objectType: "programming_language",
      title: "也喜欢 Go 的简洁",
      kind: "preference",
      recorded: "2026-10-08",
      observed: "2026-10-08",
      sources: source("E02", "我也喜欢 Go，尤其是它的简洁。", "2026-10-08"),
      action: "COEXIST",
      reason: "预置多值偏好场景：喜欢 Go 与喜欢 Python 可以共存。",
    },
    {
      id: "suzhou",
      subject: "林舟",
      predicate: "居住在",
      object: "苏州",
      title: "曾观察到：住在苏州",
      kind: "fact",
      recorded: "2026-09-12",
      observed: "2026-09-12",
      sources: source("E03", "我现在住在苏州。", "2026-09-12"),
      action: "ADD",
      reason: "仅在 9 月 12 日观察到该状态；新观察让它退出最新视图，真实结束时间仍未知。",
      supersededBy: "hangzhou",
    },
    {
      id: "hangzhou",
      subject: "林舟",
      predicate: "居住在",
      object: "杭州",
      title: "现在，生活在杭州",
      kind: "fact",
      recorded: "2026-10-20",
      observed: "2026-10-20",
      sources: source("E04", "我现在已经搬到杭州了，但记不清搬家的具体日期。", "2026-10-20"),
      action: "CONFIRM",
      reason: "兼容存储动作仍是 CONFIRM；独立预置状态裁定选择新的可靠观察。未补写苏州的真实结束日。",
    },
    {
      id: "project",
      subject: "林舟",
      predicate: "研究",
      object: "TemporalMemory",
      title: "让 Agent 的记忆持续演化",
      kind: "fact",
      recorded: "2026-10-12",
      valid: ["2026-10-01", "2026-10-31"],
      sources: source("E05", "补充一下：10 月 1 日到 31 日，我都在研究 TemporalMemory。", "2026-10-12"),
      action: "ADD",
      reason: "迟到的直接证据：10 月 12 日才获知整个 10 月的研究安排；此前查询不可引用。",
    },
    {
      id: "graph",
      subject: "TemporalMemory",
      predicate: "采用",
      object: "时序知识图谱",
      title: "以时序知识图谱组织记忆",
      kind: "fact",
      recorded: "2026-10-14",
      valid: ["2026-10-01", "2026-10-31"],
      sources: source("E06", "10 月 1 日到 31 日，TemporalMemory 采用时序知识图谱组织记忆。", "2026-10-14"),
      action: "ADD",
      reason: "预置直接事实，与研究关系组成两跳路径；路径本身不证明因果。",
    },
    {
      id: "paper",
      subject: "林舟",
      predicate: "计划提交",
      object: "研究论文",
      title: "计划在 11 月提交论文",
      kind: "plan",
      recorded: "2026-10-18",
      target: "2026 年 11 月",
      condition: "实验完成后",
      sources: source("E07", "如果实验完成，我计划在 11 月提交研究论文。", "2026-10-18"),
      action: "ADD",
      reason: "目标时间与事实有效时间分开。条件尚未满足，不能说论文已经提交。",
    },
    {
      id: "conference",
      subject: "林舟",
      predicate: "可能参加",
      object: "学术会议",
      title: "也许会参加年底的会议",
      kind: "uncertain",
      recorded: "2026-10-21",
      target: "2026 年年底（模糊）",
      sources: source("E08", "也许年底会参加一次学术会议，还没确定。", "2026-10-21"),
      action: "CONFIRM",
      reason: "保留原始模糊断言；没有确定日期，也没有正式参会事实。",
    },
  ],
  relations: [
    {
      id: "research-path",
      source: "project",
      target: "graph",
      label: "经由 TemporalMemory",
      evidence: ["project", "graph"],
    },
  ],
};
const newMemory = (
  id: string,
  object: string,
  title: string,
  text: string,
  kind: Memory["kind"] = "fact",
): Memory => ({
  id,
  subject: "林舟",
  predicate: kind === "preference" ? "喜欢" : "阅读",
  object,
  title,
  kind,
  recorded: DEMO_DATE,
  observed: DEMO_DATE,
  sources: source(`DEMO-${id}`, text, DEMO_DATE),
  action: "ADD",
  reason: "模拟场景中的显式陈述。仅保存在当前页面会话。",
});
export const scenarios: Scenario[] = [
  {
    id: "add",
    label: "新增一条事实",
    text: "今天开始阅读《时间的秩序》。",
    action: "ADD",
    targets: [],
    memory: newMemory("book", "《时间的秩序》", "开始阅读《时间的秩序》", "今天开始阅读《时间的秩序》。"),
    reason: "预置抽取：这是新的阅读事实，没有对应旧记忆。",
  },
  {
    id: "merge",
    label: "补充相同证据",
    text: "再确认一下，我喜欢用 Python 写代码。",
    action: "MERGE",
    targets: ["python"],
    reason: "预置重复事实：保留原节点，追加一条来源；不合并不同含义的内容。",
  },
  {
    id: "coexist",
    label: "加入共存偏好",
    text: "除了 Python 和 Go，我也喜欢 Rust。",
    action: "COEXIST",
    targets: ["python", "go"],
    memory: newMemory(
      "rust",
      "Rust",
      "也喜欢 Rust 的严谨",
      "除了 Python 和 Go，我也喜欢 Rust。",
      "preference",
    ),
    reason: "明确的非互斥偏好；三种语言可同时保留。",
  },
  {
    id: "supersede",
    label: "观察状态变化",
    text: "我现在住在上海，之前住在杭州，具体搬家日不记得了。",
    action: "SUPERSEDE",
    targets: ["hangzhou"],
    memory: {
      ...newMemory(
        "shanghai",
        "上海",
        "新的观察：住在上海",
        "我现在住在上海，之前住在杭州，具体搬家日不记得了。",
      ),
      predicate: "居住在",
      action: "SUPERSEDE",
    },
    reason: "界面状态替代演示：杭州退出最新状态，真实结束日仍未知。这不是后端六类动作的执行结果。",
  },
  {
    id: "confirm",
    label: "保留不确定信息",
    text: "我可能会在年底搬到成都，还没决定。",
    action: "CONFIRM",
    targets: ["hangzhou"],
    memory: {
      ...newMemory("chengdu", "成都", "可能年底搬到成都", "我可能会在年底搬到成都，还没决定。", "uncertain"),
      predicate: "可能迁居",
      observed: undefined,
      target: "年底（模糊）",
    },
    reason: "可能性陈述只进入待确认层，不改变当前居住状态。",
  },
  {
    id: "ignore",
    label: "过滤非事实输入",
    text: "好的，谢谢！",
    action: "IGNORE",
    targets: [],
    reason: "预置闲聊样例，没有新事实。仅展示处理记录，不新增记忆。",
  },
];
export const writeStages = [
  "接收原文",
  "抽取与时间",
  "检索候选",
  "分析关系",
  "更新决策",
  "会话内提交",
  "刷新图视图",
];
export const queryStages = ["识别问题", "检索记忆", "校验时间", "组织证据"];
export const queryPresets = [
  "我喜欢哪些编程语言？",
  "我现在住在哪里？",
  "我的研究与什么技术有关？",
  "我已经提交论文了吗？",
];
export const kindLabel = { fact: "事实", preference: "偏好", plan: "计划", uncertain: "待确认" };
export const entityNames: Record<string, string> = {
  person: "林舟",
  tm: "TemporalMemory",
  tkg: "时序知识图谱",
};
export function isHistorical(memory: Memory, all: Memory[]) {
  return !!memory.supersededBy && all.some((m) => m.id === memory.supersededBy);
}
export function dateSupport(m: Memory, date: string): "supported" | "unknown" | "outside" {
  if (m.kind === "plan" || m.kind === "uncertain" || m.condition) return "unknown";
  if (m.valid) return date >= m.valid[0] && date <= m.valid[1] ? "supported" : "outside";
  return m.observed === date ? "supported" : "unknown";
}
export function visibleMemories(snapshot: Snapshot, cutoff: string) {
  return snapshot.memories
    .filter((m) => m.recorded <= cutoff)
    .map((m) => ({ ...m, sources: m.sources.filter((s) => s.recorded <= cutoff) }));
}
export function applyScenario(snapshot: Snapshot, scenario: Scenario): Snapshot {
  let memories = snapshot.memories.map((m) => ({ ...m, sources: [...m.sources] }));
  if (scenario.action === "MERGE") {
    memories = memories.map((m) =>
      m.id === "python"
        ? { ...m, sources: [...m.sources, ...source("DEMO-merge", scenario.text, DEMO_DATE)] }
        : m,
    );
  } else if (scenario.memory) {
    const memory = { ...scenario.memory, action: scenario.action, reason: scenario.reason };
    if (scenario.action === "SUPERSEDE")
      memories = memories.map((m) =>
        scenario.targets.includes(m.id) ? { ...m, supersededBy: memory.id } : m,
      );
    memories.push(memory);
  }
  return { memories, relations: [...snapshot.relations] };
}
export type Answer = { status: "supported" | "unknown"; text: string; gap: string; evidence: string[] };
export function answerQuery(question: string, memories: Memory[], strict: boolean, date: string): Answer {
  const current = memories.filter((m) => !isHistorical(m, memories));
  const valid = (items: Memory[]) =>
    strict ? items.filter((m) => dateSupport(m, date) === "supported") : items;
  if (question === queryPresets[0]) {
    const facts = valid(current.filter((m) => m.predicate === "喜欢"));
    return facts.length
      ? {
          status: "supported",
          text: `已知偏好：${facts.map((m) => m.object).join("、")}。`,
          gap: strict
            ? "仅列出该日有直接证据的偏好。"
            : "多值偏好可以共存；这些观察不证明任意历史日期都成立。",
          evidence: facts.map((m) => m.id),
        }
      : {
          status: "unknown",
          text: "该日期的偏好证据不足。",
          gap: "观察时间不自动扩展成持续有效区间。",
          evidence: memories.filter((m) => m.predicate === "喜欢").map((m) => m.id),
        };
  }
  if (question === queryPresets[1]) {
    const contexts = memories.filter((m) => m.predicate === "居住在");
    const facts = valid(strict ? contexts : current.filter((m) => m.predicate === "居住在"));
    return facts.length === 1
      ? {
          status: "supported",
          text: `${strict ? "该日的直接观察" : "最新已知的居住状态"}：${facts[0].object}。`,
          gap: "观察支持该状态，但不能确定搬家日期或连续有效区间。",
          evidence: [facts[0].id],
        }
      : {
          status: "unknown",
          text: "无法确定该日的居住状态。",
          gap: "当前可见的观察没有覆盖所选事实日期。",
          evidence: contexts.map((m) => m.id),
        };
  }
  if (question === queryPresets[2]) {
    const facts = valid(memories.filter((m) => m.id === "project" || m.id === "graph"));
    return facts.length === 2
      ? {
          status: "supported",
          text: "林舟 → 研究 TemporalMemory → 采用时序知识图谱。",
          gap: "两条直接事实组成关联路径，不是因果结论。",
          evidence: ["project", "graph"],
        }
      : {
          status: "unknown",
          text: "尚无完整的两跳证据。",
          gap: "需要研究关系与技术关系两条证据在所选时间均可用。",
          evidence: facts.map((m) => m.id),
        };
  }
  if (question === queryPresets[3])
    return {
      status: "unknown",
      text: "尚不能确定论文是否已提交。",
      gap: "目前只有条件计划，没有实际提交证据。",
      evidence: memories.filter((m) => m.id === "paper").map((m) => m.id),
    };
  return {
    status: "unknown",
    text: "这条问题尚无模拟解析规则。",
    gap: "请使用下方示例问题体验查询；当前没有连接语言模型。",
    evidence: [],
  };
}
