/** Transport DTOs. Raw evidence stays separate from display labels. */
export type Session = {id: string; title: string; mode: "mock" | "live"; protocol: string};
export type Capabilities = {live_enabled: boolean; predicates: Record<string, string>; state_predicates: string[];
  natural_query?: boolean;
  memory_space_version?: string; generation_max_tokens?: number;
  fixtures: {id: string; text: string}[]; call_limit_per_run: number};
export type Source = {episode_id: string; source_text: string; recorded_at: string; created_at: string};
export type Resolution = {status: string; value: string | null; assertion_ids: string[]; gaps: string[];
  assumptions: string[]; request: {mode: string; subject: string; predicate: string; condition: string | null}};
export type MemoryItem = {id: string; assertion: {known_at: string; polarity: string; condition_scope: string;
  raw_memory?: {entity_type?: string};
  content_status: string; evidence: {evidence_text: string};
  memory: {subject: string; predicate: string; object: string; modality: string; condition: string | null;
  valid_from: string | null; valid_to: string | null}};
  annotation: {observed_at: string | null; coverage_start: string | null; coverage_through: string | null;
    asserted_on: string | null; asserted_start: string | null} | null;
  source: Source; storage_actions: {event: {action: string; reason: string}}[];
  state_resolution?: Resolution | null; recorded_state_decisions: unknown[];
  assertion_ids?: string[]; members?: MemoryItem[]; sources?: Source[]; source_count?: number;
  memory_status?: "recorded" | "superseded" | "conflicting" | "correction_pending" | "needs_review" | "pending";
  temporal_status?: string; object_role?: string;
  corrections?: {status: string; evidence: string; episode_id: string; subject_changed: boolean; modality_changed: boolean}[]};
export type GraphEdge = {id: string; source: string; target: string; subject: string; predicate: string; object: string;
  assertion_ids: string[]; state_status: string; temporal_status: string; condition_status: string; kind: string; reasons: string[];
  memory_status?: string; display_label?: string};
export type GraphView = {nodes: {id: string; label: string; kind?: "memory" | "entity"; memory_id?: string; role?: string}[]; edges: GraphEdge[]; exclusions: unknown[]; transitions: unknown[];
  incomplete: boolean; query: QuerySpec; path_result?: PathResult};
export type PathResult = {status: string; incomplete: boolean; reasons: string[];
  paths: {status: string; assertion_ids: string[]; episode_ids: string[]; reasons: string[];
    steps: {edge_id: string; reversed: boolean; from_entity_id: string; to_entity_id: string}[]}[];
  budget: {fact_count: number; assertion_count: number; source_chars: number}};
export type QuerySpec = {kind: "state" | "graph" | "recall"; subject: string; predicate?: string | null; target?: string | null;
  object_types?: string[]; modalities?: string[];
  predicates?: string[]; mode: "latest_known" | "strict_history"; known_as_of: string; reference_at?: string | null;
  valid_on?: string | null; interpretation?: "reanalysis" | "recorded"; condition?: string | null;
  satisfied_conditions?: string[]; max_hops?: 1 | 2; include_uncertain?: boolean;
  fact_budget?: number; assertion_budget?: number; context_char_budget?: number};
export type Draft = {status: string; question: string; query: QuerySpec | null; gaps: string[]; note?: string;
  auto_execute?: boolean; parser?: string; plan?: Record<string, unknown>};
export type Event = {run_id: string; seq: number; stage: string; status: string; occurred_at: string;
  artifact: Record<string, unknown>};
export type AnswerDetail = {status: string; text: string; citations: string[]; gaps: string[];
  mode: string; model_used: boolean; fallback_reason?: string; error_code?: string};
export type Run = {id: string; session_id: string; kind: "message" | "query"; status: string;
  request: {text?: string; question?: string; query?: QuerySpec; known_as_of?: string}; created_at: string; events?: Event[];
  result: {answer?: string; status?: string; kind?: string; gaps?: string[]; decision?: {resolution: Resolution};
    answer_detail?: AnswerDetail; query?: QuerySpec; evidence_bundle?: {assertion_ids: string[];
      evidence: {assertion?: Record<string, unknown>; record?: Record<string, unknown>; source: Source}[]};
    result?: PathResult; graph?: GraphView; evidence?: {assertion: {assertion_id: string}; source: Source}[];
    error?: {category: string; code: string}; usage?: {chat_calls: number; embedding_calls: number;
      real_api_calls: number; cost: number | null; calls: unknown[]}; [key: string]: unknown} | null};
export type Accepted = {run_id: string; status: string};
export const terminal = (status: string) => ["succeeded", "failed", "interrupted"].includes(status);

export class ApiError extends Error {
  constructor(public code: string, public status: number) { super(code); }
}
export async function api<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api${path}`, {method: body === undefined ? "GET" : "POST", signal,
    headers: body === undefined ? undefined : {"Content-Type": "application/json"},
    body: body === undefined ? undefined : JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw new ApiError(data.error?.code || data.detail || `HTTP_${response.status}`, response.status);
  return data;
}
/** Workbench-v2 transport. Existing callers keep the legacy /api contract. */
export async function apiV2<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/v2${path}`, {method: body === undefined ? "GET" : "POST", signal,
    headers: body === undefined ? undefined : {"Content-Type": "application/json"},
    body: body === undefined ? undefined : JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw new ApiError(data.error?.code || data.detail || `HTTP_${response.status}`, response.status);
  return data;
}
export {apiNext} from './nextApi';
export function graphParams(query: QuerySpec): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined || ["kind", "predicate", "condition", "fact_budget", "assertion_budget", "context_char_budget"].includes(key)) continue;
    if (Array.isArray(value)) value.forEach(v => params.append(key, v));
    else params.set(key, String(value));
  }
  return params.toString();
}
export function mergeEvents(previous: Event[], incoming: Event[]): Event[] {
  return [...new Map([...previous, ...incoming].map(e => [e.seq, e])).values()].sort((a, b) => a.seq - b.seq);
}
export function localTime(value: string) {
  const date = new Date(value);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 23);
}
export const labels: Record<string, string> = {
  partial: "部分回答", needs_clarification: "需要补充说明", unsupported: "暂不支持",
  supported: "有证据支持", unknown: "证据不足", conflicting: "证据冲突", not_applicable: "非单值状态",
  succeeded: "处理完成", failed: "执行失败", interrupted: "执行中断", queued: "排队中", running: "处理中",
  completed: "已完成", skipped: "已跳过", evidence_found: "找到证据路径", uncertain_evidence: "路径尚不确定",
  insufficient_evidence: "证据不足", search_incomplete: "检索不完整", current_fact: "事实", historical_fact: "历史事实",
  preference: "偏好", current_plan: "计划", future_plan: "未来计划", cancelled_plan: "已取消计划", hypothesis: "假设",
  recorded: "已记住", superseded: "已退出最新", correction_pending: "有更正待处理", needs_review: "内容待核对", pending: "待确认更新",
  not_requested: "未查询指定日期", not_selected: "该日未选中", assertion_reference: "来源断言关联",
  unconditional: "无显式条件", satisfied: "查询已确认满足", not_checked: "条件尚未确认满足",
};
export const label = (value: string) => labels[value] || value;
