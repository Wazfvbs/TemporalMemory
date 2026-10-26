"""Grounded extraction and semantic relations over replaceable chat backends."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import Field

from temporal_memory.contracts import Episode, MemoryFact, RelationAssessment, SemanticAnalysis
from temporal_memory.contracts.inference import ExtractionEvidence, InferenceAttempt
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.contracts.updates import PolicyConfig
from temporal_memory.extraction.structured import OutputRejected, StructuredGenerator
from temporal_memory.temporal import resolve_date_expression


EXTRACTION_PROMPT_VERSION = "extraction-zh-v3-modality"
RELATION_PROMPT_VERSION = "relations-zh-v2-cardinality"

# A bounded rejection guard, never a converter from model output to a fact.
# It checks source intent separately from the date at which a plan starts.
_INTENT_OR_HYPOTHESIS = re.compile(
    r"计划|打算|准备|意向|意图|决定|考虑|想|希望|盼|拟|预计|预期|安排|承诺|目标|"
    r"如果|假如|若|只要|可能|也许|或许|将|会|尚未|还没|没有|不|未"
)
_REALIZED_STATE = re.compile(
    r"已经|已于|已在|已从|(?:由|从).{1,64}(?:变为|变成|搬到|搬至|迁到|迁至|转为)"
)


def validate_plan_evidence(episode, memory):
    if (memory.modality not in {"current_plan", "future_plan"} or memory.uncertain
            or memory.condition is not None or _INTENT_OR_HYPOTHESIS.search(memory.evidence_text)
            or not _REALIZED_STATE.search(memory.evidence_text)):
        return
    start = resolve_date_expression(memory.start_expression, recorded_at=episode.recorded_at) if memory.start_expression else None
    if start and start.earliest == start.latest and start.latest <= episode.recorded_at.date():
        raise OutputRejected("plan_without_intent_evidence", field_path="modality")


class ExtractedMemory(StrictRecord):
    subject: str
    predicate: str
    object: str
    modality: Literal["current_fact", "historical_fact", "current_plan", "future_plan", "preference", "cancelled_plan"]
    condition: str | None
    evidence_text: str
    start_expression: str | None
    end_expression: str | None
    uncertain: bool


class ExtractionOutput(StrictRecord):
    memories: tuple[ExtractedMemory, ...] = Field(max_length=8)


class AnalysisOutput(StrictRecord):
    intent: Literal["assert", "replace", "cancel", "correct"]
    retain: bool
    uncertain: bool
    target_fact_id: str | None
    evidence_text: str | None
    relations: tuple[RelationAssessment, ...]


@dataclass(frozen=True)
class ExtractedCandidate:
    fact: MemoryFact
    evidence: ExtractionEvidence
    uncertain: bool


@dataclass(frozen=True)
class ExtractedEpisode:
    candidates: tuple[ExtractedCandidate, ...]
    attempts: tuple[InferenceAttempt, ...]


def make_candidate(episode: Episode, memory: ExtractedMemory, index: int) -> ExtractedCandidate:
    start = resolve_date_expression(memory.start_expression, recorded_at=episode.recorded_at) if memory.start_expression else None
    end = resolve_date_expression(memory.end_expression, recorded_at=episode.recorded_at) if memory.end_expression else None
    if start and end and start.earliest > end.latest:
        raise OutputRejected("inconsistent_time_mentions")
    evidence = ExtractionEvidence(
        evidence_text=memory.evidence_text, start_expression=memory.start_expression,
        end_expression=memory.end_expression,
        earliest_start=start.earliest if start else None, latest_start=start.latest if start else None,
        earliest_end=end.earliest if end else None, latest_end=end.latest if end else None,
    )
    fact_id = "fact_" + uuid5(NAMESPACE_URL, f"temporalmemory:{episode.user_id}:{episode.episode_id}:{index}").hex
    fact = MemoryFact(
        fact_id=fact_id, subject=memory.subject, predicate=memory.predicate, object=memory.object,
        modality=memory.modality, condition=memory.condition, status="current",
        valid_from=start.earliest if start and start.earliest == start.latest else None,
        valid_to=end.earliest if end and end.earliest == end.latest else None,
        source_episode_id=episode.episode_id, recorded_at=episode.recorded_at,
    )
    return ExtractedCandidate(fact, evidence, memory.uncertain)


class LLMExtractor:
    def __init__(self, generator: StructuredGenerator, predicates: dict[str, str], *, subjects=("user",)):
        if not predicates or not subjects or any(not name.strip() or not description.strip() for name, description in predicates.items()):
            raise ValueError("explicit predicate vocabulary and subjects are required")
        self.generator, self.predicates, self.subjects = generator, dict(predicates), tuple(subjects)

    def validate_output(self, episode: Episode, output: ExtractionOutput, *, allow_open_relations=False):
        for index, memory in enumerate(output.memories):
            prefix = f"memories.{index}."
            if memory.subject not in self.subjects or (
                    not allow_open_relations and memory.predicate not in self.predicates):
                raise OutputRejected("unconfigured_subject_or_predicate", field_path=prefix + "subject_or_predicate")
            if memory.evidence_text not in episode.source_text:
                raise OutputRejected("ungrounded_memory", field_path=prefix + "evidence_text")
            if memory.object not in memory.evidence_text:
                raise OutputRejected("ungrounded_memory", field_path=prefix + "object")
            for field in ("start_expression", "end_expression"):
                text = getattr(memory, field)
                if text is not None and text not in episode.source_text:
                    raise OutputRejected("ungrounded_time_expression", field_path=prefix + field)
            validate_plan_evidence(episode, memory)
            make_candidate(episode, memory, index)

    def extract(self, episode: Episode) -> ExtractedEpisode:
        result = self.generator.run(
            task="extraction", prompt_version=EXTRACTION_PROMPT_VERSION,
            instruction=("从中文消息提取本次新增的、值得长期保留的陈述。主体和谓词只用给定词表；第一人称映射为 user。"
                         "object 必须是 evidence_text 中的值或名词短语，不重复谓词或动词；例如主要研究NLP的 object 是NLP。"
                         "不缩写或补充信息；evidence_text 是原消息连续片段。"
                         "start_expression/end_expression 优先复制最小日期片段，例如2026年9月1日；未知为 null，不能用记录日期代替。"
                         "先判陈述类型，再判断其时间：已经发生或正在成立的变化是事实，不是过去已生效的计划。"
                         "日期本身不能证明计划或完成；current_fact/historical_fact 依据事实陈述，preference 用于偏好。"
                         "只有原文表达意图、打算或安排时才用计划模态；条件计划保留原文 condition，不能当已完成事实。"
                         "所有陈述的 condition 只复制原文条件，未说明为 null，不编造条件。"
                         "假设、推测、否定或无法完整表示的内容 uncertain=true，不能当确定事实。明确取消用 cancelled_plan。"
                         "current_plan 表示当前意向或已生效计划；future_plan 仅用于明确未来才生效的计划。"
                         "先确认确实是计划后才比较起始日期与 recorded_at；过去起点不意味着计划已完成。"
                         "无记忆时 memories 为空；不输出旧版本或数据库动作。每条陈述需填写全部 schema 字段。"),
            payload={"episode": episode.model_dump(mode="json"), "predicates": self.predicates,
                     "subjects": list(self.subjects)}, output_type=ExtractionOutput,
            validate=lambda output: self.validate_output(episode, output),
        )
        return ExtractedEpisode(
            tuple(make_candidate(episode, memory, index) for index, memory in enumerate(result.value.memories)),
            result.attempts,
        )


class LLMSemanticAnalyzer:
    def __init__(self, generator: StructuredGenerator, policy_config: PolicyConfig | None = None):
        self.generator, self.policy_config = generator, policy_config or PolicyConfig()

    def analyze(self, episode: Episode, candidate: MemoryFact, memories: tuple[MemoryFact, ...]):
        known_ids = {fact.fact_id for fact in memories}

        def validate(output: AnalysisOutput):
            ids = [relation.fact_id for relation in output.relations]
            if len(ids) != len(set(ids)) or set(ids) != known_ids:
                raise OutputRejected("incomplete_or_unknown_relation_ids")
            if output.target_fact_id is not None and output.target_fact_id not in known_ids:
                raise OutputRejected("unknown_update_target")
            if output.evidence_text is not None and output.evidence_text not in episode.source_text:
                raise OutputRejected("ungrounded_intent_evidence", field_path="evidence_text")

        result = self.generator.run(
            task="relations", prompt_version=RELATION_PROMPT_VERSION,
            instruction=("独立判断新陈述与每条候选旧记忆的语义关系，必须覆盖所有候选 ID，各一次。"
                         "equivalent 是同一断言；complementary 是同一断言的细节补充，不表示所有可共存信息。"
                         "different 表示独立断言：配置为多值、非互斥的不同对象可独立成立，不因话题相同就标 complementary。"
                         "contradictory 是同一语义范围内不能同时成立；单值约束不能被多值规则绕过。"
                         "不要仅凭对象字面不同判断兼容：同义表达、整体与部分、条件或时间范围不清仍需 equivalent/complementary/unknown。"
                         "不同时间或条件不直接等于矛盾；不清楚用 unknown。"
                         "intent 仅在原消息明确取代/取消某条旧陈述时用 replace/cancel，并给出目标 ID 和原文片段；"
                         "追溯更正用 correct；否则 assert。无法表达的否定或信息歧义用 uncertain=true。"
                         "retain 表示是否值得长期保留；不输出写入动作、置信度、事实时间或额外解释字段。"),
            payload={"source_text": episode.source_text, "candidate": candidate.model_dump(mode="json"),
                     "memories": [fact.model_dump(mode="json") for fact in memories],
                     "predicate_cardinality": {
                         "single_valued": sorted(self.policy_config.single_valued_predicates),
                         "multi_valued": sorted(self.policy_config.multi_valued_predicates),
                     }},
            output_type=AnalysisOutput, validate=validate,
        )
        info = self.generator.backend.info
        analysis = SemanticAnalysis.model_validate(result.value.model_dump() | {
            "model_version": info.model_id + "@" + (info.revision or "unverified"),
        })
        return analysis, result.attempts
