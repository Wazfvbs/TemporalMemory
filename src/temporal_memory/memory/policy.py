"""Conservative, deterministic decisions over validated semantic evidence."""

from __future__ import annotations

from collections.abc import Sequence

from temporal_memory.contracts import Decision, MemoryFact, UpdateAction
from temporal_memory.memory.models import IngestRequest, PolicyConfig


def same_slot(left: MemoryFact, right: MemoryFact) -> bool:
    return (
        left.subject, left.predicate, left.condition, left.modality
    ) == (right.subject, right.predicate, right.condition, right.modality)


def same_claim(left: MemoryFact, right: MemoryFact) -> bool:
    return same_slot(left, right) and (
        left.object, left.valid_from, left.valid_to
    ) == (right.object, right.valid_from, right.valid_to)


def definitely_disjoint(left: MemoryFact, right: MemoryFact) -> bool:
    # Unknown upper bounds never prove continuing validity or disjointness.
    return left.overlaps(right) is False


class ConservativePolicy:
    def __init__(self, config: PolicyConfig) -> None:
        self.config = config

    def decide(self, request: IngestRequest, candidates: Sequence[MemoryFact]) -> Decision:
        candidate = request.candidate
        analysis = request.analysis

        def result(action: UpdateAction, reason: str, ids: tuple[str, ...] = ()) -> Decision:
            return Decision(action=action, reason=reason, affected_fact_ids=ids)

        if not analysis.retain:
            return result(UpdateAction.IGNORE, "分析明确标记为无需长期保留，保存审计但不接纳事实")
        if analysis.uncertain:
            return result(UpdateAction.CONFIRM, "模型标记陈述含糊或无法完整表达，暂不接纳事实")
        if analysis.intent == "correct":
            return result(UpdateAction.CONFIRM, "追溯更正需要确认，保留当前版本")

        active = [fact for fact in candidates if fact.retired_at is None]
        peers = [fact for fact in active if same_slot(candidate, fact)]
        relations = {item.fact_id: item.relation for item in analysis.relations}

        if analysis.intent in {"replace", "cancel"}:
            target = next((fact for fact in active if fact.fact_id == analysis.target_fact_id), None)
            if target is None:
                return result(UpdateAction.CONFIRM, "取代/取消目标缺失、已失效或未召回")
            evidence = analysis.evidence_text
            if evidence is None or evidence not in request.episode.source_text:
                return result(UpdateAction.CONFIRM, "明确取代/取消需要可回溯到来源的证据片段")
            target_slot = [fact for fact in active if same_slot(target, fact)]
            if len(target_slot) != 1:
                return result(UpdateAction.CONFIRM, "同一属性范围存在多个有效目标，不能自动取代")
            if analysis.intent == "cancel":
                matching_plan = (
                    target.modality in {"current_plan", "future_plan"}
                    and candidate.modality == "cancelled_plan"
                    and (candidate.subject, candidate.predicate, candidate.condition, candidate.object)
                    == (target.subject, target.predicate, target.condition, target.object)
                )
                if not matching_plan:
                    return result(UpdateAction.CONFIRM, "取消必须精确指向同一条件下的既有计划")
            elif not same_slot(candidate, target):
                return result(UpdateAction.CONFIRM, "取代的条件或 modality 不一致，计划不能抹去当前事实")
            elif candidate.predicate not in self.config.single_valued_predicates:
                return result(UpdateAction.CONFIRM, "自动取代仅支持已配置的互斥谓词")
            if (
                candidate.valid_from is None or target.valid_from is None
                or candidate.valid_from <= target.valid_from
            ):
                return result(UpdateAction.CONFIRM, "生效日期未知、同日或早于旧版本，无法安全截断")
            if target.valid_to is not None and target.valid_to < candidate.valid_from:
                return result(UpdateAction.COEXIST, "旧事实已明确结束，新增时间段共存", (target.fact_id,))
            return result(UpdateAction.SUPERSEDE, "明确取代/取消，保存旧版本并截断有效日期", (target.fact_id,))

        if candidate.modality == "cancelled_plan":
            return result(UpdateAction.CONFIRM, "取消记录必须提供明确的取消意图与目标")

        duplicates = [fact for fact in active if same_claim(candidate, fact)]
        if len(duplicates) == 1:
            return result(UpdateAction.MERGE, "内容、条件与日期完全一致，仅追加来源", (duplicates[0].fact_id,))
        if len(duplicates) > 1:
            return result(UpdateAction.CONFIRM, "存在多个重复目标，需要确认合并对象")

        for peer in peers:
            if definitely_disjoint(candidate, peer):
                continue
            relation = relations.get(peer.fact_id, "unknown")
            if relation in {"unknown", "equivalent", "complementary"}:
                return result(UpdateAction.CONFIRM, "语义关系未知或互补/等价但字段不一致，不自动合并", (peer.fact_id,))
            if candidate.predicate in self.config.single_valued_predicates:
                return result(UpdateAction.CONFIRM, "互斥谓词存在潜在时间冲突，但没有明确取代证据", (peer.fact_id,))
            if relation == "contradictory":
                return result(UpdateAction.CONFIRM, "语义矛盾需要确认，不能依据消息新旧覆盖", (peer.fact_id,))
            if candidate.predicate not in self.config.multi_valued_predicates:
                return result(UpdateAction.CONFIRM, "谓词互斥性尚未配置", (peer.fact_id,))

        # Related memories outside this slot do not authorize attribute merging.
        cross_slot_ambiguity = [
            fact for fact in active if not same_slot(candidate, fact)
            and relations.get(fact.fact_id) in {"equivalent", "complementary", "contradictory", "unknown"}
        ]
        if cross_slot_ambiguity:
            return result(UpdateAction.CONFIRM, "跨属性语义关系需规范化或确认", tuple(f.fact_id for f in cross_slot_ambiguity))
        if candidates:
            return result(UpdateAction.COEXIST, "时间不相交、条件/modality 不同或多值属性可独立保留")
        return result(UpdateAction.ADD, "完整属性扫描未发现相关事实，新增独立信息")
