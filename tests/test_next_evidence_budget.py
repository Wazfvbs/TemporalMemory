"""Exercise the published budget through real application, HTTP and SQLite boundaries."""

from datetime import datetime, timezone

from fastapi.testclient import TestClient
import pytest

from temporal_memory_next.api import create_app
from temporal_memory_next.application.budget import budget_pages
from temporal_memory_next.application.contracts import EvidenceBudget, EvidencePackage, PathQualification
from temporal_memory_next.graph.contracts import EvidencePath
from temporal_memory_next.memory.models import MemoryContent, MemoryView
from temporal_memory_next.retrieval.contracts import Coverage
from temporal_memory_next.semantic.mock import MockSemanticAdapter


class CountingMock(MockSemanticAdapter):
    def __init__(self):
        self.answers = 0

    def answer(self, question, context):
        self.answers += 1
        return super().answer(question, context)


def post(client, path, body):
    reply = client.post(path, json=body)
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_budget_pages_freeze_visible_versions_and_sources_after_late_write_and_restart(tmp_path):
    db = tmp_path / "memory.sqlite3"
    semantic = CountingMock()
    session = "/api/rebuild/sessions/s"
    with TestClient(create_app(db, semantic=semantic)) as client:
        for sid in ("s", "other"):
            post(client, "/api/rebuild/sessions", {"session_id": sid})
        words = [f"物品{i:02}" for i in range(51)]
        post(client, session + "/messages", {"text": "我喜欢" + "、".join(words), "source_id": "original",
                                             "known_at": "2026-01-10T00:00:00Z"})
        answer = post(client, session + "/queries", {"question": "我喜欢哪些？",
                      "known_as_of": "2026-02-01T00:00:00Z", "evidence_budget": {"max_versions": 50}})["result"]
        first = answer["evidence"]
        assert answer["status"] == "partial" and len(first["records"]) == 50
        assert first["page"]["eligible_facts"] == 51 and first["page"]["total_pages"] == 2
        assert first["coverage"]["enumeration_complete"]
        assert {s["source_id"] for s in first["provenance_sources"]} == {"original"}
        url = session + "/evidence-pages/" + first["page"]["next_cursor"]
        assert client.get(url.replace("/s/", "/other/")).status_code == 404
        late = post(client, session + "/messages", {"text": "我喜欢迟到项", "source_id": "late",
                                                    "known_at": "2026-01-05T00:00:00Z"})["result"]
        assert late["status"] == "completed" and len(late["commits"]) == 1
        late_version, = late["commits"][0]["version_ids"]
        current = client.get(session + "/memories", params={"known_as_of": "2026-02-01T00:00:00Z"}).json()
        assert any(row["current_version_id"] == late_version for row in current["records"])
    with TestClient(create_app(db, semantic=semantic)) as client:
        second = client.get(url).json()
        assert second["page"]["next_cursor"] is None and second["page"]["number"] == 2
        assert second["page"]["snapshot_id"] == first["page"]["snapshot_id"]
        values = [r["content"]["object"] for r in first["records"] + second["records"]]
        assert len(values) == len(set(values)) == 51 and set(values) == set(words)
        assert all(r["current_version_id"] != late_version for r in second["records"])
        assert semantic.answers == 1


@pytest.mark.parametrize("budget", [{"max_source_chars": 1}, {"max_sources": 1}, {"max_model_tokens": 1}])
def test_over_budget_complete_dependency_is_withheld_and_reason_visible(tmp_path, budget):
    semantic = CountingMock()
    with TestClient(create_app(tmp_path / "memory.db", semantic=semantic)) as client:
        post(client, "/api/rebuild/sessions", {"session_id": "s"})
        for sid in ("source1", "source2"):
            post(client, "/api/rebuild/sessions/s/messages", {"source_id": sid, "text": "我喜欢 Python"})
        answer = post(client, "/api/rebuild/sessions/s/queries", {
            "question": "我喜欢哪些？", "evidence_budget": budget,
        })["result"]
        evidence = answer["evidence"]
        assert evidence["status"] == "partial" and evidence["gaps"]
        assert len(evidence["page"]["omitted_versions"]) == 1
        assert not evidence["records"] and not answer["version_citations"]
        assert not evidence["provenance_sources"]
        if "max_model_tokens" in budget:
            assert semantic.answers == 0
            assert answer["answer_error"] == "answer_model_token_limit"


