"""Primary state-v1 command: offline Mock ingestion plus audited state queries.

No .env, HTTP backend or gold is read. Model payloads remain assertion-v3.
Episode times are replayed evidence clocks; annotations/decisions use today's
actual clock, so historical queries must explicitly be retrospective reanalysis.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from temporal_memory.contracts import Episode
from temporal_memory.contracts.temporal import TemporalRequest
from temporal_memory.providers.config import load_settings
from temporal_memory.providers.mock import MockChatBackend
from temporal_memory.providers.state import build_state_pipeline
from temporal_memory.storage.state import StateStore


def run(config, input_path, output):
    payload = json.loads(Path(input_path).read_text(encoding="utf-8"))
    if set(payload) - {"version", "description", "episodes", "mock_replies", "queries"}:
        raise ValueError("state input has unexpected fields")
    episodes = tuple(Episode.model_validate_json(json.dumps(e, ensure_ascii=False)) for e in payload["episodes"])
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    with StateStore(output / "state.sqlite3") as store:
        backend = MockChatBackend(payload["mock_replies"])
        pipeline = build_state_pipeline(store, config, backend)
        events, queries = [], []
        for episode in episodes:
            try:
                outcomes = pipeline.process(episode, processed_at=max(episode.created_at, episode.recorded_at))
                events.append(dict(episode_id=episode.episode_id, status="applied",
                                   storage_operations=[o.model_dump(mode="json") for o in outcomes]))
            except Exception as error:
                events.append(dict(episode_id=episode.episode_id, status="failed", error_type=type(error).__name__))
        for raw in payload.get("queries", []):
            try:
                fields = {"evaluated_at": store.now().isoformat()} | raw
                query = TemporalRequest.model_validate_json(json.dumps(fields, ensure_ascii=False))
                decision = pipeline.manager.query_state(query)
                queries.append(dict(status="ok", decision=decision.model_dump(mode="json")))
            except (ValueError, KeyError) as error:
                queries.append(dict(status="invalid_query", error_type=type(error).__name__))
        users = sorted({e.user_id for e in episodes})
        report = dict(version="state-memory-run-v1", mode="mock_reanalysis", new_model_calls=0,
            mock_chat_calls=len(backend.calls), formal_experiment=False, events=events, queries=queries,
            decisions=[d.model_dump(mode="json") for u in users for d in store.decisions(u)],
            assertions=[a.model_dump(mode="json") for u in users for a in store.assertions(u)],
            annotations=[a.model_dump(mode="json") for u in users for a in store.annotations(u, evaluated_at=store.now())],
            legacy_fact_projection=[f.model_dump(mode="json") for u in users for f in store.list_latest(u)])
        with (output / "report.json").open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="configs/assertion.runtime.v3.json")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    report = run(load_settings(args.config), args.input, args.output)
    print(json.dumps({k: report[k] for k in ("version", "mode", "new_model_calls", "mock_chat_calls")}))


if __name__ == "__main__":
    main()
