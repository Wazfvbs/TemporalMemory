"""Batch 2: open extraction, conservative updates, and independent SQLite storage."""
from datetime import datetime, timedelta, timezone
import json
import pytest
from temporal_memory.adapters.core_sqlite import SQLiteRepository
from temporal_memory.core.domain import LiteralValue, SourceMessage, TimeInfo
from temporal_memory.core.extraction import Comparison, Extraction, OpenExtractor, StructuredCalls
from temporal_memory.core.ports import ConcurrentWriteError, IdempotencyConflict, ModelFailure, ModelReply
from temporal_memory.core.temporal import qualify
from temporal_memory.core.update import OpenMemoryBuilder, UpdateProposer

NOW = datetime(2026, 10, 25, 12, tzinfo=timezone.utc)

class FixtureModel:
    def __init__(self, payloads, failures=()):
        self.payloads, self.failures, self.requests = list(payloads), list(failures), []
    def generate(self, request):
        self.requests.append(request)
        if self.failures:
            raise self.failures.pop(0)
        return ModelReply(content=json.dumps(self.payloads.pop(0)), model_id="fixture-v2",
                          finish_reason="stop", output_tokens=20, elapsed_ms=1.0)

def source(text="I like apple.", source_id="s1", at=NOW):
    return SourceMessage(source_id=source_id, session_id="u1", text=text, message_at=at, known_at=at)

def extraction_payload(text="I like apple."):
    return {"assertions": [{"key": "a", "subject": {"name": "me", "entity_type": "person"},
        "relation": "likes", "object": {"value": "apple", "kind": "literal", "datatype": "unknown"},
        "modality": "preference", "polarity": "affirmed", "condition": {"status": "unconditional"},
        "evidence_text": text, "intent": "assert"}]}

def parse(payload):
    return Extraction.model_validate_json(json.dumps(payload))

def calls(repo, model, src):
    return StructuredCalls(model, repo, src, lambda: NOW, max_tokens=500, wait=lambda _: None)

def test_open_extraction_does_not_force_apple_into_language_relation(tmp_path):
    repo = SQLiteRepository(tmp_path / "v2.sqlite3", clock=lambda: NOW + timedelta(days=1)); src = source(); repo.save_source(src)
    model = FixtureModel([extraction_payload()])
    extracted, call_id = calls(repo, model, src).run("extract", "fixture", {"text": src.text}, Extraction)
    entities, relation, assertion = OpenMemoryBuilder().build(src, extracted.assertions[0], call_id=call_id)
    assert relation.name == "likes" and relation.cardinality == "unknown"
    assert assertion.object.kind == "literal" and assertion.object.value == "apple"
    assert assertion.relation_id == relation.relation_id and len(entities) == 1 and len(repo.calls("s1")) == 1

def test_extraction_retry_is_bounded_and_records_each_attempt(tmp_path):
    repo = SQLiteRepository(tmp_path / "v2.sqlite3", clock=lambda: NOW); src = source(); repo.save_source(src)
    model = FixtureModel([extraction_payload()], failures=(ModelFailure("http_503", retryable=True),))
    extracted, _ = calls(repo, model, src).run("extract", "fixture", {"text": src.text}, Extraction)
    assert len(extracted.assertions) == 1 and len(model.requests) == 2
    assert [c.status for c in repo.calls("s1")] == ["http_503", "valid"]

def test_schema_retry_changes_only_diagnostic_instruction(tmp_path):
    repo = SQLiteRepository(tmp_path / "v2.sqlite3", clock=lambda: NOW); src = source(); repo.save_source(src)
    model = FixtureModel([{"bad": []}, extraction_payload()])
    extracted, _ = calls(repo, model, src).run("extract", "fixture", {"text": src.text}, Extraction)
    assert extracted.assertions and len(model.requests) == 2
    assert model.requests[0].input_json == model.requests[1].input_json and "JSON Schema" in model.requests[1].instruction

def test_bad_source_quote_is_rejected_without_storage_fallback(tmp_path):
    repo = SQLiteRepository(tmp_path / "v2.sqlite3", clock=lambda: NOW); src = source(); repo.save_source(src)
    model = FixtureModel([extraction_payload("I like banana.")])
    extracted, _ = calls(repo, model, src).run("extract", "fixture", {"text": src.text}, Extraction)
    with pytest.raises(ValueError, match="evidence_not_found"):
        OpenMemoryBuilder().build(src, extracted.assertions[0])
    assert len(repo.calls("s1")) == 1

def test_open_extractor_uses_open_relation_prompt_and_returns_call_id(tmp_path):
    repo = SQLiteRepository(tmp_path / "v2.sqlite3", clock=lambda: NOW); src = source(); repo.save_source(src)
    model = FixtureModel([extraction_payload()]); extractor = OpenExtractor(calls(repo, model, src))
    result, call_id = extractor.extract(src)
    assert result.assertions[0].relation == "likes" and call_id.startswith("call_")
    assert "不存在固定关系清单" in model.requests[0].instruction and "开放" in model.requests[0].instruction

