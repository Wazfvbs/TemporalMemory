from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from temporal_memory.contracts import (
    Decision,
    Episode,
    MemoryFact,
    TemporalEdge,
    UpdateAction,
    UpdateEvent,
)


RECORDED = datetime(2026, 10, 13, 15, 0, tzinfo=timezone.utc)


def fact_data() -> dict:
    return {
        "fact_id": "fact_002",
        "subject": "user",
        "predicate": "primary_research_direction",
        "object": "自动驾驶世界模型",
        "modality": "current_plan",
        "valid_from": date(2026, 10, 10),
        "valid_to": None,
        "recorded_at": RECORDED,
        "retired_at": None,
        "status": "current",
        "source_episode_id": "episode_023",
        "confidence": 0.8,
        "supersedes_fact_id": "fact_001",
    }


def test_project_fact_example_keeps_two_distinct_times() -> None:
    fact = MemoryFact.model_validate(fact_data())
    assert fact.valid_from == date(2026, 10, 10)
    assert fact.recorded_at.date() == date(2026, 10, 13)
    assert fact.supersedes_fact_id == "fact_001"


def test_unknown_fact_start_is_not_filled_from_record_time() -> None:
    data = fact_data()
    data["valid_from"] = None
    assert MemoryFact.model_validate(data).valid_from is None


def test_validated_fact_cannot_be_overwritten_in_place() -> None:
    fact = MemoryFact.model_validate(fact_data())
    with pytest.raises(ValidationError):
        fact.object = "NLP"


@pytest.mark.parametrize(
    "changes",
    [
        {"valid_from": date(2026, 10, 11), "valid_to": date(2026, 10, 10)},
        {"retired_at": datetime(2026, 10, 12, tzinfo=timezone.utc)},
        {"supersedes_fact_id": "fact_002"},
        {"confidence": 1.2},
        {"recorded_at": datetime(2026, 10, 13, 15, 0)},
        {"unexpected_field": "unsafe"},
        {"subject": " "},
        {"condition": " "},
    ],
)
def test_invalid_fact_is_rejected(changes: dict) -> None:
    with pytest.raises(ValidationError):
        MemoryFact.model_validate(fact_data() | changes)


def test_json_model_output_is_validated() -> None:
    fact = MemoryFact.model_validate_json(
        '{"fact_id":"f1","subject":"user","predicate":"likes",'
        '"object":"tea","modality":"stated","valid_from":"2026-10-13",'
        '"recorded_at":"2026-10-13T15:00:00+08:00","status":"current",'
        '"source_episode_id":"e1"}'
    )
    assert fact.valid_from == date(2026, 10, 13)


def test_episode_requires_aware_source_time() -> None:
    with pytest.raises(ValidationError):
        Episode(
            episode_id="e1",
            user_id="u1",
            source_type="conversation",
            source_text="测试",
            recorded_at=datetime(2026, 10, 13),
            created_at=RECORDED,
        )


def test_edge_requires_supporting_fact() -> None:
    with pytest.raises(ValidationError):
        TemporalEdge(
            edge_id="edge_1",
            src_entity_id="user",
            relation="reading",
            dst_entity_id="paper_1",
            source_episode_id="e1",
            support_fact_ids=(),
        )


def test_decision_and_event_have_distinct_roles() -> None:
    decision = Decision(action=UpdateAction.CONFIRM, reason="时间不明确")
    assert decision.action is UpdateAction.CONFIRM
    event = UpdateEvent(
        action=UpdateAction.CONFIRM,
        reason="时间不明确",
        update_id="update_1",
        created_at=RECORDED,
        approved=False,
    )
    assert event.approved is False
