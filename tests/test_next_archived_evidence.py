"""Public run and query reads of archived, pre-M3 evidence."""

import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.adapters.runs import SQLiteRunStore
from temporal_memory_next.api import create_app
from temporal_memory_next.api.response import run_response
from temporal_memory_next.application.browse import BrowseApplication
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.runs import RunRecord
from temporal_memory_next.memory.models import MemoryContent, SourceMessage
from temporal_memory_next.semantic.mock import MockSemanticAdapter


# Snapshot of the model-backed A1/A2 alias answer from 2026-11-25.
# Source: runs/project-alias-a1-live-20261125/live/operations.json, ask-fixed-need-A2/result.
# Keep the original result here so a clean checkout can exercise the boundary.
ARCHIVED_ANSWER = {'query_need': {'subject': '星河-01项目',
                'relation': '使用',
                'object': None,
                'object_type': None,
                'context': [['project', '星河-01项目']],
                'modality': None,
                'polarity': None,
                'condition': None,
                'mode': 'latest_known',
                'valid_on': None,
                'known_as_of': None,
                'clarification_gaps': [],
                'wants_list': False,
                'wants_association': False},
 'query_binding': {'direct_version_ids': ['version_cda076f62601076ba248264f'], 'paths': [], 'gaps': []},
 'answer_draft': {'text': '星河-01项目（别名：银帆）使用的工具是 Go 编程语言。',
                  'version_citations': ['version_cda076f62601076ba248264f',
                                        'version_7df206add242e3de32bc8cef']},
 'answer_mode': 'model',
 'answer_error': None,
 'version_citations': ['version_cda076f62601076ba248264f', 'version_7df206add242e3de32bc8cef'],
 'question': '星河-01项目用什么工具？',
 'text': '星河-01项目（别名：银帆）使用的工具是 Go 编程语言。',
 'status': 'supported',
 'memory_citations': ['memory_a396bd01030113f7dd9c8261', 'memory_3825c0d0905c56b9f4930d9b'],
 'source_citations': ['A2', 'A1'],
 'evidence': {'evidence_protocol': 'next-evidence-v5',
              'provenance_sources': [{'source_id': 'A1',
                                      'session_id': 'projects',
                                      'text': '星河-01项目也叫银帆。',
                                      'message_at': '2026-06-01T09:00:00+08:00',
                                      'known_at': '2026-06-01T09:00:00+08:00'},
                                     {'source_id': 'A2',
                                      'session_id': 'projects',
                                      'text': '银帆使用 Go。',
                                      'message_at': '2026-06-01T10:00:00+08:00',
                                      'known_at': '2026-06-01T10:00:00+08:00'}],
              'usage': {'fact_count': 1,
                        'memory_count': 1,
                        'provenance_source_count': 2,
                        'source_char_count': 20},
              'read_protocol': 'next-read-view-v2',
              'known_as_of': '2026-06-01T11:00:00+08:00',
              'records': [{'memory_id': 'memory_a396bd01030113f7dd9c8261',
                           'content': {'subject': '银帆',
                                       'relation': '使用',
                                       'object': 'Go',
                                       'object_type': 'programming_language',
                                       'context': [],
                                       'condition': None,
                                       'modality': 'fact',
                                       'polarity': 'affirmed',
                                       'time': {'observed_at': None,
                                                'observed_on': None,
                                                'valid_from': None,
                                                'valid_to': None,
                                                'expression': None,
                                                'uncertainty': 'none',
                                                'claims': []},
                                       'target_time': None},
                           'status': 'active',
                           'source_ids': ['A2'],
                           'version_ids': ['version_cda076f62601076ba248264f'],
                           'current_version_id': 'version_cda076f62601076ba248264f',
                           'recorded_at': '2026-06-01T10:00:00+08:00'}],
              'witnesses': [{'memory_id': 'memory_3825c0d0905c56b9f4930d9b',
                             'content': {'subject': '星河-01项目',
                                         'relation': 'project_alias',
                                         'object': '银帆',
                                         'object_type': 'project',
                                         'context': [],
                                         'condition': None,
                                         'modality': 'fact',
                                         'polarity': 'affirmed',
                                         'time': {'observed_at': None,
                                                  'observed_on': None,
                                                  'valid_from': None,
                                                  'valid_to': None,
                                                  'expression': None,
                                                  'uncertainty': 'none',
                                                  'claims': []},
                                         'target_time': None},
                             'status': 'active',
                             'source_ids': ['A1'],
                             'version_ids': ['version_7df206add242e3de32bc8cef'],
                             'current_version_id': 'version_7df206add242e3de32bc8cef',
                             'recorded_at': '2026-06-01T09:00:00+08:00'}],
              'qualifications': [{'version_id': 'version_cda076f62601076ba248264f',
                                  'memory_id': 'memory_a396bd01030113f7dd9c8261',
                                  'status': 'supported',
                                  'reason': 'latest_known_assertion',
                                  'source_ids': ['A2']},
                                 {'version_id': 'version_7df206add242e3de32bc8cef',
                                  'memory_id': 'memory_3825c0d0905c56b9f4930d9b',
                                  'status': 'supported',
                                  'reason': 'project_alias_support',
                                  'source_ids': ['A1']}],
              'paths': [],
              'path_qualifications': [],
              'coverage': {'matched_count': 1,
                           'unresolved_type_count': 0,
                           'enumeration_complete': True,
                           'visible_count': 2,
                           'returned_count': 1,
                           'truncated': False,
                           'reason': 'semantic_version_binding'},
              'status': 'supported',
              'gaps': []}}


