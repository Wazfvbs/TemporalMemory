from datetime import date, datetime, timedelta, timezone

import pytest

from temporal_memory.contracts import Episode, MemoryFact
from temporal_memory.memory import IngestRequest, PolicyConfig, SemanticAnalysis
from temporal_memory.memory.manager import MemoryManager
from temporal_memory.storage import SQLiteStore


@pytest.fixture
def episode_factory():
    def make(episode_id="e1", **changes):
        data = dict(
            episode_id=episode_id, user_id="u1", source_type="mock",
            source_text="模拟对话", recorded_at=datetime(2026, 10, 15, tzinfo=timezone.utc),
            created_at=datetime(2026, 10, 15, tzinfo=timezone.utc),
        )
        return Episode.model_validate(data | changes)
    return make


@pytest.fixture
def fact_factory():
    def make(fact_id="f1", **changes):
        data = dict(
            fact_id=fact_id, subject="user", predicate="primary_research_direction",
            object="NLP", modality="current_plan", valid_from=date(2026, 9, 1),
            recorded_at=datetime(2026, 10, 15, tzinfo=timezone.utc),
            status="current", source_episode_id="e1",
        )
        return MemoryFact.model_validate(data | changes)
    return make


@pytest.fixture
def request_factory(episode_factory, fact_factory):
    def make(
        request_id="r1", *, offset=0, source_text="模拟对话", analysis=None,
        user_id="u1", resolves_request_id=None, **changes,
    ):
        recorded_at = datetime(2026, 10, 15, tzinfo=timezone.utc) + timedelta(hours=offset)
        episode = episode_factory(
            "episode_" + request_id, user_id=user_id, source_text=source_text,
            recorded_at=recorded_at, created_at=recorded_at,
        )
        fact = fact_factory(
            "fact_" + request_id, source_episode_id=episode.episode_id,
            recorded_at=recorded_at, **changes,
        )
        return IngestRequest(
            request_id=request_id, episode=episode, candidate=fact,
            analysis=analysis or SemanticAnalysis(),
            processed_at=recorded_at + timedelta(minutes=1),
            resolves_request_id=resolves_request_id,
        )
    return make


@pytest.fixture
def manager():
    with SQLiteStore() as store:
        yield MemoryManager(store, PolicyConfig(
            single_valued_predicates=frozenset({"primary_research_direction"}),
            multi_valued_predicates=frozenset({"interest"}),
        ))
