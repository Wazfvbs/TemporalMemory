/** Display-only wording. Never writes back to assertions or infers validity. */
import { label } from "./api";

export const predicateLabels: Record<string, string> = {
  likes_language: "喜欢的编程语言", participates_in: "参与项目", uses_language: "使用语言",
  office_city: "办公室城市", primary_office_city: "主要办公城市", primary_workplace: "主要工作城市",
  primary_residence: "主要居住地", certificate_award_year: "获证年份", project_task: "负责的任务",
  project_official_deadline: "项目截止日期", training_plan: "培训计划",
};
const verbs: Record<string, (s: string, o: string) => string> = {
  likes_language: (s, o) => s + "喜欢 " + o,
  participates_in: (s, o) => s + "参与「" + o + "」项目",
  uses_language: (s, o) => s + "使用 " + o,
  office_city: (s, o) => s + "的办公室位于" + o,
  primary_office_city: (s, o) => s + "的主要办公城市是" + o,
  primary_workplace: (s, o) => s + "的主要工作城市是" + o,
  primary_residence: (s, o) => s + "的主要居住地是" + o,
  certificate_award_year: (s, o) => s + "的获证年份为 " + o,
  project_task: (s, o) => s + "负责" + o,
  project_official_deadline: (s, o) => s + "的截止日期为 " + o,
  training_plan: (s, o) => s + "的培训计划是「" + o + "」",
};
export const entityLabel = (value: string) => value === "user" ? "我" : value;
export const predicateLabel = (value: string) => predicateLabels[value] || value;
export function record(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}
export const rows = (value: unknown): Record<string, unknown>[] => Array.isArray(value) ? value.map(record) : [];
export const text = (value: unknown) => typeof value === "string" ? value : "";

export function factTitle(value: unknown): string {
  const assertion = record(value), memory = assertion.memory ? record(assertion.memory) : assertion;
  const subject = text(memory.subject), predicate = text(memory.predicate), object = text(memory.object);
  if (!subject || !predicate || !object) return "字段不完整，查看原始记录";
  return verbs[predicate]?.(entityLabel(subject), object) || [entityLabel(subject), predicate, object].join(" · ");
}

export function factQualifiers(value: unknown): string[] {
  const assertion = record(value), memory = assertion.memory ? record(assertion.memory) : assertion;
  const qualifiers: string[] = [];
  const modality = text(memory.modality);
  if (modality && !["current_fact", "preference"].includes(modality)) qualifiers.push(label(modality));
  if (assertion.polarity === "negated") qualifiers.push("否定断言");
  if (assertion.polarity === "unknown") qualifiers.push("极性未知");
  if (assertion.content_status === "ambiguous") qualifiers.push("内容待核对");
  else if (memory.uncertain === true) qualifiers.push("存在不确定性");
  if (Array.isArray(assertion.uncertainty_dimensions)) {
    if (assertion.uncertainty_dimensions.includes("time")) qualifiers.push("时间待核对");
    if (assertion.uncertainty_dimensions.includes("modality")) qualifiers.push("模态待核对");
  }
  if (memory.condition) qualifiers.push("条件：「" + text(memory.condition) + "」");
  else if (assertion.condition_scope === "unknown") qualifiers.push("条件未知");
  return qualifiers;
}
export function runFailure(value: unknown): string {
  const error = record(value), attempt = rows(error.attempts).at(-1);
  const code = text(attempt?.status) || text(error.code);
  if (code === "incomplete_completion") return "模型响应被截断，结构化输出未完成。请查看响应校验中的 Token 上限与实际用量；本次未自动重复相同请求。";
  if (code.includes("evidence") || code.includes("source")) return "模型引用未通过原文校验。来源已保留，请展开响应校验核对；没有放宽引用规则。";
  return "本次未完整完成：" + code + "。可查看各阶段已提交的产物。";
}
export const actionLabels: Record<string, string> = {
  ADD: "新增", MERGE: "合并重复", SUPERSEDE: "替代版本", COEXIST: "保留共存", CONFIRM: "待确认", IGNORE: "忽略",
};
export const actionLabel = (value: string) => actionLabels[value] || value;
export const relationLabel = (value: string) => ({equivalent: "语义等价", complementary: "语义互补",
  contradictory: "语义矛盾", unrelated: "无关", entailment: "蕴含"} as Record<string, string>)[value] || value;
export function milliseconds(value: unknown) {
  return typeof value === "number" && Number.isFinite(value) ? (value / 1000).toFixed(2) + " 秒" : "耗时未记录";
}
