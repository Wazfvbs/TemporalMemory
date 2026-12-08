"""Offline semantics, visible-candidate binding, paired trace and diagnosis boundaries."""

from datetime import datetime
import json
from pathlib import Path

import pytest

from temporal_memory_next.evaluation.layered_diagnosis import diagnose_layered
from temporal_memory_next.evaluation.layered_fixtures import LayeredSemanticFixture, read_jsonl
from temporal_memory_next.evaluation.layered_replay import run_layered_replay
from temporal_memory_next.memory.models import SourceMessage


pytestmark = pytest.mark.next
ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "data/acceptance/next-v0.1-draft"
FIXTURES = ROOT / "data/fixtures/next-layered-v1"


def jsonl(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def test_fixtures_cover_every_raw_text_and_work_with_replaced_identifiers():
    adapter = LayeredSemanticFixture.from_directory(FIXTURES)
    sources = read_jsonl(INPUTS / "sources.jsonl")
    queries = read_jsonl(INPUTS / "queries.jsonl")
    assert set(adapter.proposals) == {s["text"] for s in sources}
    assert set(adapter.intents) == {q["question"] for q in queries}
    counts = []
    for i, row in enumerate(sources):
        new = dict(row, source_id=f"random-source-{i}", session_id="unseen-session")
        source = SourceMessage.model_validate_json(json.dumps({k: new[k] for k in SourceMessage.model_fields}))
        proposals = adapter.extract(source).proposals
        counts.append(len(proposals))
        assert all(p.evidence.source_id == source.source_id and p.session_id == "unseen-session"
                   and p.evidence.text == source.text[p.evidence.start:p.evidence.end] for p in proposals)
    assert (len(counts), sum(counts), len(queries)) == (64, 97, 48)
    for q in queries:
        need = adapter.interpret(q["question"], reference_at=datetime.fromisoformat(q["reference_at"]))
        assert not adapter.bind(q["question"], need, ()).direct_version_ids


def _mini_inputs(tmp_path):
    directory = tmp_path / "raw"
    directory.mkdir()
    sources = [dict(s, source_id=f"s-{i}", session_id="fresh") for i, s in enumerate(read_jsonl(INPUTS / "sources.jsonl")[:3])]
    base = read_jsonl(INPUTS / "queries.jsonl")[0]
    questions = [dict(base, query_id=f"q-{i}", session_id="fresh", checkpoint_after_source=s["source_id"],
                      known_as_of=s["known_at"]) for i, s in enumerate(sources)]
    jsonl(directory / "sources.jsonl", sources)
    jsonl(directory / "queries.jsonl", questions)
    return directory, sources


def test_public_replay_traces_provenance_and_never_needs_draft_labels(tmp_path):
    directory, sources = _mini_inputs(tmp_path)
    target = tmp_path / "run"
    summary = run_layered_replay(directory, FIXTURES, target)
    assert summary["consistency"] == {"PASS": 3}
    assert summary["paid_calls"] == 0
    assert [(q["prefix_source_count"], q["full_source_count"]) for q in summary["checks"]] == [(1, 3), (2, 3), (3, 3)]
    queries = read_jsonl(target / "queries.jsonl")
    first = next(q for q in queries if q["mode"] == "full" and q["query_id"] == "q-0")
    assert first["result"]["query_binding"]["direct_version_ids"]
    assert set(first["result"]["source_citations"]) == {sources[0]["source_id"]}
    assert first["versions"] and first["retrieval"] and first["result"]["evidence"]["qualifications"]
    assert {s["stage"] for s in first["events"]} >= {"binding", "retrieval", "answer"}
    writes = read_jsonl(target / "writes.jsonl")
    assert {w["mode"] for w in writes} == {"prefix", "full"}
    assert all(change["recorded_at"].startswith("2030-01-01") for w in writes for change in w["result"]["changes"])
    draft = tmp_path / "separate.jsonl"
    ref = {"query_id": "q-0", "expected_outcome": "answered", "evidence_role": "answer_support",
           "proposed_sufficient_source_sets": [["s-0"]], "required_claims": ["Go"]}
    jsonl(draft, [ref, dict(ref, query_id="never-asked")])
    before = (target / "queries.jsonl").read_bytes()
    diagnostic = diagnose_layered(target, draft)
    assert diagnostic["status_and_group_agree"] == 1
    assert diagnostic["execution_counts"] == {"COMPLETED": 1, "NOT_RUN": 1}
    assert (target / "queries.jsonl").read_bytes() == before
    with pytest.raises(FileExistsError):
        run_layered_replay(directory, FIXTURES, target)


def test_missing_fixture_is_a_technical_failure_and_does_not_manufacture_semantic_success(tmp_path):
    directory, sources = _mini_inputs(tmp_path)
    sources[1]["text"] = "没有手工提案的独立新输入。"
    jsonl(directory / "sources.jsonl", sources)
    report = run_layered_replay(directory, FIXTURES, tmp_path / "run")
    assert report["consistency"] == {"PASS": 1, "ERROR": 2}
    problems = [w for w in report["write_executions"] if w["execution"] == "FIXTURE_MISSING"]
    assert problems == [{"execution": "FIXTURE_MISSING", "write_status": "incomplete", "count": 2}]
