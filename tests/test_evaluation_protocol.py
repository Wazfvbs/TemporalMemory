import copy
import json
from datetime import date
from pathlib import Path

import pytest

from temporal_memory.evaluation.data import ArchiveDataset
from temporal_memory.evaluation.inputs import ModelQuery, requests_from_scenario
from temporal_memory.evaluation.runner import QueryReply, run_queries


ARCHIVE = Path(__file__).resolve().parents[1] / "data/TemporalMemory-Eval-v0.1.0.zip"
pytestmark = pytest.mark.skipif(not ARCHIVE.is_file(), reason="original optional diagnostic archive is absent")


def first_blind(category="S6"):
    return copy.deepcopy(next(row for row in ArchiveDataset(ARCHIVE).rows("blind", "dev") if row["category"] == category))


def test_late_evidence_is_hidden_for_earlier_known_as_of():
    cases = requests_from_scenario(first_blind())
    earlier = next(case for case in cases if case.query_id == "TM-S6-001-Q4")
    later = next(case for case in cases if case.query_id == "TM-S6-001-Q3")
    assert earlier.query.valid_at == later.query.valid_at
    assert [event.event_id for event in earlier.query.available_evidence] == ["TM-S6-001-E1", "TM-S6-001-E2"]
    assert len(later.query.available_evidence) == 3
    payload, _ = earlier.model_input()
    text = payload.model_dump_json()
    assert "TM-S6" not in text and "expected" not in text and "category" not in text


def test_changing_future_evidence_cannot_change_past_model_input():
    row = first_blind()
    earlier = requests_from_scenario(row)[3].model_input()[0]
    row["events"][2]["text"] = "未来证据改成完全不同的地点，不应泄漏到过去。"
    assert requests_from_scenario(row)[3].model_input()[0] == earlier


def test_equal_timestamp_event_outside_checkpoint_prefix_is_not_visible():
    row = first_blind("S1")
    row["events"][1]["recorded_at"] = row["events"][0]["recorded_at"]
    row["checkpoints"] = row["checkpoints"][:1]
    case = requests_from_scenario(row)[0]
    assert len(case.query.available_evidence) == 1


@pytest.mark.parametrize("where", ["root", "event", "checkpoint", "query"])
def test_gold_fields_cannot_enter_blind_input(where):
    row = first_blind()
    target = {"root": row, "event": row["events"][0], "checkpoint": row["checkpoints"][0],
              "query": row["checkpoints"][0]["queries"][0]}[where]
    target["expected"] = {"value": "不得进入模型"}
    with pytest.raises(ValueError, match="unexpected fields"):
        requests_from_scenario(row)


def test_known_time_cannot_exceed_checkpoint_and_valid_time_does_not_select_sources():
    row = first_blind()
    query = row["checkpoints"][0]["queries"][0]
    query["valid_at"] = "2030-01-01"
    assert len(requests_from_scenario(row)[0].query.available_evidence) == 1
    query["known_as_of"] = "2030-01-01T00:00:00+08:00"
    with pytest.raises(ValueError, match="checkpoint"):
        requests_from_scenario(row)


def test_runner_citations_are_scoped_and_opaque_handles_are_mapped_back():
    case = requests_from_scenario(first_blind())[0]
    class Echo:
        def answer(self, query):
            return QueryReply(status="ok", answer_kind="SCALAR", value="北京",
                              evidence_event_ids=(query.available_evidence[0].event_id,))
    result = run_queries((case,), Echo())[0]
    assert result.evidence_event_ids == ("TM-S6-001-E1",)
    class Leaky:
        def answer(self, query):
            return QueryReply(status="ok", answer_kind="UNKNOWN", evidence_event_ids=("TM-S6-001-E3",))
    result = run_queries((case,), Leaky())[0]
    assert result.status == "protocol_error" and result.answer_kind is None


def test_parse_failure_and_system_failure_are_not_semantic_unknown():
    case = requests_from_scenario(first_blind())[0]
    class Invalid:
        def answer(self, query):
            return QueryReply.model_construct(status="ok", answer_kind="INTEGER", value=True)
    assert run_queries((case,), Invalid())[0].status == "parse_error"
    class Broken:
        def answer(self, query):
            raise RuntimeError("sensitive-key-must-not-leak")
    result = run_queries((case,), Broken())[0]
    assert result.status == "system_error" and "sensitive-key" not in result.model_dump_json()


def test_actual_memory_known_at_hides_late_world_time_updates(manager, request_factory):
    from temporal_memory.graph import GraphProjector
    from temporal_memory.memory import SemanticAnalysis
    original = request_factory()
    original = original.model_copy(update={"processed_at": original.episode.recorded_at})
    manager.ingest(original)
    changed = request_factory("late", offset=1, object="世界模型", valid_from=date(2026, 9, 15),
                              source_text="明确改为世界模型", analysis=SemanticAnalysis(
                                  intent="replace", target_fact_id=original.candidate.fact_id, evidence_text="明确改为"))
    changed = changed.model_copy(update={"processed_at": changed.episode.recorded_at})
    manager.ingest(changed)
    before = GraphProjector(manager.store).refresh("u1", known_at=original.episode.recorded_at)
    after = GraphProjector(manager.store).refresh("u1", known_at=changed.episode.recorded_at)
    assert len(before.edges) == 1 and before.edges[0].revision.fact.object == "NLP"
    assert before.edges[0].revision.fact.valid_to is None
    assert len(after.edges) == 2
    assert all(changed.episode not in edge.sources for edge in before.edges)
