"""Opt-in assertion-v3. Core grounding is strict; optional claims fail locally.

Formatting resolution only uses the supplied entity registry and an exact
source match. It never edits a stored model response or repairs free text.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Literal

from pydantic import Field, JsonValue, ValidationError

from temporal_memory.contracts.assertions import CURRENT_CUE, NEGATION, ONLY_ONCE
from temporal_memory.contracts.layered import (
    DatedTransition, LayeredAssertionRecord, Resolution, validate_layered_grounding,
)
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.extraction.assertions import AssertionExtractor, ScopedMemory, ScopedCandidate
from temporal_memory.extraction.durable import DurableMemoryPipeline
from temporal_memory.extraction.llm import ExtractedEpisode, make_candidate
from temporal_memory.extraction.structured import OutputRejected, digest
from temporal_memory.temporal.dates import resolve_date_expression


class LayeredMemory(ScopedMemory):
    transition: DatedTransition | None


class WireOutput(StrictRecord):
    memories: tuple[LayeredMemory, ...] = Field(max_length=8)


class LocalMemory(ScopedMemory):
    # Only auxiliary fields are untrusted JSON at this boundary. Base assertion
    # fields retain the exact strict contract; the wire schema remains typed.
    current_observation: JsonValue = False
    observation_evidence: JsonValue = None
    transition: JsonValue = None


class LocalOutput(StrictRecord):
    memories: tuple[JsonValue, ...] = Field(max_length=8)


@dataclass(frozen=True)
class LayeredCandidate(ScopedCandidate):
    original: dict
    issues: tuple[str, ...]
    resolutions: tuple[Resolution, ...]
    observation_origin: str
    transition_origin: str
    index: int


def entity_registry(source, configured):
    # Per-message scope; no old/future messages, annotations or gold are read.
    quoted = re.findall(r'[“「《]([^”」》\n]{1,80})[”」》]', source)
    names = tuple(dict.fromkeys((*configured, *quoted)))
    return {"user" if name == "user" else "entity_" + digest(name)[:16]: name for name in names}


def resolve_name(value, registry, field, notes):
    if value in registry:
        resolved = registry[value]
        if value != resolved:
            notes.append(Resolution(field=field, original=value, resolved=resolved, rule="entity-id-v1"))
        return resolved
    names = set(registry.values())
    if value in names:
        return value
    # Only an unambiguous known entity's whitespace formatting is tolerated.
    key = re.sub(r"\s", "", value)
    matches = [name for name in names if re.sub(r"\s", "", name) == key]
    if len(matches) != 1:
        raise OutputRejected("unresolved_or_ambiguous_entity", field_path=field)
    resolved = matches[0]
    notes.append(Resolution(field=field, original=value, resolved=resolved, rule="unique-entity-format-v1"))
    return resolved


def resolve_object_or_keep(value, registry, field, notes):
    """Resolve a known entity, while retaining a new source-grounded object.

    Entity relations can introduce a name for the first time.  That is a
    normal extraction result, not an identity error.  Ambiguous formatting of
    an existing name still raises, and the later source-grounding check still
    rejects values absent from the quoted message.
    """
    try:
        return resolve_name(value, registry, field, notes)
    except OutputRejected:
        names = set(registry.values())
        key = re.sub(r"\s", "", value)
        if any(re.sub(r"\s", "", name) == key for name in names):
            raise
        return value


def resolve_entity_quote(value, source, resolutions, field):
    if value in source:
        return value
    candidate = value
    for item in resolutions:
        if item.rule == "unique-entity-format-v1":
            candidate = candidate.replace(item.original, item.resolved)
    if candidate != value and candidate in source:
        resolutions.append(Resolution(field=field, original=value, resolved=candidate,
                                      rule="unique-entity-format-v1"))
        return candidate
    # Models sometimes insert spaces around Latin text or quoted names while
    # preserving every non-whitespace code point. Resolve only that narrow
    # formatting difference and retain the exact source slice downstream.
    compact = re.sub(r"\s+", "", candidate)
    if compact:
        pattern = r"\s*" + r"\s*".join(re.escape(char) for char in compact) + r"\s*"
        matches = list(re.finditer(pattern, source))
        if len(matches) == 1:
            resolved = matches[0].group(0)
            resolutions.append(Resolution(field=field, original=value, resolved=resolved,
                                          rule="source-whitespace-v1"))
            return resolved
    return value  # The unchanged strict base validator will reject it.


def observation_supported(memory):
    text = memory.evidence_text
    direct = any(memory.object in clause and CURRENT_CUE.search(clause) and "我" in clause
                 and re.search(r"是|住|居住|办公|作为|仍以", clause)
                 for clause in re.split(r"[，,。；\n]", text))
    interval = (re.match(r"^(?:从|自)[^，,。；\n]{1,45}(?:到今天|至今|到现在)[，,]我", text)
                and memory.object in text and re.search(r"一直|仍|是", text))
    return (bool(direct or interval) and memory.subject == "user" and memory.modality in {"current_fact", "historical_fact"}
            and memory.polarity == "affirmed" and memory.condition_scope == "unconditional"
            and not memory.condition and not set(memory.uncertainty_dimensions) & {"content", "condition", "modality"}
            and (not memory.uncertain or set(memory.uncertainty_dimensions) == {"time"})
            and not re.search(r"如果|假如|可能|也许|计划|打算|听说|说过|他说|她说|[“「\"]", text)
            and not NEGATION.search(text))


def grounded_transition(source, memory, value):
    """A narrow, auditable bridge for old replies, not a general time parser.

    Identity/action must already be literal. Date comes from a validated exact
    base time. Uniqueness and coverage are separate original source clauses.
    """
    if not isinstance(value, dict):
        return None
    required = ("previous_object", "new_object", "change_expression", "evidence_text")
    if any(not isinstance(value.get(k), str) or not value[k] for k in required):
        return None
    evidence = value["evidence_text"]
    if (evidence not in source.source_text or value["new_object"] != memory.object
            or value["new_object"] == value["previous_object"]
            or any(value[k] not in evidence for k in required[:3])
            or not re.search(r"搬|迁|变|调整|切换|更换", value["change_expression"])
            or re.search(r"可能|大概|约在|左右|如果|计划|打算|没有|不是", evidence)):
        return None
    expression = memory.start_expression
    parsed = resolve_date_expression(expression, recorded_at=source.recorded_at) if expression else None
    if not parsed or parsed.earliest != parsed.latest or parsed.latest > source.recorded_at.date() or expression not in evidence:
        return None
    single = start = end = constraint = None
    # Scope is a constraint, never a synthesized fact start (e.g. February 1).
    scopes = []
    for match in re.finditer(r"从(?P<start>[^，。；\n]{1,24}?)到(?P<end>现在|今天|目前|至今)(?P<tail>[^。；\n]{0,40})", source.source_text):
        text = match.group(0)
        event_end = source.source_text.index(evidence) + len(evidence)
        adjacent = match.start() >= event_end and re.fullmatch(r"[，,；;\s]*", source.source_text[event_end:match.start()])
        if adjacent and ONLY_ONCE.search(text) and not NEGATION.search(text) and re.search(r"搬|迁|变|调整|切换|更换", text):
            scopes.append(match)
    if len(scopes) == 1:
        match = scopes[0]
        constraint = single = match.group(0)
        start, end = match.group("start"), match.group("end")
    return DatedTransition(previous_object=value["previous_object"], new_object=value["new_object"],
        change_expression=value["change_expression"], evidence_text=evidence,
        event_date_expression=expression, single_change_evidence=single,
        scope_start_expression=start, scope_end_expression=end, constraint_evidence=constraint)


class LayeredExtractor(AssertionExtractor):
    def __init__(self, *args, entity_object_predicates=(), object_kinds=None, open_relations=False, **kwargs):
        kwargs["open_relations"] = open_relations
        super().__init__(*args, **kwargs)
        self.entity_object_predicates = frozenset(entity_object_predicates)
        self.object_kinds = dict(object_kinds or {})

    def _candidate(self, source, raw, index, registry):
        original = raw.model_dump(mode="json", exclude_unset=True)
        values, resolutions, issues = raw.model_dump(mode="json"), [], []
        issues.extend("missing_auxiliary:" + key for key in
                      ("current_observation", "observation_evidence", "transition") if key not in original)
        values["subject"] = resolve_name(raw.subject, registry, "subject", resolutions)
        if raw.predicate in self.entity_object_predicates:
            resolution_count = len(resolutions)
            values["object"] = resolve_object_or_keep(raw.object, registry, "object", resolutions)
            if len(resolutions) == resolution_count and raw.object not in registry.values():
                issues.append("new_entity_object")
        values["evidence_text"] = resolve_entity_quote(raw.evidence_text, source.source_text, resolutions, "evidence_text")
        # New names need the same source-backed formatting resolution as quotes.
        # Match within the verified quote, never infer identity from similarity.
        if values["evidence_text"] in source.source_text:
            values["object"] = resolve_entity_quote(values["object"], values["evidence_text"], resolutions, "object")
        if self.object_kinds.get(raw.predicate) == "place" and re.fullmatch(
                r"(?:[零〇一二两三四五六七八九十百千万\d]+|这[一1])(?:次|个|条|遍)", values["object"]):
            raise OutputRejected("object_kind_mismatch", field_path=f"memories.{index}.object")
        # Validate core fields using the old exact source/date/modality guards.
        values.update(current_observation=False, observation_evidence=None, transition=None)
        memory = LayeredMemory.model_validate_json(json.dumps(values, ensure_ascii=False))
        checker = AssertionExtractor(self.generator, self.predicates, subjects=tuple(registry.values()),
                                     open_relations=self.open_relations)
        try:
            checker.validate_output(source, WireOutput(memories=(memory,)))
        except OutputRejected as error:
            path = error.field_path
            if path and path.startswith("memories.0."):
                path = f"memories.{index}." + path[len("memories.0."):]
            raise OutputRejected(str(error), field_path=path) from None
        observation_origin = "none"
        if raw.current_observation is True and isinstance(raw.observation_evidence, str):
            quote = resolve_entity_quote(raw.observation_evidence, source.source_text, resolutions, "observation_evidence")
            if (quote in source.source_text and memory.object in quote and CURRENT_CUE.search(quote)
                    and observation_supported(memory)):
                memory = memory.model_copy(update={"current_observation": True, "observation_evidence": quote})
                observation_origin = "model"
            else:
                issues.append("observation_rejected")
        elif raw.current_observation is not False or raw.observation_evidence is not None:
            issues.append("observation_schema_or_flag_rejected")
        if not memory.current_observation and observation_supported(memory):
            memory = memory.model_copy(update={"current_observation": True, "observation_evidence": memory.evidence_text})
            observation_origin = "source-rule-v1"
        transition, transition_origin = None, "none"
        if raw.transition is not None:
            try:
                transition = DatedTransition.model_validate_json(json.dumps(raw.transition, ensure_ascii=False))
                probe = self._record(source, memory.model_copy(update={"transition": transition}), original, (), (),
                                     observation_origin, "model", index, max(source.created_at, source.recorded_at))
                validate_layered_grounding(probe, source.source_text)
                transition_origin = "model"
            except (ValueError, ValidationError):
                issues.append("transition_rejected")
                transition = grounded_transition(source, memory, raw.transition)
                if transition is not None:
                    transition_origin = "source-rule-v1"
        memory = memory.model_copy(update={"transition": transition})
        record = self._record(source, memory, original, tuple(issues), tuple(resolutions),
                              observation_origin, transition_origin, index, max(source.created_at, source.recorded_at))
        validate_layered_grounding(record, source.source_text)
        base = make_candidate(source, memory, index)
        return LayeredCandidate(base.fact, base.evidence, base.uncertain, memory, original, tuple(issues),
                                tuple(resolutions), observation_origin, transition_origin, index)

    @staticmethod
    def _record(source, memory, original, issues, resolutions, obs_origin, transition_origin, index, known_at):
        base = make_candidate(source, memory, index)
        time_only = set(memory.uncertainty_dimensions) == {"time"}
        return LayeredAssertionRecord(
            assertion_id="assertion_" + digest("v3\n" + source.user_id + "\n" + source.episode_id + "\n" + str(index)
                + "\n" + json.dumps(original, ensure_ascii=False, sort_keys=True)),
            episode_id=source.episode_id, user_id=source.user_id, known_at=known_at,
            memory=base.fact, evidence=base.evidence,
            content_status="ambiguous" if ((memory.uncertain and not time_only)
                or set(memory.uncertainty_dimensions) & {"content", "modality"}) else "explicit",
            model_uncertain=memory.uncertain, polarity=memory.polarity, condition_scope=memory.condition_scope,
            uncertainty_dimensions=memory.uncertainty_dimensions, current_observation=memory.current_observation,
            observation_evidence=memory.observation_evidence, transition=memory.transition,
            raw_memory=original, validation_issues=issues, resolutions=resolutions,
            observation_origin=obs_origin, observation_time=source.recorded_at if memory.current_observation else None,
            transition_origin=transition_origin)

    def extract(self, episode):
        registry = entity_registry(episode.source_text, self.subjects)
        wire = WireOutput.model_json_schema()
        wire["$defs"]["LayeredMemory"]["properties"]["subject"]["enum"] = list(registry)
        if not self.open_relations:
            wire["$defs"]["LayeredMemory"]["properties"]["predicate"]["enum"] = list(self.predicates)
        candidates = []

        def validate(output):
            accepted, rejected = [], []
            first_error = None
            for index, item in enumerate(output.memories):
                try:
                    # Strict base validation occurs per item, before grounding.
                    # One invalid item cannot erase a different valid assertion.
                    raw = LocalMemory.model_validate_json(json.dumps(item, ensure_ascii=False))
                    accepted.append(self._candidate(episode, raw, index, registry))
                except ValidationError as error:
                    first_error = first_error or OutputRejected("base_schema_validation_failed", field_path=f"memories.{index}")
                    rejected.append({"index": index, "code": "base_schema_validation_failed",
                        "field": f"memories.{index}", "schema_errors": [
                            {"location": list(e["loc"]), "type": e["type"]}
                            for e in error.errors(include_url=False, include_context=False, include_input=False)]})
                except OutputRejected as error:
                    first_error = first_error or error
                    rejected.append({"index": index, "code": str(error), "field": error.field_path})
            if first_error and not accepted:
                raise first_error
            candidates[:] = accepted
            return {"rejected_items": rejected, "accepted_items": len(accepted)}

        predicate_instruction = ("subject 选择 entities 的 ID，不重新拼写名称；predicate 优先选择给定键，也可在原文明确支持时提出新的关系名。实体对象可选择实体 ID。"
            if self.open_relations else
            "subject 选择 entities 的 ID，不重新拼写名称；predicate 选择给定键。实体对象可选择实体 ID。")
        result = self.generator.run(task="extraction", prompt_version="extraction-zh-v5-layered",
            instruction=("逐条提取用户陈述。严格区分事实、计划、推测、否定、条件和时间，不输出数据库动作。"
                + predicate_instruction + (
                "关系选择必须独立于对象类型：普通‘喜欢/偏好/喜爱’使用 likes，‘喜欢吃/吃’使用 eats，"
                "只有原文明确提到编程语言、代码语言或开发语言时才使用 likes_language；不要因为对象是英文词、品牌或苹果就推断为编程语言。"
                "无法确定对象类型时保留 entity_type=null 或使用字面值，不要把关系名称改成带类型的关系。"
                "evidence_text 必须逐字复制连续原文，包含 object 的原文名称，不插入空格或用 ID 改写证据。"
                "日期逐字复制，记录时间不是事实起点；未知边界为 null，年份对象不是计划时间。"
                "已经发生与正在成立的状态是事实，只有明确意图才是计划；假设是 hypothesis。"
                "condition_scope 明确判断，未知条件不等同；polarity 分清肯定/否定。"
                "uncertainty_dimensions 分开 content/time/condition/modality，单独时间未知不等于内容含糊。"
                "current_observation 表示明确到今天/现在仍成立，历史起点不妨碍当前观察；observation_evidence 用原文。"
                "transition 可为 null。change_expression 是迁移动作原文；event_date_expression 必须是迁移日期原文，不能填动作。"
                "evidence_text 是同时包含前值、后值、动作和日期的原文。"
                "single_change_evidence 仅在明确只变化一次时填写，唯一主要城市不是唯一迁移。"
                "constraint_evidence 单独复制支持次数及范围的原文，可与事件证据分处不同子句；"
                "scope_start_expression/scope_end_expression 是该约束的原文范围，不编造月份的一号。"
                "附加字段无法确定就为 null，不能补充次数事实或把一次当成城市。")),
            payload={"episode": episode.model_dump(mode="json"), "entities": registry,
                     "predicates": self.predicates, "open_relations": self.open_relations,
                     "entity_object_predicates": sorted(self.entity_object_predicates),
                     "object_kinds": self.object_kinds},
            output_type=LocalOutput, wire_schema=wire, validate=validate)
        return ExtractedEpisode(tuple(candidates), result.attempts)


class LayeredMemoryPipeline(DurableMemoryPipeline):
    protocol_version = "assertion-memory-v3"

    def assertion_record(self, source, candidate, processed_at):
        # Identity and raw prediction stay stable; known_at is actual processing time.
        record = LayeredExtractor._record(source, candidate.raw, candidate.original, candidate.issues,
            candidate.resolutions, candidate.observation_origin, candidate.transition_origin, candidate.index, processed_at)
        return record
