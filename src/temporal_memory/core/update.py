"""Deterministic, conservative update proposals over open extracted assertions."""
from hashlib import sha256
import re

from temporal_memory.core.application import CommitBatch, MemorySnapshot
from temporal_memory.core.domain import (
    Assertion, Condition, Entity, EntityRef, LiteralValue, MemoryVersion, Relation, SourceMessage,
    SourceQuote, TimeInfo,
)
from temporal_memory.core.extraction import Comparison, DraftAssertion, IdentityResolution
from temporal_memory.core.temporal import draft_time
from temporal_memory.core.vocabulary import canonical_relation, relation_family


def stable_id(prefix, session_id, value):
    return prefix + "_" + sha256((session_id + "\n" + value).encode()).hexdigest()[:24]


def exact_quote(source: SourceMessage, text: str) -> SourceQuote:
    start = source.text.find(text)
    if start < 0:
        raise ValueError("evidence_not_found_in_source")
    return SourceQuote(source_id=source.source_id, start=start, end=start + len(text), text=text)


class OpenMemoryBuilder:
    def __init__(self, *, single_relations=()):
        self.single_relations = frozenset(single_relations)

    def build(self, source, draft, *, call_id=None, identity=None):
        identity = identity or IdentityResolution(links=())
        links = {link.key: link.target_id for link in identity.links}
        relation_name = canonical_relation(draft.relation)
        subject_id = links.get("subject:" + draft.subject.name) or stable_id("entity", source.session_id, draft.subject.name)
        relation_id = links.get("relation:" + draft.relation) or links.get("relation:" + relation_name) or stable_id("relation", source.session_id, relation_name)
        object_id = links.get("object:" + draft.object.value)
        entities = [Entity(entity_id=subject_id, session_id=source.session_id, name=draft.subject.name,
                            known_at=source.known_at, kind=draft.subject.entity_type)]
        if draft.object.kind == "entity":
            object_id = object_id or stable_id("entity", source.session_id, draft.object.value)
            entities.append(Entity(entity_id=object_id, session_id=source.session_id, name=draft.object.value,
                                   known_at=source.known_at, kind=draft.object.entity_type))
            obj = EntityRef(entity_id=object_id)
        else:
            obj = LiteralValue(value=draft.object.value, datatype=draft.object.datatype)
        relation = Relation(relation_id=relation_id, session_id=source.session_id, name=relation_name,
                            surface_name=draft.relation_surface or draft.relation,
                            family=draft.relation_family or relation_family(relation_name),
                            known_at=source.known_at,
                            # Vocabulary aliases do not grant exclusivity.  A
                            # relation becomes single-valued only when the
                            # application explicitly configures it.
                            cardinality="single" if relation_name in self.single_relations or draft.relation in self.single_relations
                            else "unknown")
        time = draft_time(draft, source)
        assertion = Assertion(assertion_id=stable_id("assertion", source.session_id, source.source_id + "\n" + draft.key),
            session_id=source.session_id, subject_id=subject_id, relation_id=relation_id, object=obj,
            modality=draft.modality, polarity=draft.polarity, condition=draft.condition, time=time,
            known_at=source.known_at, evidence=exact_quote(source, draft.evidence_text), uncertainty=draft.uncertainty,
            qualifiers=draft.qualifiers,
            model_call_id=call_id)
        return tuple(entities), relation, assertion


