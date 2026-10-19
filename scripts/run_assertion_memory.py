"""Versioned ingestion diagnostics. Mock replay is the default; no .env is read.

This command does not run or rescore any P5 baseline. Inputs are public source
messages plus model replies, never expected answers or adjudication labels.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path

from temporal_memory.contracts import Episode
from temporal_memory.extraction.assertions import AssertionExtractor, CompatibilityAnalyzer
from temporal_memory.extraction.durable import DurableMemoryPipeline
from temporal_memory.extraction.structured import StructuredGenerator
from temporal_memory.memory.compatibility import CompatibilityMemoryManager
from temporal_memory.providers.base import ModelCallError
from temporal_memory.providers.config import load_settings
from temporal_memory.providers.mock import MockChatBackend
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.temporal.assertion_history import AssertionHistory


def run(config, input_path, output):
    payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
    if set(payload) - {"version", "description", "episodes", "mock_replies", "queries"}:
        raise ValueError("diagnostic inputs contain unexpected fields")
    if config.memory_protocol not in {"assertion-v2", "assertion-v3"}:
        raise ValueError("diagnostic command requires an explicit assertion protocol")
    episodes = [Episode.model_validate_json(json.dumps(item, ensure_ascii=False)) for item in payload["episodes"]]
    # Validate every source before creating output or sending any request.
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    with AssertionStore(output / "assertions.sqlite") as store:
        replies = [item if isinstance(item, str) else ModelCallError(**item) for item in payload["mock_replies"]]
        chat = MockChatBackend(replies)
        generator = StructuredGenerator(chat, max_attempts=config.max_attempts, detailed_feedback=True)
        if config.memory_protocol == "assertion-v3":
            from temporal_memory.extraction.layered import LayeredExtractor, LayeredMemoryPipeline
            from temporal_memory.memory.retention import RetentionAnalyzer, RetentionMemoryManager
            policy = type(config.policy).model_validate(config.policy.model_dump() | {"version": "assertion-retention-v3"})
            pipeline = LayeredMemoryPipeline(RetentionMemoryManager(store, policy),
                LayeredExtractor(generator, config.predicates, subjects=config.subjects,
                    entity_object_predicates=config.entity_object_predicates, object_kinds=config.object_kinds),
                RetentionAnalyzer(generator, policy))
        else:
            policy = type(config.policy).model_validate(config.policy.model_dump() | {"version": "assertion-compatible-v2"})
            pipeline = DurableMemoryPipeline(CompatibilityMemoryManager(store, policy),
                AssertionExtractor(generator, config.predicates, subjects=config.subjects), CompatibilityAnalyzer(generator, policy))
        events = []
        for source in episodes:
            try:
                outcomes = pipeline.process(source, processed_at=max(source.created_at, source.recorded_at))
                events.append({"episode_id": source.episode_id, "processing_status": "applied",
                               "outcomes": [o.model_dump(mode="json") for o in outcomes]})
            except Exception as error:
                events.append({"episode_id": source.episode_id, "processing_status": "failed",
                               "error_code": getattr(error, "code", type(error).__name__)})
        history = AssertionHistory(store, single_valued_predicates=config.policy.single_valued_predicates)
        queries = []
        for query in payload.get("queries", []):
            try:
                arguments = (query["user_id"], query["subject"], query["predicate"])
                cutoff = datetime.fromisoformat(query["known_as_of"])
                if query["kind"] == "latest_observation":
                    answer = history.latest_observation(*arguments, known_at=cutoff)
                elif query["kind"] == "history":
                    answer = history.at(*arguments, date.fromisoformat(query["valid_on"]), known_at=cutoff)
                else:
                    raise ValueError("unknown diagnostic query kind")
                queries.append({"query": query, "answer": answer.model_dump(mode="json")})
            except (ValueError, KeyError) as error:
                queries.append({"query": query, "error_code": "invalid_query", "error_type": type(error).__name__})
        users = sorted({source.user_id for source in episodes})
        report = {"version": "assertion-memory-diagnostics-v1", "mode": "mock",
            "formal_p5_score": False, "additional_real_model_calls": 0,
            "semantic_embedding_used": False, "mock_chat_calls": len(chat.calls),
            "events": events, "queries": queries,
            "accepted_facts": [f.model_dump(mode="json") for user in users for f in store.list_latest(user)],
            "assertions": [a.model_dump(mode="json") for user in users for a in store.assertions(user)],
            "attempts": [a.model_dump(mode="json") for user in users for a in store.attempts(user)],
            "processing_events": [e.model_dump(mode="json") for user in users for e in store.processing_events(user)]}
        if config.memory_protocol == "assertion-v3":
            report.update(version="assertion-memory-diagnostics-v2", memory_protocol="assertion-v3")
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="configs/assertion.runtime.v2.json")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    config = load_settings(args.config)
    report = run(config, args.input, args.output)
    print(json.dumps({"output": args.output, "mode": report["mode"], "events": len(report["events"]),
                      "queries": len(report["queries"]), "formal_p5_score": False}, ensure_ascii=False))


if __name__ == "__main__":
    main()