def test_run_response_preserves_v5_answer_and_leaves_unrecorded_spans_unknown():
    at = datetime(2026, 11, 25, tzinfo=timezone.utc)
    row = RunRecord(run_protocol="next-runs-v2", run_id="archive-query", session_id="a1-a2",
                    kind="query", state="completed", created_at=at, updated_at=at,
                    request_json="{}", result=ARCHIVED_ANSWER)
    response = run_response(row, ())
    answer = response.result
    assert answer.evidence.evidence_protocol == "next-evidence-v5"
    assert answer.evidence.read_protocol == "next-read-view-v2"
    assert answer.source_citations == ("A2", "A1")
    assert answer.version_citations == tuple(ARCHIVED_ANSWER["version_citations"])
    assert answer.memory_citations == tuple(ARCHIVED_ANSWER["memory_citations"])
    assert answer.text == ARCHIVED_ANSWER["text"]
    fact, = answer.evidence.records
    witness, = answer.evidence.witnesses
    assert fact.direct_support is None and witness.direct_support is None
    assert answer.model_dump(mode="json", exclude_unset=True) == ARCHIVED_ANSWER


@pytest.mark.parametrize("archive", ["v5-recorded-answer", "v6-constructed-answer", "v3-constructed-write"])
def test_http_and_same_key_return_exact_archived_result_after_reopen(tmp_path, archive):
    path = tmp_path / "memory.sqlite3"
    journal = SQLiteRunStore(path.with_name("memory.runs.sqlite3"))
    if archive == "v3-constructed-write":
        kind, route = "write", "messages"
        body = {"source_id": "old-source", "text": "历史写入"}
        command = {**body, "message_at": None, "known_at": None}
        stamp = "2026-04-03T09:00:00+00:00"
        result = {"write_protocol": "next-write-v3", "status": "completed",
                  "source": {**body, "session_id": "archive", "message_at": stamp, "known_at": stamp},
                  "source_saved": True, "warnings": [], "changes": [], "commits": [], "deferred": [],
                  "proposals": [], "comparisons": [], "pending_proposal_ids": []}
    else:
        kind, route = "query", "queries"
        result = deepcopy(ARCHIVED_ANSWER)
        if archive == "v6-constructed-answer":
            result["evidence"].update(evidence_protocol="next-evidence-v6", read_protocol="next-read-view-v3")
            for row in result["evidence"]["records"] + result["evidence"]["witnesses"]:
                row["direct_support"] = [{"source_id": row["source_ids"][-1], "quote": None, "observation": None}]
        body = {"question": result["question"]}
        command = {**body, "reference_at": None, "known_as_of": None}
    request_json = json.dumps({"run_protocol": "next-runs-v2", "command": command}, ensure_ascii=False, sort_keys=True)
    run, created = journal.claim("archive", kind, request_json, "retained-key")
    assert created
    journal.start(run.run_id)
    journal.finish(run.run_id, result=result)
    with closing(sqlite3.connect(journal.path)) as db:
        stored = db.execute("SELECT result_json FROM runs WHERE run_id=?", (run.run_id,)).fetchone()[0]
    with TestClient(create_app(path)) as client:
        loaded = client.get(f"/api/rebuild/runs/{run.run_id}")
        recovered = client.post(f"/api/rebuild/sessions/archive/{route}", json=body,
                                headers={"Idempotency-Key": "retained-key"})
        assert loaded.status_code == recovered.status_code == 200
        assert loaded.json() == recovered.json()
        assert loaded.json()["result"] == result
    with closing(sqlite3.connect(journal.path)) as db:
        assert db.execute("SELECT result_json FROM runs").fetchall() == [(stored,)]