class UpdateProposer:
    """Turn model comparisons into append-only version proposals.

    The model may select a target, but only an explicit target and compatible
    relation/intent can produce a revision. Otherwise a separate memory or a
    clarification is proposed; no old assertion is edited or deleted.
    """
    def __init__(self, *, single_relations=()):
        self.single_relations = frozenset(single_relations)

    @staticmethod
    def _same_scope(a, b):
        return a.subject_id == b.subject_id and a.relation_id == b.relation_id and a.condition == b.condition

    def propose(self, snapshot: MemorySnapshot, assertion: Assertion, comparison: Comparison | None = None,
                *, entities=(), relation=None, idempotency_key, recorded_at):
        versions = {v.memory_id: v for v in snapshot.versions}
        by_id = {a.assertion_id: a for a in snapshot.assertions}
        by_id[assertion.assertion_id] = assertion
        target = by_id.get(comparison.target_memory_id) if comparison and comparison.target_memory_id else None
        if target is None and comparison and comparison.target_memory_id:
            target_version = versions.get(comparison.target_memory_id)
            if target_version:
                target = by_id.get(target_version.canonical_assertion_id)
        existing_relation = next((r for r in snapshot.relations if r.relation_id == assertion.relation_id), None)
        relation_single = assertion.relation_id in {r.relation_id for r in snapshot.relations if r.cardinality == "single"} or \
            (existing_relation is not None and existing_relation.cardinality == "single")
        if target and not self._same_scope(target, assertion):
            target = None
        old_version = next((v for v in versions.values() if target and target.assertion_id in v.assertion_ids), None)
        if comparison and comparison.relation == "equivalent" and target and old_version:
            memory_id = old_version.memory_id
            version = MemoryVersion(version_id=stable_id("version", snapshot.session_id, idempotency_key),
                memory_id=memory_id, session_id=snapshot.session_id, revision=old_version.revision + 1,
                previous_version_id=old_version.version_id, canonical_assertion_id=old_version.canonical_assertion_id,
                assertion_ids=old_version.assertion_ids + (assertion.assertion_id,), standing=old_version.standing,
                recorded_at=recorded_at, reason="语义等价，合并来源并保留每条断言")
            return CommitBatch(session_id=snapshot.session_id, idempotency_key=idempotency_key,
                expected_sequence=snapshot.sequence, entities=tuple(e for e in entities
                    if e.entity_id not in {x.entity_id for x in snapshot.entities}),
                relations=(relation,) if relation is not None and relation.relation_id not in {r.relation_id for r in snapshot.relations} else (),
                assertions=(assertion,), versions=(version,))
        if comparison and comparison.relation == "contradictory" and comparison.intent in {"correct", "change", "withdraw"} \
                and target and comparison.evidence_text:
            if old_version and relation_single:
                memory_id = old_version.memory_id
                version = MemoryVersion(version_id=stable_id("version", snapshot.session_id, idempotency_key),
                    memory_id=memory_id, session_id=snapshot.session_id, revision=old_version.revision + 1,
                    previous_version_id=old_version.version_id, canonical_assertion_id=assertion.assertion_id,
                    assertion_ids=old_version.assertion_ids + (assertion.assertion_id,), standing="recorded",
                    recorded_at=recorded_at, reason="明确目标和更正/状态变化依据，保留旧版本")
                return CommitBatch(session_id=snapshot.session_id, idempotency_key=idempotency_key,
                    expected_sequence=snapshot.sequence, entities=tuple(e for e in entities
                        if e.entity_id not in {x.entity_id for x in snapshot.entities}),
                    relations=(relation,) if relation is not None and relation.relation_id not in {r.relation_id for r in snapshot.relations} else (),
                    assertions=(assertion,), versions=(version,))
        if comparison and comparison.relation == "uncertain":
            standing = "needs_clarification"
            reason = "目标、关系或更正依据不明确，保留断言等待澄清"
        else:
            standing, reason = "recorded", "新增独立断言，保留原文来源"
        memory_id = stable_id("memory", snapshot.session_id, assertion.assertion_id)
        version = MemoryVersion(version_id=stable_id("version", snapshot.session_id, idempotency_key),
            memory_id=memory_id, session_id=snapshot.session_id, revision=1,
            canonical_assertion_id=assertion.assertion_id, assertion_ids=(assertion.assertion_id,),
            standing=standing, recorded_at=recorded_at, reason=reason)
        return CommitBatch(session_id=snapshot.session_id, idempotency_key=idempotency_key,
            expected_sequence=snapshot.sequence, entities=tuple(e for e in entities
                if e.entity_id not in {x.entity_id for x in snapshot.entities}),
            relations=(relation,) if relation is not None and relation.relation_id not in {r.relation_id for r in snapshot.relations} else (),
            assertions=(assertion,), versions=(version,))