def test_three_versions_can_only_present_one_disjoint_two_hop_path_per_page():
    now = datetime.now(timezone.utc)
    records = tuple(MemoryView(memory_id=f"m{i}", current_version_id=f"v{i}", recorded_at=now,
                               content=MemoryContent(subject="甲", relation="经由", object=str(i))) for i in range(4))
    paths = tuple(EvidencePath(node_ids=("a", f"b{i}", "c"), edge_ids=(f"e{i}", f"e{i+1}"),
                               version_ids=(f"v{i}", f"v{i+1}"), memory_ids=(f"m{i}", f"m{i+1}"))
                  for i in (0, 2))
    checks = tuple(PathQualification(edge_ids=p.edge_ids, version_ids=p.version_ids, memory_ids=p.memory_ids,
                                     reason="all_path_facts_qualified", status="supported") for p in paths)
    full = EvidencePackage(records=records, paths=paths, path_qualifications=checks, status="supported",
                           coverage=Coverage(visible_count=4, returned_count=4, enumeration_complete=True))
    pages = budget_pages("有何关联？", full, EvidenceBudget(max_versions=3), semantic=CountingMock())
    assert len(pages) == 2
    for page in pages:
        assert page.status == "partial" and len(page.paths) == 1
        assert {r.current_version_id for r in page.records} == set(page.paths[0].version_ids)


def conflicting_records():
    now = datetime.now(timezone.utc)
    return tuple(MemoryView(memory_id=mid, current_version_id=vid, recorded_at=now,
                            content=MemoryContent(subject="甲", relation="经由", object=vid))
                 for mid, vid in (("residence", "A"), ("residence", "B"), ("other", "C")))


def test_uncontested_fact_does_not_inherit_an_omitted_conflict():
    evidence = EvidencePackage(records=conflicting_records(), status="conflicting",
                               gaps=("overlapping_state_versions",),
                               coverage=Coverage(visible_count=3, returned_count=3, enumeration_complete=True))
    page, = budget_pages("目前有哪些记录？", evidence, EvidenceBudget(max_versions=1), semantic=CountingMock())
    assert [r.current_version_id for r in page.records] == ["C"]
    assert page.status == "partial" and page.page.omitted_versions == ("A", "B")
    assert "conflict_group_not_on_page" in page.gaps and "overlapping_state_versions" not in page.gaps

    conflict, other = budget_pages("目前有哪些记录？", evidence, EvidenceBudget(max_versions=2), semantic=CountingMock())
    assert conflict.status == "conflicting" and conflict.page.next_cursor
    assert "answer_budget_partial" in conflict.gaps and conflict.page.total_pages == 2
    assert other.status == "partial" and "conflict_group_not_on_page" in other.gaps


def test_path_using_one_side_of_a_conflict_requires_the_other_side_on_that_page():
    path = EvidencePath(node_ids=("甲", "乙", "丙"), edge_ids=("a", "c"),
                        version_ids=("A", "C"), memory_ids=("residence", "other"))
    check = PathQualification(edge_ids=path.edge_ids, version_ids=path.version_ids, memory_ids=path.memory_ids,
                              reason="all_path_facts_qualified", status="supported")
    evidence = EvidencePackage(records=conflicting_records(), paths=(path,), path_qualifications=(check,),
                               status="conflicting", gaps=("overlapping_state_versions",),
                               coverage=Coverage(visible_count=3, returned_count=3, enumeration_complete=True))
    whole, = budget_pages("有哪些关联？", evidence, EvidenceBudget(max_versions=3), semantic=CountingMock())
    assert whole.paths == (path,) and len(whole.records) == 3
    limited, = budget_pages("有哪些关联？", evidence, EvidenceBudget(max_versions=2), semantic=CountingMock())
    assert limited.status == "conflicting"
    assert {r.current_version_id for r in limited.records} == {"A", "B"}
    assert not limited.paths and not limited.path_qualifications
    assert limited.page.omitted_versions == ("C",) and "answer_budget_partial" in limited.gaps
