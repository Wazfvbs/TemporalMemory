/** Presentation-only grouping. A shared topic never asserts temporal coexistence. */
import type { Memory } from "./model";

export type MemoryCluster = {id: string; title: string; caption: string; color: string; memories: Memory[]; order: number};
const personalSubjects = new Set(["user", "我", "林舟"]);
const participation = new Set(["participates_in", "参与", "参与项目", "研究"]);
const residence = new Set(["primary_residence", "primary_office_city", "primary_workplace", "temporary_location", "居住地", "居住", "居住在", "办公地"]);
const preferences = new Set(["likes", "eats", "prefers", "喜欢", "偏好", "喜欢吃"]);

/** Only an explicit scope, never a project merely mentioned in the same message. */
function projectScope(condition: string | undefined, projects: Set<string>): string | null {
  if (!condition) return null;
  const scope = condition.trim();
  if (projects.has(scope)) return scope;
  const framed = /^在(.+?)(?:中|里)$/.exec(scope)?.[1]?.trim();
  if (framed && projects.has(framed)) return framed;
  const name = framed || scope;
  // A named project scope can introduce its own display group even before a
  // separate participation assertion exists. Prerequisites are not scopes.
  if (!/^[^，,。；;\n]+项目$/.test(name) || /^(?:如果|当|完成|结束)|项目(?:以及|和|与|、)/.test(name)) return null;
  const aliases = [...projects].filter(p => p === name || `${p}项目` === name);
  return aliases.length === 1 ? aliases[0] : aliases.length === 0 ? name : null;
}

function quotedProject(memory: Memory, projects: Set<string>): string | null {
  // Read this assertion's quoted evidence, not the full message shared by other
  // assertions. An explicit leading scope must contain this assertion's object
  // in the same sentence; co-mention elsewhere does not establish membership.
  const match = /^在([^，,。；;\n]+?)(?:中|里)[，,\s]*(.+)$/.exec(memory.serverEvidence?.trim() || "");
  if (!match || !match[2].split(/[。；;\n]/, 1)[0].includes(memory.object)) return null;
  return projectScope(match[1], projects);
}

export function memoryClusters(memories: Memory[], context: Memory[] = memories): MemoryCluster[] {
  const projects = new Set(context.filter(m => participation.has(m.predicate) || m.objectType === "project").map(m => m.object));
  const scopedProjects = new Set(context.map(m => projectScope(m.condition, projects) || quotedProject(m, projects))
    .filter((p): p is string => p !== null));
  for (const project of scopedProjects) projects.add(project);
  const groups = new Map<string, MemoryCluster>();
  for (const memory of memories) {
    let key: string, title: string, color: string, order: number;
    const project = projects.has(memory.subject) ? memory.subject
      : participation.has(memory.predicate) || memory.objectType === "project" ? memory.object
      : projectScope(memory.condition, projects) || quotedProject(memory, projects);
    if (project) { key = `project:${project}`; title = project; color = "#bd9569"; order = 1; }
    else if (!personalSubjects.has(memory.subject)) { key = `entity:${memory.subject}`; title = memory.subject; color = "#879fc0"; order = 7; }
    else if (residence.has(memory.predicate)) { key = "residence"; title = "生活与居住"; color = "#829dc5"; order = 0; }
    else if (memory.predicate === "likes_language" || (memory.objectType === "programming_language" && preferences.has(memory.predicate))) {
      key = "languages"; title = "编程语言偏好"; color = "#ad8caf"; order = 2;
    } else if (preferences.has(memory.predicate) || memory.kind === "preference") {
      key = "preferences"; title = "兴趣与日常"; color = "#bc96a4"; order = 3;
    } else if (["uses", "使用", "工具"].includes(memory.predicate)) {
      key = "tools"; title = "工具与协作"; color = "#7baba0"; order = 4;
    } else if (["training_plan", "completed_training", "meeting_plan", "attended", "计划提交", "可能参加"].includes(memory.predicate)
        || memory.kind === "plan") {
      key = "events"; title = "学习与安排"; color = "#b6a06e"; order = 5;
    } else { key = "other"; title = "其他记忆"; color = "#8d9bad"; order = 8; }
    const id = `cluster:${key}`;
    if (!groups.has(id)) groups.set(id, {id, title, color, order, memories: [],
      caption: project ? "参与、职责与相关记录" : key === "residence" ? "观察、历史与未来计划" : "同一话题 · 各自保留来源"});
    groups.get(id)!.memories.push(memory);
  }
  return [...groups.values()].sort((a, b) => a.order - b.order || a.id.localeCompare(b.id)).map(group => ({...group,
    // Recent reports first is a display order, never a current-state decision.
    memories: group.memories.sort((a, b) => b.recorded.localeCompare(a.recorded) || a.id.localeCompare(b.id)),
  }));
}

export const CLUSTER_WIDTH = 556;
export const CLUSTER_PREVIEW = 2;
export function clusterHeight(count: number) { return 112 + Math.ceil(count / 2) * 184; }

/** Stable columns and staggered anchors; only the expanded column needs more space. */
export function clusterPositions(clusters: {id: string; height: number}[]) {
  const bottoms = [30, 100, 0];
  return new Map(clusters.map((c, i) => {
    const column = i % 3;
    const position = {x: column * (CLUSTER_WIDTH + 84), y: bottoms[column]};
    bottoms[column] += c.height + 74;
    return [c.id, position];
  }));
}
