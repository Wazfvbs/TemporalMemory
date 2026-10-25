"""V2 boundary acceptance, with no HTTP service, database, model or gold data."""
import ast
from datetime import date, datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest
from pydantic import ValidationError

from temporal_memory.core.application import (
    CommitBatch, EvidenceBundle, EvidencePath, EvidenceStep, MemorySnapshot, QueryCommand, QueryResult,
)
from temporal_memory.core.domain import (
    Assertion, Condition, Entity, EntityRef, LiteralValue, MemoryVersion, PossibleTimeRange,
    Relation, SourceMessage, SourceQuote, TimeInfo, validate_quote,
)
from temporal_memory.core.ports import ModelPort, ModelReply, ModelRequest

NOW = datetime(2026, 10, 25, 12, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


def source():
    return SourceMessage(source_id="s1", session_id="u1", text="我喜欢苹果。", message_at=NOW, known_at=NOW)


def assertion(**changes):
    return Assertion(**{**dict(assertion_id="a1", session_id="u1", subject_id="self", relation_id="likes",
        object=EntityRef(entity_id="apple"), modality="preference", polarity="affirmed",
        condition=Condition(status="unconditional"), known_at=NOW,
        evidence=SourceQuote(source_id="s1", start=0, end=6, text="我喜欢苹果。")), **changes})


def bundle():
    return EvidenceBundle(session_id="u1", known_as_of=NOW, sources=(source(),), assertions=(assertion(),))


def test_open_entity_and_relation_do_not_invent_an_object_type():
    apple = Entity(entity_id="apple", session_id="u1", name="苹果", known_at=NOW)
    likes = Relation(relation_id="likes", session_id="u1", name="喜欢", known_at=NOW)
    assert apple.kind is None and likes.cardinality == "unknown"
    assert Entity.model_validate_json(apple.model_dump_json()) == apple
    assert assertion().time.valid_from is None and assertion().time.valid_to is None
    assert LiteralValue(value="2023", datatype="year").kind == "literal"


@pytest.mark.parametrize("status,text", [("unconditional", None), ("unknown", None), ("conditional", "完成实验后")])
def test_condition_states_survive_roundtrip(status, text):
    condition = Condition(status=status, text=text)
    assert Condition.model_validate_json(condition.model_dump_json()) == condition


@pytest.mark.parametrize("status,text", [("unconditional", "完成实验后"), ("conditional", None)])
def test_conditions_cannot_silently_change_meaning(status, text):
    with pytest.raises(ValidationError):
        Condition(status=status, text=text)


def test_possible_time_range_does_not_become_proven_validity():
    time = TimeInfo(possible_ranges=(PossibleTimeRange(role="event", expression="上旬",
        earliest=date(2026, 10, 1), latest=date(2026, 10, 10)),))
    assert time.valid_from is None and time.valid_to is None and time.observed_at is None
    observed = TimeInfo(observed_at=NOW)
    assert observed.valid_from is None and observed.valid_to is None
    with pytest.raises(ValidationError):
        TimeInfo(valid_from=date(2026, 10, 10), valid_to=date(2026, 10, 1))


def test_exact_quote_uses_codepoints_and_preserves_source_whitespace():
    s = SourceMessage(source_id="s", session_id="u1", text="  🍎苹果\n", message_at=NOW, known_at=NOW)
    q = SourceQuote(source_id="s", start=2, end=5, text="🍎苹果")
    validate_quote(q, s)
    assert s.text == "  🍎苹果\n"
    for update in ({"source_id": "other"}, {"text": "🍎 苹果"}, {"end": 99}):
        with pytest.raises(ValueError):
            validate_quote(q.model_copy(update=update), s)


def test_unknown_modality_or_future_observation_is_rejected():
    with pytest.raises(ValidationError):
        assertion(modality="whatever")
    with pytest.raises(ValidationError):
        assertion(time=TimeInfo(observed_at=NOW + timedelta(days=1)))


def test_aggregation_retains_distinct_assertion_ids_without_changing_them():
    first = assertion()
    later = assertion(assertion_id="a2", known_at=NOW + timedelta(days=1))
    version = MemoryVersion(version_id="v1", memory_id="m", session_id="u1", revision=1,
        canonical_assertion_id="a1", assertion_ids=("a1", "a2"), standing="recorded",
        recorded_at=later.known_at, reason="重复陈述，保留两次来源")
    assert version.assertion_ids == ("a1", "a2") and first.known_at != later.known_at
    assert first.time.valid_to is None
    with pytest.raises(ValidationError):
        MemoryVersion.model_validate_json(version.model_dump_json().replace('"revision":1', '"revision":2'))


@pytest.mark.parametrize("record_kind", ["source", "assertion", "entity", "relation", "version"])
def test_snapshot_excludes_future_knowledge_including_entity_metadata(record_kind):
    future = NOW + timedelta(seconds=1)
    fields = {
        "source": {"sources": (source().model_copy(update={"known_at": future}),)},
        "assertion": {"assertions": (assertion(known_at=future),)},
        "entity": {"entities": (Entity(entity_id="e", session_id="u1", name="后来才知道的名字", known_at=future),)},
        "relation": {"relations": (Relation(relation_id="r", session_id="u1", name="后来才确认的关系", known_at=future),)},
        "version": {"versions": (MemoryVersion(version_id="v", memory_id="m", session_id="u1", revision=1,
            canonical_assertion_id="a1", assertion_ids=("a1",), standing="recorded", recorded_at=future, reason="补充"),)},
    }
    with pytest.raises(ValidationError, match="future"):
        MemorySnapshot(session_id="u1", known_as_of=NOW, sequence=0, **fields[record_kind])


def test_cross_session_commit_and_snapshot_fail():
    with pytest.raises(ValidationError, match="cross-session"):
        CommitBatch(session_id="other", idempotency_key="k", expected_sequence=0, assertions=(assertion(),))
    with pytest.raises(ValidationError, match="cross-session"):
        MemorySnapshot(session_id="other", known_as_of=NOW, sequence=0, sources=(source(),))


def test_historical_query_requires_date_without_guessing_one():
    fields = dict(session_id="u1", idempotency_key="q", question="我喜欢什么", known_as_of=NOW)
    assert QueryCommand(**fields).valid_on is None
    with pytest.raises(ValidationError):
        QueryCommand(**fields, mode="strict_history")
    assert QueryCommand(**fields, mode="strict_history", valid_on=date(2026, 10, 1)).valid_on


def test_answer_cannot_cite_missing_or_future_evidence():
    result = QueryResult(status="answered", answer="你提到喜欢苹果。", evidence=bundle(), citation_ids=("a1",))
    assert QueryResult.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError, match="outside"):
        QueryResult(status="answered", answer="错误引用", evidence=bundle(), citation_ids=("missing",))
    with pytest.raises(ValidationError, match="cutoff"):
        EvidenceBundle(session_id="u1", known_as_of=NOW - timedelta(seconds=1), sources=(source(),), assertions=(assertion(),))


