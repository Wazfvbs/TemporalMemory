"""Run six deterministic, synthetic Phase 2 update examples without models."""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta, timezone

from temporal_memory.contracts import Episode, MemoryFact
from temporal_memory.memory import IngestRequest, MockSemanticAnalyzer, PolicyConfig, SemanticAnalysis
from temporal_memory.memory.manager import MemoryManager
from temporal_memory.storage import SQLiteStore


def replay(database: str = ":memory:") -> list[dict]:
    ids = ("add", "merge", "coexist", "confirm", "ignore", "supersede")
    analyzer = MockSemanticAnalyzer({
        "fact_add": SemanticAnalysis(),
        "fact_merge": SemanticAnalysis(),
        "fact_coexist": SemanticAnalysis(),
        "fact_confirm": SemanticAnalysis(),
        "fact_ignore": SemanticAnalysis(retain=False),
        "fact_supersede": SemanticAnalysis(
            intent="replace", target_fact_id="fact_add", evidence_text="明确改为",
        ),
    })
    config = PolicyConfig(single_valued_predicates=frozenset({"primary_research_direction"}))
    with SQLiteStore(database) as store:
        manager = MemoryManager(store, config)
        results = []
        for index, request_id in enumerate(ids):
            recorded_at = datetime(2026, 10, 15, index, tzinfo=timezone.utc)
            episode = Episode(
                episode_id="episode_" + request_id, user_id="demo-user", source_type="synthetic",
                source_text="明确改为世界模型" if request_id == "supersede" else "模拟课程演示",
                recorded_at=recorded_at, created_at=recorded_at,
            )
            candidate = MemoryFact(
                fact_id="fact_" + request_id, subject="demo-user",
                predicate="primary_research_direction",
                object="世界模型" if request_id in {"confirm", "supersede"} else "NLP",
                modality="future_plan" if request_id == "coexist" else "current_plan",
                valid_from=(date(2026, 11, 1) if request_id == "coexist" else
                            date(2026, 10, 15) if request_id == "supersede" else date(2026, 9, 1)),
                recorded_at=recorded_at, status="current", source_episode_id=episode.episode_id,
            )
            request = IngestRequest(
                request_id="demo-" + request_id, episode=episode, candidate=candidate,
                analysis=analyzer.analyze(candidate, store.list_latest("demo-user")),
                processed_at=recorded_at + timedelta(minutes=1),
                resolves_request_id="demo-confirm" if request_id == "supersede" else None,
            )
            outcome = manager.ingest(request)
            results.append({
                "request_id": request.request_id, "action": outcome.event.action.value,
                "accepted_fact_id": outcome.accepted_fact_id,
            })
        return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=":memory:", help="Optional SQLite file; default is in memory")
    args = parser.parse_args()
    print(json.dumps(replay(args.database), ensure_ascii=False, indent=2))
