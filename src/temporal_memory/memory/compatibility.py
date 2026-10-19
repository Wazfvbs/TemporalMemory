"""Opt-in compatible assertion acceptance without changing legacy six actions."""

from temporal_memory.contracts import Decision, UpdateAction
from temporal_memory.memory.manager import MemoryManager
from temporal_memory.memory.policy import ConservativePolicy, definitely_disjoint, same_slot


class CompatibilityPolicy(ConservativePolicy):
    def decide(self, request, candidates):
        original = super().decide(request, candidates)
        analysis, fact = request.analysis, request.candidate
        # Additional evidence can veto acceptance. It must never be ignored
        # merely because the legacy relation label happens to be "different".
        if original.action == UpdateAction.COEXIST and any(
                item.can_coexist is False for item in analysis.compatibility):
            return Decision(action=UpdateAction.CONFIRM, reason="独立兼容判断明确否定共存，保留断言等待确认")
        if (original.action != UpdateAction.CONFIRM or not analysis.retain or analysis.uncertain
                or analysis.intent != "assert" or fact.predicate not in self.config.multi_valued_predicates
                or fact.modality not in {"current_fact", "historical_fact", "preference"}):
            return original
        assessments = {a.fact_id: a for a in analysis.compatibility}
        relations = {r.fact_id: r.relation for r in analysis.relations}
        checked = False
        for old in candidates:
            if old.retired_at is not None:
                continue
            if not same_slot(fact, old):
                if relations.get(old.fact_id) != "different":
                    return original
                continue
            if definitely_disjoint(fact, old):
                continue
            if old.object == fact.object or relations.get(old.fact_id) not in {"complementary", "different"}:
                return original
            assessment = assessments.get(old.fact_id)
            if (assessment is None or assessment.same_assertion is not False or assessment.can_coexist is not True
                    or not assessment.evidence_text or assessment.evidence_text not in request.episode.source_text
                    or fact.object not in assessment.evidence_text):
                return original
            # Null conditions stay unknown: require explicit source evidence for
            # both assertions instead of inferring equality from two nulls.
            if fact.condition is None and old.object not in assessment.evidence_text:
                return original
            checked = True
        if not checked:
            return original
        return Decision(action=UpdateAction.COEXIST, reason="版本化兼容评估确认独立多值断言，原文支持共同成立")


class CompatibilityMemoryManager(MemoryManager):
    def __init__(self, store, config):
        super().__init__(store, config)
        self.policy = CompatibilityPolicy(config)