def test_duplicate_model_keys_are_rejected_before_memory_building():
    payload = extraction_payload()
    payload["assertions"].append(dict(payload["assertions"][0]))
    with pytest.raises(ValueError, match="duplicate_extraction_keys"):
        parse(payload)

def test_sqlite_commit_is_append_only_idempotent_and_rejects_stale(tmp_path):
    repo = SQLiteRepository(tmp_path / "v2.sqlite3", clock=lambda: NOW); src = source(); repo.save_source(src)
    d = parse(extraction_payload()).assertions[0]
    entities, relation, assertion = OpenMemoryBuilder().build(src, d)
    proposal = UpdateProposer().propose(repo.snapshot("u1", NOW), assertion, entities=entities, relation=relation,
        idempotency_key="k1", recorded_at=NOW)
    assert repo.commit(proposal) == repo.commit(proposal) and repo.snapshot("u1", NOW).sequence == 1
    with pytest.raises(IdempotencyConflict):
        repo.commit(proposal.model_copy(update={"idempotency_key": "k1", "expected_sequence": 1}))
    with pytest.raises(ConcurrentWriteError):
        repo.commit(proposal.model_copy(update={"idempotency_key": "k2"}))

def test_equivalent_assertion_merges_source_without_editing_old_assertion(tmp_path):
    repo = SQLiteRepository(tmp_path / "v2.sqlite3", clock=lambda: NOW); first_source = source(at=NOW - timedelta(seconds=2)); repo.save_source(first_source)
    first = OpenMemoryBuilder().build(first_source, parse(extraction_payload()).assertions[0])
    p1 = UpdateProposer().propose(repo.snapshot("u1", NOW), first[2], entities=first[0], relation=first[1], idempotency_key="k1", recorded_at=NOW); repo.commit(p1)
    second_source = source("I still like apple.", "s2", NOW - timedelta(seconds=1)); repo.save_source(second_source)
    second = OpenMemoryBuilder().build(second_source, parse(extraction_payload("I still like apple.")).assertions[0])
    cmp = Comparison(key="a", relation="equivalent", intent="assert", target_memory_id=p1.versions[0].memory_id)
    p2 = UpdateProposer().propose(repo.snapshot("u1", NOW), second[2], cmp, entities=second[0], relation=second[1], idempotency_key="k2", recorded_at=NOW); repo.commit(p2)
    snapshot = repo.snapshot("u1", NOW)
    assert len(snapshot.assertions) == 2 and len(snapshot.versions) == 2 and snapshot.versions[-1].assertion_ids == (first[2].assertion_id, second[2].assertion_id)

def test_explicit_correction_revises_single_relation_and_keeps_old_version(tmp_path):
    repo = SQLiteRepository(tmp_path / "v2.sqlite3", clock=lambda: NOW); src = source("I live in Beijing.", at=NOW - timedelta(seconds=2)); repo.save_source(src)
    d = parse({"assertions": [{**extraction_payload("I live in Beijing.")["assertions"][0], "relation": "residence", "object": {"value": "Beijing", "kind": "literal"}, "modality": "fact", "evidence_text": "I live in Beijing."}]}).assertions[0]
    first = OpenMemoryBuilder(single_relations={"residence"}).build(src, d)
    p1 = UpdateProposer(single_relations={"residence"}).propose(repo.snapshot("u1", NOW), first[2], entities=first[0], relation=first[1], idempotency_key="k1", recorded_at=NOW); repo.commit(p1)
    newer = source("I moved to Shanghai.", "s2", NOW - timedelta(seconds=1)); repo.save_source(newer)
    d2 = d.model_copy(update={"key": "b", "object": LiteralValue(value="Shanghai", kind="literal"), "evidence_text": "I moved to Shanghai.", "intent": "change"})
    second = OpenMemoryBuilder(single_relations={"residence"}).build(newer, d2)
    cmp = Comparison(key="b", relation="contradictory", intent="change", target_memory_id=p1.versions[0].memory_id, evidence_text="I moved to Shanghai.")
    p2 = UpdateProposer(single_relations={"residence"}).propose(repo.snapshot("u1", NOW), second[2], cmp, entities=second[0], relation=second[1], idempotency_key="k2", recorded_at=NOW); repo.commit(p2)
    snap = repo.snapshot("u1", NOW)
    assert len(snap.versions) == 2 and snap.versions[-1].canonical_assertion_id == second[2].assertion_id and snap.versions[0].standing == "recorded"
    assert snap.versions[-1].previous_version_id == snap.versions[0].version_id

def test_time_qualification_keeps_observation_and_validity_distinct():
    src = source(); a = OpenMemoryBuilder().build(src, parse(extraction_payload()).assertions[0])[2]
    assert qualify(a, mode="latest_known", reference_at=NOW).status == "supported"
    assert qualify(a, mode="strict_history", reference_at=NOW, valid_on=NOW.date()).status == "unknown"
    dated = a.model_copy(update={"time": TimeInfo(valid_from=NOW.date(), valid_to=NOW.date())})
    assert qualify(dated, mode="strict_history", reference_at=NOW, valid_on=NOW.date()).status == "supported"
