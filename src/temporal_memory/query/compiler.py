"""Compile question intent into local queries. No HTTP, storage or model calls."""
from dataclasses import dataclass
from datetime import date, datetime
import re

from temporal_memory.core.vocabulary import canonical_relation
from temporal_memory.extraction.structured import OutputRejected
from temporal_memory.query.contracts import QueryBinding, QueryIntent, QuerySpec
from temporal_memory.temporal.dates import resolve_date_expression


class QueryClarification(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class QueryUnsupported(QueryClarification):
    """A local executor capability limit, never a model-authored refusal."""


def check_capability(intent):
    if intent.path_length is not None and intent.path_length.hops > 2:
        raise QueryUnsupported("path_length_not_supported", "当前支持最多两跳的关联查询；你明确要求的路径长度超出此范围。")


def check_quotes(intent: QueryIntent, question: str):
    """Validate source anchors once, at the interpretation boundary."""
    phrases = {name: getattr(intent, name) for name in
               ("subject", "target", "fact_time", "knowledge_time", "condition", "context")}
    phrases.update({f"relations.{i}.text": t.text for i, t in enumerate(intent.relations)})
    if intent.category:
        phrases["category.text"] = intent.category.text
    if intent.path_length:
        phrases["path_length.text"] = intent.path_length.text
    for field, text in phrases.items():
        if text is not None and (not text.strip() or text not in question):
            # Static error codes are safe to retain in traces and correction feedback.
            raise OutputRejected("query_constraint_not_in_question", field_path=field)


def normalize_intent(intent, question):
    """Recover unique source spans with whitespace changes only, before validation."""
    notes = {}
    def phrase(value, field):
        if value is None or value in question:
            return value
        compact = "".join(value.split())
        if not compact:
            return value
        matches = list(re.finditer(r"\s*".join(re.escape(c) for c in compact), question))
        if len(matches) != 1:
            return value
        resolved = matches[0].group()
        notes[field] = {"raw": value, "resolved": resolved, "rule": "source-whitespace-v1"}
        return resolved
    fields = {name: phrase(getattr(intent, name), name) for name in
              ("subject", "target", "fact_time", "knowledge_time", "condition", "context")}
    fields["relations"] = [term.model_copy(update={"text": phrase(term.text, f"relations.{i}.text")})
                           for i, term in enumerate(intent.relations)]
    for name in ("category", "path_length"):
        term = getattr(intent, name)
        if term is not None:
            fields[name] = term.model_copy(update={"text": phrase(term.text, f"{name}.text")})
    if fields["fact_time"] is not None and fields["condition"] == fields["fact_time"]:
        notes["condition"] = {"raw": intent.condition, "resolved": None, "rule": "date-is-temporal-scope"}
        fields["condition"] = None
    return intent.model_copy(update=fields), notes


@dataclass(frozen=True)
class QueryScope:
    known_as_of: datetime
    valid_on: date | None = None


def resolve_scope(intent, *, known_as_of, reference_at, valid_on=None):
    cutoff = known_as_of
    if intent.knowledge_time:
        try:
            timestamp = datetime.fromisoformat(intent.knowledge_time.replace("Z", "+00:00"))
        except ValueError:
            timestamp = None
        if timestamp is None or timestamp.utcoffset() is None:
            raise QueryClarification("knowledge_time_requires_instant",
                                     "请在获知截止设置中指定准确时间；仅有日期不能确定当天的截止时刻。")
        if timestamp > cutoff:
            raise QueryClarification("knowledge_time_exceeds_request", "问题中的获知截止晚于当前设置，请确认查询范围。")
        cutoff = timestamp
    if intent.fact_time:
        resolved = resolve_date_expression(intent.fact_time, recorded_at=reference_at)
        if resolved is None or resolved.earliest != resolved.latest:
            raise QueryClarification("fact_time_requires_day", "当前历史查询支持指定日期，请补充具体哪一天。")
        if valid_on is not None and valid_on != resolved.earliest:
            raise QueryClarification("fact_time_conflicts_with_settings", "问题中的事实日期与设置不同，请确认日期。")
        valid_on = resolved.earliest
    return QueryScope(cutoff, valid_on)


def _exact(value, choices):
    matches = [v for v in choices if v.casefold() == value.strip().casefold()]
    return matches[0] if len(matches) == 1 else None


def normalize_binding(binding, options, intent=None):
    """Resolve unique whitespace-only variants; never guess identity by similarity.

    Raw model output remains in the attempt. Ambiguous compact names are left
    untouched so normal vocabulary/identity validation still rejects them.
    """
    changes = {}
    if intent is not None and intent.target is None and binding.target is not None:
        # An answer candidate is not a user-supplied endpoint constraint.
        # Leave evidence selection intact; do not silently narrow to one answer.
        changes["target"] = None
    for field in ("subject", "target"):
        if field in changes:
            continue
        value = getattr(binding, field)
        if value is None or value in options["entities"]:
            continue
        key = "".join(value.split()).casefold()
        matches = [v for v in options["entities"] if "".join(v.split()).casefold() == key]
        if len(matches) == 1:
            changes[field] = matches[0]
    return binding.model_copy(update=changes)


def local_binding(intent, options):
    """Only existing exact names and shared aliases; unresolved meanings need binding."""
    subject = "user" if intent.subject is None else _exact(intent.subject, options["entities"])
    target = _exact(intent.target, options["entities"]) if intent.target else None
    predicates = []
    for term in intent.relations:
        meanings = {canonical_relation(v) for v in (term.text, term.meaning)}
        matches = [p for p in options["predicates"] if canonical_relation(p) in meanings]
        if not matches:
            return None
        predicates.extend(matches)
    category = _exact(intent.category.meaning, options["object_types"]) if intent.category else None
    if subject is None or (intent.target and target is None) or (intent.category and category is None):
        return None
    return QueryBinding(subject=subject, target=target, predicates=sorted(set(predicates)),
                        object_types=[category] if category else [])


def check_binding(binding, intent, options):
    selected = binding.relevant_assertion_ids
    if "candidates" in options:
        allowed = {c["assertion_id"] for c in options["candidates"]}
        if selected is None or not set(selected) <= allowed:
            raise OutputRejected("binding_invalid_evidence_selection")
        if not selected:
            return  # No match is an empty answer, not a malformed user question.
    if binding.clarification:
        return
    for phrase, entity in ((intent.subject, binding.subject), (intent.target, binding.target)):
        exact = _exact(phrase, options["entities"]) if phrase else None
        if exact is not None and entity != exact:
            raise OutputRejected("binding_changed_entity")
    if (binding.subject not in options["entities"] or
            (binding.target is not None and binding.target not in options["entities"]) or
            not set(binding.predicates) <= set(options["predicates"]) or
            not set(binding.object_types) <= set(options["object_types"])):
        raise OutputRejected("binding_outside_vocabulary")
    if (bool(intent.target) != bool(binding.target)
            or (selected is None and bool(intent.category) != bool(binding.object_types))
            or bool(intent.relations) != bool(binding.predicates)
            or (intent.subject is None and binding.subject != "user")):
        raise OutputRejected("binding_changed_intent")


def compile_query(intent, binding, scope, policy, *, satisfied_conditions=()):
    check_capability(intent)
    semantic_selection = binding.relevant_assertion_ids is not None
    if binding.relevant_assertion_ids == []:
        # Empty selection never executes model-invented entities or predicates.
        return QuerySpec(kind="recall", subject=intent.subject or "user",
                         known_as_of=scope.known_as_of, valid_on=scope.valid_on,
                         mode="strict_history" if scope.valid_on else "latest_known")
    elif intent.operation == "association":
        if not semantic_selection and (intent.category or intent.condition or intent.modalities):
            raise QueryClarification("association_filter_not_supported",
                                     "当前关联查询暂不支持类别、模态或指定条件筛选，请明确关联目标。")
        if not binding.target and not binding.predicates:
            raise QueryClarification("association_scope_missing", "请说明关联目标或关系。")
        kind = "graph"
    else:
        # State selection is a business capability, never a model-selected engine.
        single = (len(binding.predicates) == 1 and binding.predicates[0] in policy.single_valued_predicates)
        # Factual modality is the state engine's scope, not a reason to bypass it.
        nonfactual = set(intent.modalities) - {"current_fact", "historical_fact"}
        filters = (intent.context or nonfactual if semantic_selection else binding.object_types or nonfactual)
        kind = "state" if single and not (binding.target or filters) else "recall"
    return QuerySpec(kind=kind, subject=binding.subject, target=binding.target,
        predicate=binding.predicates[0] if kind == "state" else None,
        predicates=binding.predicates if kind != "state" else [],
        object_types=[] if semantic_selection else binding.object_types,
        modalities=[] if semantic_selection or kind != "recall" else list(dict.fromkeys(intent.modalities)),
        mode="strict_history" if scope.valid_on else "latest_known",
        valid_on=scope.valid_on, known_as_of=scope.known_as_of,
        condition=intent.condition if kind == "state" else None,
        condition_filter=intent.condition if kind == "recall" and not semantic_selection else None,
        max_hops=intent.path_length.hops if intent.path_length else 2,
        satisfied_conditions=list(satisfied_conditions))
