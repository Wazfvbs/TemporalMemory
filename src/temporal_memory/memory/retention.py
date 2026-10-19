"""V3 guards an inconsistent discard suggestion without accepting its fact."""

from typing import Literal

from temporal_memory.contracts import Decision, UpdateAction
from temporal_memory.extraction.assertions import CompatibilityAnalyzer, CompatibilityOutput
from temporal_memory.memory.compatibility import CompatibilityPolicy
from temporal_memory.memory.manager import MemoryManager


class RetentionOutput(CompatibilityOutput):
    retention_reason: Literal["durable_assertion", "valuable_update", "duplicate", "transient", "unsafe", "unknown"]


class RetentionAnalyzer(CompatibilityAnalyzer):
    output_type = RetentionOutput
    prompt_version = "relations-zh-v4-retention"
    instruction_suffix = (
        "retain 仅指新 candidate 是否有长期记忆价值，不指旧 target 是否继续保留。"
        "新事实与旧事实矛盾不代表新事实无价值；明确更新一般仍需保留新断言。"
        "重复陈述也可提供新来源，不应仅因重复就置 retain=false。"
        "retention_reason 单独说明新断言价值，valuable_update 为有价值更新，"
        "transient 为无长期价值内容；不确定时标 unknown，不猜数据库动作。"
    )


class RetentionPolicy(CompatibilityPolicy):
    def decide(self, request, candidates):
        sem, new = request.analysis, request.candidate
        evidence = request.extraction_evidence
        # Source assertions are already durable. Here only prevent a valuable
        # configured factual update from disappearing behind retain=false.
        if (not sem.retain and new.predicate in self.config.single_valued_predicates
                and new.modality in {"current_fact", "historical_fact"}
                and evidence is not None and evidence.evidence_text in request.episode.source_text
                and new.object in evidence.evidence_text):
            relations = {r.fact_id: r.relation for r in sem.relations}
            peers = [old for old in candidates if old.retired_at is None
                     and (old.subject, old.predicate, old.condition) == (new.subject, new.predicate, new.condition)
                     and old.modality in {"current_fact", "historical_fact"} and old.object != new.object]
            affected = tuple(old.fact_id for old in peers if relations.get(old.fact_id) == "contradictory"
                             or (sem.intent in {"replace", "correct"} and sem.target_fact_id == old.fact_id))
            if affected:
                return Decision(action=UpdateAction.CONFIRM, affected_fact_ids=affected,
                    reason="新事实更新与不保留建议不一致，保留原始 retain=false 及断言等待确认；不覆盖旧事实")
        return super().decide(request, candidates)


class RetentionMemoryManager(MemoryManager):
    def __init__(self, store, config):
        super().__init__(store, config)
        self.policy = RetentionPolicy(config)
