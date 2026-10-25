"""Snapshot-only query planning, retrieval and evidence-constrained answers.

This module deliberately does not call a model or mutate storage.  A future
natural-language adapter may propose ``QueryCommand`` hints, but every name,
edge, time qualification and citation is checked against the same snapshot.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from temporal_memory.core.application import (
    EvidenceBundle,
    EvidencePath,
    EvidenceStep,
    MemorySnapshot,
    QueryCommand,
    QueryResult,
)
from temporal_memory.core.domain import Assertion, Entity, EntityRef, LiteralValue, Text
from temporal_memory.core.temporal import latest_versions, qualify, select_state


class QueryDraft(QueryCommand):
    """A validated, editable interpretation of a user question."""

    parse_status: Literal["ready", "ambiguous", "unsupported"] = "ready"
    candidates: tuple[Text, ...] = ()


@dataclass(frozen=True)
class EvidenceBudget:
    max_facts: int = 3
    max_assertions: int = 3
    max_source_chars: int = 8000


@dataclass(frozen=True)
class _Edge:
    assertion: Assertion
    reversed: bool = False


class QueryParser:
    """Resolve exact names in a snapshot without inventing entities.

    The parser is intentionally conservative.  It can use explicit structured
    fields supplied by a UI, or locate exact known names in the question.  A
    model-backed parser can replace this class later through the same draft
    contract; it cannot bypass snapshot resolution.
    """

    def parse(self, command: QueryCommand, snapshot: MemorySnapshot) -> QueryDraft:
        if command.session_id != snapshot.session_id:
            raise ValueError("query_snapshot_session_mismatch")
        subjects = self._matches(command.subject, snapshot.entities, command.question)
        relations = self._matches(command.relation, snapshot.relations, command.question)
        objects = self._object_matches(command.object, snapshot, command.question)
        target = self._matches(command.target, snapshot.entities, command.question)
        candidates = tuple(dict.fromkeys(subjects[1] + relations[1] + objects[1] + target[1]))
        if subjects[0] == "ambiguous" or relations[0] == "ambiguous" or objects[0] == "ambiguous" or target[0] == "ambiguous":
            return QueryDraft(**command.model_dump(), parse_status="ambiguous", candidates=candidates)
        if command.subject is None and not subjects[1]:
            # First-person queries resolve only to an unambiguous conventional
            # entity already stored in this session; no new entity is created.
            own = [e for e in snapshot.entities if e.name in {"我", "me", "本人"}]
            if len(own) == 1 and any(token in command.question for token in ("我", "本人", "me")):
                subjects = ("ready", (own[0].name,))
            else:
                return QueryDraft(**command.model_dump(), parse_status="unsupported", candidates=candidates)
        if command.relation is None and not relations[1]:
            return QueryDraft(**command.model_dump(), parse_status="unsupported", candidates=candidates)
        if command.target is not None and not target[1]:
            return QueryDraft(**command.model_dump(), parse_status="unsupported", candidates=candidates)
        updates = {}
        if subjects[1]:
            updates["subject"] = subjects[1][0]
        if relations[1]:
            updates["relation"] = relations[1][0]
        if objects[1]:
            updates["object"] = objects[1][0]
        if target[1]:
            updates["target"] = target[1][0]
        values = command.model_dump()
        values.update(updates)
        values.update(parse_status="ready", candidates=candidates)
        return QueryDraft(**values)

    @staticmethod
    def _matches(explicit, records, question, *, allow_literal=False):
        if explicit is not None:
            matches = [r for r in records if r.name == explicit]
            return ("ready", (explicit,)) if len(matches) == 1 else ("unsupported", ())
        values = []
        for record in records:
            names = (record.name, *getattr(record, "aliases", ()))
            if any(name in question for name in names):
                values.append(record.name)
        values = tuple(dict.fromkeys(values))
        if len(values) == 1:
            return "ready", values
        if len(values) > 1:
            # An exact query containing multiple entities is not silently
            # reduced to the first one. The UI must clarify the scope.
            return "ambiguous", values
        return "unsupported", ()

    @staticmethod
    def _object_matches(explicit, snapshot, question):
        names = [e.name for e in snapshot.entities]
        for assertion in snapshot.assertions:
            if isinstance(assertion.object, LiteralValue):
                names.append(assertion.object.value)
        names = tuple(dict.fromkeys(names))
        if explicit is not None:
            return ("ready", (explicit,)) if explicit in names else ("unsupported", ())
        values = tuple(name for name in names if name in question)
        values = tuple(dict.fromkeys(values))
        if len(values) == 1:
            return "ready", values
        if len(values) > 1:
            return "ambiguous", values
        return "unsupported", ()


class SnapshotQueryEngine:
    """Execute direct state and bounded 1–2 hop evidence queries."""

    def __init__(self, *, budget: EvidenceBudget | None = None):
        self.budget = budget or EvidenceBudget()
        self.parser = QueryParser()

    def execute(self, command: QueryCommand, snapshot: MemorySnapshot) -> QueryResult:
        draft = self.parser.parse(command, snapshot)
        empty = EvidenceBundle(session_id=snapshot.session_id, known_as_of=snapshot.known_as_of)
        if draft.parse_status == "ambiguous":
            return QueryResult(status="needs_clarification", evidence=empty,
                               clarification="请明确主体、关系或对象范围。", gaps=("ambiguous_query",))
        if draft.parse_status == "unsupported" or draft.subject is None or draft.relation is None:
            return QueryResult(status="unsupported", evidence=empty,
                               gaps=("query_scope_not_resolved",))
        subject = self._entity(snapshot, draft.subject)
        relation = self._relation(snapshot, draft.relation)
        if subject is None or relation is None:
            return QueryResult(status="unsupported", evidence=empty,
                               gaps=("unknown_entity_or_relation",))
        direct = self._direct(snapshot, draft, subject.entity_id, relation.relation_id)
        if draft.target is not None:
            target = self._entity(snapshot, draft.target)
            if target is None:
                return QueryResult(status="unsupported", evidence=empty, gaps=("unknown_target",))
            paths = self._paths(snapshot, draft, subject.entity_id, target.entity_id)
            if not paths:
                # A direct contradiction/unknown result is still useful to
                # report; otherwise try bounded graph traversal.
                if direct is not None and direct.status != "unsupported":
                    return direct
                return QueryResult(status="insufficient_evidence", evidence=empty,
                                   gaps=("no_supported_path",))
            return self._path_result(snapshot, paths)
        return direct or QueryResult(status="insufficient_evidence", evidence=empty,
                                     gaps=("no_matching_assertion",))

    def _direct(self, snapshot, draft, subject_id, relation_id):
        state = select_state(snapshot, subject_id, relation_id, mode=draft.mode,
                             valid_on=draft.valid_on, condition=None,
                             satisfied_conditions=draft.satisfied_conditions)
        by_id = {a.assertion_id: a for a in snapshot.assertions}
        ids = list(state.assertion_ids)
        if draft.object is not None:
            ids = [i for i in ids if self._value_name(snapshot, by_id[i]) == draft.object]
        assertions = tuple(by_id[i] for i in ids if i in by_id)
        if not assertions:
            return None
        bundle, overflow = self._bundle(snapshot, assertions, ())
        if state.status == "conflicting":
            return QueryResult(status="conflicting", evidence=bundle,
                               citation_ids=tuple(a.assertion_id for a in assertions),
                               gaps=("contradictory_state",) + (("evidence_budget_exceeded",) if overflow else ()))
        if state.status == "unknown":
            return QueryResult(status="insufficient_evidence", evidence=bundle,
                               citation_ids=tuple(a.assertion_id for a in assertions),
                               gaps=("no_sufficient_evidence",) + (("evidence_budget_exceeded",) if overflow else ()))
        if overflow:
            return QueryResult(status="insufficient_evidence", evidence=bundle,
                               gaps=("evidence_budget_exceeded",))
        positives = tuple(a for a in assertions if a.polarity == "affirmed")
        negatives = tuple(a for a in assertions if a.polarity == "negated")
        if not positives and not negatives:
            return QueryResult(status="insufficient_evidence", evidence=bundle,
                               citation_ids=tuple(a.assertion_id for a in assertions),
                               gaps=("polarity_or_semantics_uncertain",))
        values = tuple(dict.fromkeys(self._value_name(snapshot, a) for a in (positives or negatives)))
        prefix = "not " if negatives and not positives else ""
        answer = prefix + ", ".join(values)
        return QueryResult(status="answered", answer=answer, evidence=bundle,
                           citation_ids=tuple(a.assertion_id for a in assertions))

    def _paths(self, snapshot, draft, start, target):
        edges = self._edges(snapshot, draft)
        paths = []
        for edge in edges:
            a = edge.assertion
            if a.subject_id == start and isinstance(a.object, EntityRef) and a.object.entity_id == target:
                paths.append((edge,))
            elif a.subject_id == target and isinstance(a.object, EntityRef) and a.object.entity_id == start:
                paths.append((_Edge(a, True),))
        if draft.max_hops < 2:
            return tuple(paths[: self.budget.max_facts])
        first = [e for e in edges if e.assertion.subject_id == start or
                 (isinstance(e.assertion.object, EntityRef) and e.assertion.object.entity_id == start)]
        for first_edge in first:
            a = first_edge.assertion
            middle = a.object.entity_id if a.subject_id == start and isinstance(a.object, EntityRef) else a.subject_id
            first_step = first_edge if a.subject_id == start else _Edge(a, True)
            for second in edges:
                b = second.assertion
                if b.subject_id == middle and isinstance(b.object, EntityRef) and b.object.entity_id == target:
                    paths.append((first_step, second))
                elif b.subject_id == target and isinstance(b.object, EntityRef) and b.object.entity_id == middle:
                    paths.append((first_step, _Edge(b, True)))
        unique = {}
        for path in paths:
            key = tuple((e.assertion.assertion_id, e.reversed) for e in path)
            unique[key] = path
        return tuple(unique.values())[: self.budget.max_facts]

    def _path_result(self, snapshot, paths):
        chosen = tuple(paths[: self.budget.max_facts])
        assertions = tuple(dict.fromkeys(e.assertion for path in chosen for e in path))
        bundle, overflow = self._bundle(snapshot, assertions,
                                        tuple(EvidencePath(steps=tuple(EvidenceStep(assertion_id=e.assertion.assertion_id,
                                                                                     reversed=e.reversed) for e in path))
                                              for path in chosen))
        if overflow:
            return QueryResult(status="insufficient_evidence", evidence=bundle,
                               gaps=("evidence_budget_exceeded",))
        citations = tuple(a.assertion_id for a in assertions)
        return QueryResult(status="answered", answer="evidence path found", evidence=bundle,
                           citation_ids=citations)

    def _edges(self, snapshot, draft):
        edges = []
        by_rel = {r.relation_id: r for r in snapshot.relations}
        for version in latest_versions(snapshot):
            canonical = next((a for a in snapshot.assertions if a.assertion_id == version.canonical_assertion_id), None)
            if canonical is None or version.standing != "recorded":
                continue
            for assertion in snapshot.assertions:
                if assertion.assertion_id not in version.assertion_ids:
                    continue
                if (assertion.object != canonical.object or assertion.modality != canonical.modality or
                        assertion.polarity != canonical.polarity or assertion.condition != canonical.condition):
                    continue
                if assertion.polarity != "affirmed":
                    continue
                q = qualify(assertion, mode=draft.mode, reference_at=snapshot.known_as_of,
                            valid_on=draft.valid_on, satisfied_conditions=draft.satisfied_conditions)
                if q.status == "supported" and isinstance(assertion.object, EntityRef):
                    edges.append(_Edge(assertion))
        return tuple(edges)

    def _bundle(self, snapshot, assertions, paths):
        selected = tuple(dict.fromkeys(assertions))
        overflow = len(selected) > self.budget.max_assertions
        selected = selected[: self.budget.max_assertions]
        sources_by_id = {s.source_id: s for s in snapshot.sources}
        source_ids = tuple(dict.fromkeys(a.evidence.source_id for a in selected))
        sources_list = []
        chars = 0
        accepted_source_ids = set()
        for source_id in source_ids:
            source = sources_by_id.get(source_id)
            if source is None:
                overflow = True
                continue
            if chars + len(source.text) > self.budget.max_source_chars:
                overflow = True
                continue
            sources_list.append(source)
            accepted_source_ids.add(source_id)
            chars += len(source.text)
        sources = tuple(sources_list)
        if len(accepted_source_ids) != len(source_ids):
            selected = tuple(a for a in selected if a.evidence.source_id in accepted_source_ids)
        allowed = {a.assertion_id for a in selected}
        paths = tuple(p for p in paths if all(s.assertion_id in allowed for s in p.steps))
        bundle = EvidenceBundle(session_id=snapshot.session_id, known_as_of=snapshot.known_as_of,
                                sources=sources, assertions=selected, paths=paths)
        return bundle, overflow

    @staticmethod
    def _entity(snapshot, name):
        matches = [e for e in snapshot.entities if e.name == name or name in e.aliases]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _relation(snapshot, name):
        matches = [r for r in snapshot.relations if r.name == name]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _value_name(snapshot, assertion):
        if isinstance(assertion.object, LiteralValue):
            return assertion.object.value
        entity = next((e for e in snapshot.entities if e.entity_id == assertion.object.entity_id), None)
        return entity.name if entity else assertion.object.entity_id