@pytest.mark.parametrize("unique_increment", [False, True], ids=["ambiguous-revision", "unique-new-source"])
def test_query_of_pre_m3_correction_separates_audit_history_and_direct_support(tmp_path, unique_increment):
    store = SQLiteStore(tmp_path / "old-versions.db")
    at = datetime(2026, 11, 1, tzinfo=timezone.utc)
    texts = {"s1": "我使用 Go。", "s2": "最初记录的是 Go，待复核。"}
    if unique_increment:
        texts["s3"] = "更正，我使用 Rust。"
    for sid, text in texts.items():
        store.save_source(SourceMessage(source_id=sid, session_id="s", text=text, known_at=at, message_at=at))

    old = MemoryContent(subject="我", relation="使用", object="Go").model_dump_json()
    current = MemoryContent(subject="我", relation="使用", object="Rust").model_dump_json()
    lineage = json.dumps(list(texts))
    # Only the original columns were recorded. The historical correction itself has no span.
    with closing(sqlite3.connect(store.path)) as conn, conn:
        conn.execute("INSERT INTO memories VALUES (?,?,?,?,?,?,?)",
                     ("m", "s", current, "active", lineage, "v3", at.isoformat()))
        conn.executemany(
            """INSERT INTO versions (version_id, memory_id, revision, content_json, kind, recorded_at,
                                     source_ids_json, previous_version_id) VALUES (?,?,?,?,?,?,?,?)""",
            [("v1", "m", 1, old, "add", at.isoformat(), '["s1"]', None),
             ("v2", "m", 2, old, "merge", at.isoformat(), '["s1", "s2"]', "v1"),
             ("v3", "m", 3, current, "correction", at.isoformat(), lineage, "v2")],
        )

    answer = QueryApplication(store=store, semantic=MockSemanticAdapter()).ask(
        QueryRequest(session_id="s", question="我使用哪些工具？", reference_at=at)
    )
    evidence = answer.evidence
    assert (evidence.evidence_protocol, evidence.read_protocol) == ("next-evidence-v7", "next-read-view-v4")
    audit = BrowseApplication(store=store)
    assert [row.version_id for row in audit.versions("s", "m")] == ["v1", "v2", "v3"]
    assert {sid: audit.source("s", sid).text for sid in texts} == texts
    assert {row.source_id: row.text for row in evidence.provenance_sources} == texts
    qualification, = evidence.qualifications
    if unique_increment:
        record, = evidence.records
        support, = record.direct_support
        assert answer.status == "supported" and "Rust" in answer.text
        assert answer.source_citations == qualification.source_ids == (support.source_id,) == ("s3",)
        assert support.quote is None
    else:
        witness, = evidence.witnesses
        assert answer.status == qualification.status == "unknown"
        assert qualification.reason == "direct_source_unresolved" and qualification.reason in evidence.gaps
        assert not evidence.records and witness.direct_support == ()
        assert answer.source_citations == qualification.source_ids == ()
