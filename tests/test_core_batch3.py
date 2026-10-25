"""Batch 3: deterministic query planning, bounded paths, and evidence answers."""
from datetime import datetime, timedelta, timezone

from temporal_memory.adapters.core_sqlite import SQLiteRepository
from temporal_memory.core.application import QueryCommand
from temporal_memory.core.domain import SourceMessage
from temporal_memory.core.extraction import DraftAssertion, DraftObject, Mention, Extraction
from temporal_memory.core.query import EvidenceBudget, QueryParser, SnapshotQueryEngine
from temporal_memory.core.update import OpenMemoryBuilder, UpdateProposer


NOW = datetime(2026, 10, 25, 12, tzinfo=timezone.utc)


def source(text, source_id, at=NOW):
    return SourceMessage(source_id=source_id, session_id="u1", text=text,
                         message_at=at, known_at=at)


def draft(key, relation, value, *, kind="literal", modality="preference", text=None,
          subject="me"):
    text = text or f"I {relation} {value}."
    return DraftAssertion(key=key, subject=Mention(name=subject, entity_type="person"),
        relation=relation, object=DraftObject(value=value, kind=kind), modality=modality,
        polarity="affirmed", condition={"status": "unconditional"}, evidence_text=text)


def commit_one(repo, src, item, *, key, builder=None):
    repo.save_source(src)
    builder = builder or OpenMemoryBuilder()
    entities, relation, assertion = builder.build(src, item)
    proposal = UpdateProposer().propose(repo.snapshot("u1", NOW), assertion,
        entities=entities, relation=relation, idempotency_key=key, recorded_at=NOW)
    repo.commit(proposal)
    return assertion


def test_direct_query_returns_multiple_preference_values_with_provenance(tmp_path):
    repo = SQLiteRepository(tmp_path / "q.sqlite3", clock=lambda: NOW)
    commit_one(repo, source("I like Python.", "s1"), draft("a", "likes", "Python", text="I like Python."), key="k1")
    commit_one(repo, source("I like Go.", "s2"), draft("b", "likes", "Go", text="I like Go."), key="k2")
    snapshot = repo.snapshot("u1", NOW)
    command = QueryCommand(session_id="u1", idempotency_key="q1", question="what do I like?",
                           known_as_of=NOW, subject="me", relation="likes")
    result = SnapshotQueryEngine().execute(command, snapshot)
    assert result.status == "answered" and result.answer == "Python, Go"
    assert len(result.evidence.assertions) == 2 and len(result.evidence.sources) == 2
    assert set(result.citation_ids) == {a.assertion_id for a in result.evidence.assertions}


def test_strict_history_keeps_undated_memory_unknown(tmp_path):
    repo = SQLiteRepository(tmp_path / "q.sqlite3", clock=lambda: NOW)
    commit_one(repo, source("I like Python.", "s1"), draft("a", "likes", "Python", text="I like Python."), key="k1")
    command = QueryCommand(session_id="u1", idempotency_key="q1", question="what do I like?",
                           known_as_of=NOW, mode="strict_history", valid_on=NOW.date(),
                           subject="me", relation="likes")
    result = SnapshotQueryEngine().execute(command, repo.snapshot("u1", NOW))
    assert result.status == "insufficient_evidence" and "no_sufficient_evidence" in result.gaps


def test_query_parser_requests_clarification_for_ambiguous_entity(tmp_path):
    repo = SQLiteRepository(tmp_path / "q.sqlite3", clock=lambda: NOW)
    first = commit_one(repo, source("I like Python.", "s1"), draft("a", "likes", "Python", text="I like Python."), key="k1")
    second = commit_one(repo, source("I like Go.", "s2"), draft("b", "likes", "Go", text="I like Go."), key="k2")
    snapshot = repo.snapshot("u1", NOW)
    parser = QueryParser()
    command = QueryCommand(session_id="u1", idempotency_key="q1", question="Python and Go",
                           known_as_of=NOW, relation="likes")
    assert parser.parse(command, snapshot).parse_status == "ambiguous"


def test_two_hop_query_returns_directional_evidence_path(tmp_path):
    repo = SQLiteRepository(tmp_path / "q.sqlite3", clock=lambda: NOW)
    a = commit_one(repo, source("I use Project.", "s1"),
                   draft("a", "uses", "Project", kind="entity", modality="fact", text="I use Project."), key="k1")
    b = commit_one(repo, source("Project uses Python.", "s2"),
                   draft("b", "uses", "Python", kind="entity", modality="fact", text="Project uses Python.", subject="Project"), key="k2")
    command = QueryCommand(session_id="u1", idempotency_key="q1", question="association",
                           known_as_of=NOW, subject="me", relation="uses", target="Python", max_hops=2)
    result = SnapshotQueryEngine().execute(command, repo.snapshot("u1", NOW))
    assert result.status == "answered" and len(result.evidence.paths) == 1
    assert len(result.evidence.paths[0].steps) == 2
    assert all(not step.reversed for step in result.evidence.paths[0].steps)


def test_path_budget_returns_incomplete_without_dropping_provenance_contract(tmp_path):
    repo = SQLiteRepository(tmp_path / "q.sqlite3", clock=lambda: NOW)
    commit_one(repo, source("I use Project.", "s1"),
               draft("a", "uses", "Project", kind="entity", modality="fact", text="I use Project."), key="k1")
    commit_one(repo, source("Project uses Python.", "s2"),
               draft("b", "uses", "Python", kind="entity", modality="fact", text="Project uses Python.", subject="Project"), key="k2")
    command = QueryCommand(session_id="u1", idempotency_key="q1", question="association",
                           known_as_of=NOW, subject="me", relation="uses", target="Python", max_hops=2)
    result = SnapshotQueryEngine(budget=EvidenceBudget(max_facts=2, max_assertions=1)).execute(
        command, repo.snapshot("u1", NOW))
    assert result.status == "insufficient_evidence" and result.evidence.assertions
    assert "evidence_budget_exceeded" in result.gaps


def test_future_known_as_of_is_excluded_before_query_answer(tmp_path):
    repo = SQLiteRepository(tmp_path / "q.sqlite3", clock=lambda: NOW + timedelta(days=1))
    future = source("I like Python.", "s1", NOW + timedelta(hours=1))
    repo.save_source(future)
    item = draft("a", "likes", "Python", text="I like Python.")
    entities, relation, assertion = OpenMemoryBuilder().build(future, item)
    proposal = UpdateProposer().propose(repo.snapshot("u1", NOW + timedelta(days=1)), assertion,
        entities=entities, relation=relation, idempotency_key="k1", recorded_at=NOW + timedelta(hours=1))
    repo.commit(proposal)
    command = QueryCommand(session_id="u1", idempotency_key="q1", question="what do I like?",
                           known_as_of=NOW, subject="me", relation="likes")
    result = SnapshotQueryEngine().execute(command, repo.snapshot("u1", NOW))
    assert result.status in {"unsupported", "insufficient_evidence"}