def test_answer_bundle_does_not_accept_unreferenced_source_or_fake_quote():
    with pytest.raises(ValidationError, match="unreferenced"):
        EvidenceBundle(session_id="u1", known_as_of=NOW, sources=(source(),))
    with pytest.raises(ValidationError, match="quote"):
        EvidenceBundle(session_id="u1", known_as_of=NOW, sources=(source(),), assertions=(
            assertion(evidence=SourceQuote(source_id="s1", start=0, end=6, text="我喜欢香蕉。")),))


def test_path_dependencies_must_be_in_answer_bundle():
    path = EvidencePath(steps=(EvidenceStep(assertion_id="a1"), EvidenceStep(assertion_id="middle")))
    with pytest.raises(ValidationError, match="missing evidence"):
        EvidenceBundle(session_id="u1", known_as_of=NOW, sources=(source(),), assertions=(assertion(),), paths=(path,))


def test_failure_clarification_and_insufficient_evidence_are_distinct():
    empty = EvidenceBundle(session_id="u1", known_as_of=NOW)
    assert QueryResult(status="insufficient_evidence", evidence=empty).answer is None
    assert QueryResult(status="failed", evidence=empty, gaps=("http_503",)).status == "failed"
    with pytest.raises(ValidationError):
        QueryResult(status="needs_clarification", evidence=empty)
    with pytest.raises(ValidationError):
        QueryResult(status="answered", answer="没有证据的回答", evidence=empty)


def test_model_port_accepts_an_explicit_offline_fixture_without_old_providers():
    class FixtureModel:
        def generate(self, request: ModelRequest) -> ModelReply:
            assert request.task == "extract"
            return ModelReply(content='{"assertions": []}', model_id="fixture-only", elapsed_ms=0.0)
    model: ModelPort = FixtureModel()
    response = model.generate(ModelRequest(task="extract", prompt_version="contract-test", instruction="fixture",
        input_json='{}', output_schema_json='{}', max_output_tokens=100))
    assert response.model_id == "fixture-only" and response.output_tokens is None


def test_core_does_not_import_old_business_or_framework_modules():
    for path in (ROOT / "src/temporal_memory/core").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            imports = ([node.module] if isinstance(node, ast.ImportFrom) else
                       [n.name for n in node.names] if isinstance(node, ast.Import) else [])
            for name in imports:
                assert name
                if name.startswith("temporal_memory"):
                    assert name.startswith("temporal_memory.core"), (path, name)
                else:
                    assert name.split('.')[0] in sys.stdlib_module_names | {"pydantic"}, (path, name)
    result = subprocess.run([sys.executable, "-X", "utf8", "-c",
        "import sys; import temporal_memory.core.application; import temporal_memory.core.ports; "
        "assert not any(n in sys.modules for n in ('fastapi','uvicorn','sqlite3','networkx','torch')); print('isolated')"],
        capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "isolated"


def test_baseline_verifier_detects_tampering_without_restoring(tmp_path):
    spec = importlib.util.spec_from_file_location("baseline_verify", ROOT / "scripts/verify_refactor_baseline.py")
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (tmp_path / "old.py").write_bytes(b"original")
    entry = {"path": "old.py", "sha256": verifier.digest(b"original"), "bytes": 8}
    with zipfile.ZipFile(snapshot / "worktree.zip", "w") as z:
        z.writestr("old.py", b"original")
    with zipfile.ZipFile(snapshot / "evidence.zip", "w"):
        pass
    manifest = {"worktree": [entry], "evidence": [], "archives": {
        n: verifier.digest((snapshot / n).read_bytes()) for n in ("worktree.zip", "evidence.zip")}}
    raw = json.dumps(manifest).encode()
    (snapshot / "manifest.json").write_bytes(raw)
    receipt = {"snapshot_dir": "snapshot", "manifest_sha256": verifier.digest(raw), "allowed_document_changes": []}
    assert verifier.verify(tmp_path, receipt, worktree=True)["unchanged_worktree_files"] == 1
    (tmp_path / "old.py").write_bytes(b"changed")
    with pytest.raises(ValueError, match="worktree file changed"):
        verifier.verify(tmp_path, receipt, worktree=True)
    assert (tmp_path / "old.py").read_bytes() == b"changed"
    (snapshot / "worktree.zip").write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="archive hash"):
        verifier.verify(tmp_path, receipt)
