"""Explicit v2 extraction/analysis contracts; legacy prompts stay available."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

from pydantic import Field

from temporal_memory.contracts import SemanticAnalysis
from temporal_memory.contracts.assertions import CompatibilityAssessment, TransitionMention, CURRENT_CUE, ONLY_ONCE, NEGATION
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.extraction.llm import (
    AnalysisOutput, ExtractedCandidate, ExtractedEpisode, ExtractedMemory, LLMExtractor, make_candidate,
    _INTENT_OR_HYPOTHESIS,
)
from temporal_memory.extraction.structured import OutputRejected


class ScopedMemory(ExtractedMemory):
    # Object type is an independent, optional annotation.  It is never
    # inferred from the relation name and may remain null when ambiguous.
    entity_type: str | None = None
    modality: Literal["current_fact", "historical_fact", "current_plan", "future_plan", "preference", "cancelled_plan", "hypothesis"]
    polarity: Literal["affirmed", "negated", "unknown"]
    condition_scope: Literal["unconditional", "conditional", "unknown"]
    uncertainty_dimensions: tuple[Literal["content", "time", "condition", "modality"], ...]
    current_observation: bool
    observation_evidence: str | None
    transition: TransitionMention | None


class AssertionExtractionOutput(StrictRecord):
    memories: tuple[ScopedMemory, ...] = Field(max_length=8)


@dataclass(frozen=True)
class ScopedCandidate(ExtractedCandidate):
    raw: ScopedMemory


class AssertionExtractor(LLMExtractor):
    def __init__(self, generator, predicates, *, subjects=("user",), open_relations=False):
        super().__init__(generator, predicates, subjects=subjects)
        # The historical protocols use a closed predicate vocabulary.  The
        # live workbench may opt into open relation proposals while retaining
        # all source, subject and evidence validation below.
        self.open_relations = bool(open_relations)

    def validate_output(self, episode, output):
        super().validate_output(episode, output, allow_open_relations=self.open_relations)
        for i, memory in enumerate(output.memories):
            prefix = f"memories.{i}."
            if (memory.modality in {"current_plan", "future_plan"} and memory.condition is None
                    and not memory.uncertain and not _INTENT_OR_HYPOTHESIS.search(memory.evidence_text)
                    and re.search(r"现在|目前|至今|到今天", memory.evidence_text)
                    and re.search(r"是|住在|居住|办公", memory.evidence_text)):
                raise OutputRejected("plan_without_intent_evidence", field_path=prefix + "modality")
            if (memory.condition_scope == "conditional") != (memory.condition is not None):
                raise OutputRejected("inconsistent_condition_scope", field_path=prefix + "condition_scope")
            if len(set(memory.uncertainty_dimensions)) != len(memory.uncertainty_dimensions):
                raise OutputRejected("duplicate_uncertainty_dimensions", field_path=prefix + "uncertainty_dimensions")
            if memory.current_observation:
                evidence = memory.observation_evidence
                if not evidence or evidence not in episode.source_text or memory.object not in evidence or not CURRENT_CUE.search(evidence):
                    raise OutputRejected("ungrounded_observation", field_path=prefix + "observation_evidence")
            transition = memory.transition
            if transition is None:
                continue
            texts = (transition.evidence_text, transition.change_expression, transition.previous_object, transition.new_object)
            if (any(text not in episode.source_text for text in texts)
                    or transition.change_expression not in transition.evidence_text
                    or transition.previous_object not in transition.evidence_text
                    or transition.new_object not in transition.evidence_text
                    or transition.previous_object == transition.new_object or transition.new_object != memory.object):
                raise OutputRejected("ungrounded_transition", field_path=prefix + "transition")
            for text in (transition.single_change_evidence, transition.scope_start_expression, transition.scope_end_expression):
                if text is not None and text not in transition.evidence_text:
                    raise OutputRejected("ungrounded_transition", field_path=prefix + "transition")
            if transition.single_change_evidence and (not ONLY_ONCE.search(transition.single_change_evidence)
                    or NEGATION.search(transition.single_change_evidence)):
                raise OutputRejected("unproven_unique_transition", field_path=prefix + "transition.single_change_evidence")

    def extract(self, episode):
        result = self.generator.run(task="extraction", prompt_version="extraction-zh-v4-assertion",
            instruction=("逐条提取用户本次陈述，包括模糊陈述、计划、否定及纠正；所有用户原文由系统另行保存。"
                "主体只用 subjects，第一人称为 user；predicate 只用给定键。object 和 evidence_text 保持原文表面值，"
                "evidence_text 为连续原文且必须包含 object。日期表达逐字复制原文；未知日期为 null，记录时间不是事实起点。"
                "先判断事实/偏好/计划/取消；已发生事实不能标成计划，未来日期本身不能证明计划。"
                "condition 只复制条件原文；condition_scope 必须明确分类：未能判断为 unknown，无条件陈述经语义判断为 unconditional，"
                "存在明确条件则 conditional 并保留 condition。null condition 本身不能证明 unconditional。"
                "polarity 区分肯定、否定、未知；假设/推测及内容不明确 uncertain=true。"
                "假设或推测使用 hypothesis，不得强行转成事实或计划。"
                "uncertainty_dimensions 分开描述 content/time/condition/modality；仅时间未知时内容可明确，不应仅因此置 uncertain=true。"
                "current_observation 仅用于原文明确现在/今天等时点的状态，observation_evidence 复制含对象及当前线索的完整原文片段。"
                "transition 仅表示原文明示的状态迁移：前值、后值、迁移日期表达和证据。single_change_evidence 只有明确仅一次变化时填写，"
                "scope_start_expression/scope_end_expression 原样记录该约束的范围，不能编造日期或将模糊月份填成一号。"
                "一个迁移叙述可以是 historical_fact；过去事实与当前事实仍需保持原始子模态。"
                "不输出数据库动作；无法结构化则 memories=[]，系统保留原文和处理状态。"),
            payload={"episode": episode.model_dump(mode="json"), "predicates": self.predicates, "subjects": list(self.subjects)},
            output_type=AssertionExtractionOutput, validate=lambda output: self.validate_output(episode, output))
        candidates = []
        for i, raw in enumerate(result.value.memories):
            base = make_candidate(episode, raw, i)
            candidates.append(ScopedCandidate(base.fact, base.evidence, base.uncertain, raw))
        return ExtractedEpisode(tuple(candidates), result.attempts)


class CompatibilityOutput(AnalysisOutput):
    compatibility: tuple[CompatibilityAssessment, ...]


class CompatibilityAnalyzer:
    output_type = CompatibilityOutput
    prompt_version = "relations-zh-v3-compatibility"
    instruction_suffix = ""

    def __init__(self, generator, policy_config):
        self.generator, self.policy_config = generator, policy_config

    def analyze(self, episode, candidate, memories):
        ids = {f.fact_id for f in memories}

        def validate(output):
            relations = {r.fact_id: r.relation for r in output.relations}
            if len(relations) != len(output.relations) or set(relations) != ids:
                raise OutputRejected("incomplete_or_unknown_relation_ids")
            compatibility = {c.fact_id: c for c in output.compatibility}
            if len(compatibility) != len(output.compatibility) or set(compatibility) != ids:
                raise OutputRejected("incomplete_compatibility_ids")
            if output.target_fact_id is not None and output.target_fact_id not in ids:
                raise OutputRejected("unknown_update_target")
            # Invalid model quotes are sanitized after the call.  They do not
            # invalidate the extracted candidate, but they cannot authorize a
            # replacement or coexistence decision.
            for item in output.compatibility:
                if relations[item.fact_id] == "contradictory" and item.can_coexist is True:
                    raise OutputRejected("inconsistent_compatibility")

        result = self.generator.run(task="relations", prompt_version=self.prompt_version,
            instruction=("分别判断断言身份和兼容性。relations 保留 equivalent/complementary/different/contradictory/unknown 五类："
                "equivalent 同一断言；complementary 同一断言细节补充；different 独立断言；contradictory 不能同时成立。"
                "额外为每条旧候选给出 compatibility：same_assertion 和 can_coexist 均为 true/false/null；"
                "null 表示证据不足，不能把没有发现矛盾自动当兼容。多值独立不同对象且原文明示也/仍同时成立时可共存。"
                "evidence_text 必须是支持判断的当前消息连续片段；未知条件不自动等同，单值互斥约束不能绕过。"
                "每条旧候选在两个数组中各出现一次，禁止编造 ID。不同时间/条件不自动矛盾，新增进展不自动否定旧事实。"
                "intent 区分 assert/replace/cancel/correct；明确取代/取消给出目标及原文依据；不确定置 uncertain=true。"
                "retain 只表达长期保留建议；不要输出数据库动作或置信度。" + self.instruction_suffix),
            payload={"source_text": episode.source_text, "candidate": candidate.model_dump(mode="json"),
                "memories": [f.model_dump(mode="json") for f in memories],
                "predicate_cardinality": {"single_valued": sorted(self.policy_config.single_valued_predicates),
                                          "multi_valued": sorted(self.policy_config.multi_valued_predicates)}},
            output_type=self.output_type, validate=validate)
        info = self.generator.backend.info
        # Versioned adapters may include diagnostic fields; raw replies remain
        # in model_attempts, while only defined semantic fields reach policy.
        # A malformed quote must not make an otherwise grounded assertion
        # disappear.  Preserve the raw model attempt, but remove the unsafe
        # evidence and force a conservative CONFIRM path.  The policy can then
        # never treat an invented quote as support for coexistence or update.
        raw_output = result.value
        sanitized = False
        safe_compatibility = []
        for item in raw_output.compatibility:
            valid_quote = item.evidence_text is not None and item.evidence_text in episode.source_text
            supports_coexistence = valid_quote and candidate.object in item.evidence_text
            if item.evidence_text is not None and not valid_quote:
                sanitized = True
            if item.can_coexist is True and not supports_coexistence:
                sanitized = True
                safe_compatibility.append(item.model_copy(update={"can_coexist": None, "evidence_text": None}))
            else:
                safe_compatibility.append(item.model_copy(update={
                    "evidence_text": item.evidence_text if valid_quote else None
                }))
        safe_intent_evidence = raw_output.evidence_text
        if safe_intent_evidence is not None and safe_intent_evidence not in episode.source_text:
            safe_intent_evidence = None
            sanitized = True
        if sanitized:
            raw_output = raw_output.model_copy(update={
                "compatibility": tuple(safe_compatibility),
                "evidence_text": safe_intent_evidence,
                "uncertain": True,
            })
        semantic = {k: v for k, v in raw_output.model_dump().items() if k in SemanticAnalysis.model_fields}
        return SemanticAnalysis.model_validate(semantic | {
            "model_version": info.model_id + "@" + (info.revision or "unverified")}), result.attempts
