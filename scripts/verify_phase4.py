"""Replay manual synthetic facts and export offline temporal evidence graphs."""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path

from pydantic import AwareDatetime, Field

from temporal_memory.contracts import Episode, MemoryFact
from temporal_memory.contracts.graph import GraphFilter, PathQuery
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.graph import GraphProjector
from temporal_memory.graph.visualization import export_html
from temporal_memory.memory import IngestRequest, PolicyConfig, SemanticAnalysis
from temporal_memory.memory.manager import MemoryManager
from temporal_memory.reasoning import EvidenceReasoner, selected_edges, validate_path
from temporal_memory.storage import SQLiteStore


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "data/samples/phase4_graph.json"


class DemoRecord(StrictRecord):
    id: str
    recorded_at: AwareDatetime
    source_text: str
    subject: str
    predicate: str
    object: str
    modality: str
    condition: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    analysis: SemanticAnalysis = SemanticAnalysis()


class DemoFixture(StrictRecord):
    version: str
    user_id: str
    records: tuple[DemoRecord, ...] = Field(min_length=1)


def verify(output: Path):
    raw = FIXTURE.read_bytes()
    fixture = DemoFixture.model_validate_json(raw)
    with SQLiteStore() as store:
        manager = MemoryManager(store, PolicyConfig(single_valued_predicates=frozenset({"primary_research_direction"})))
        actions = []
        for record in fixture.records:
            episode = Episode(
                episode_id="phase4-episode-" + record.id, user_id=fixture.user_id, source_type="synthetic_manual",
                source_text=record.source_text, recorded_at=record.recorded_at, created_at=record.recorded_at,
            )
            fact = MemoryFact(
                fact_id="phase4-" + record.id, subject=record.subject, predicate=record.predicate,
                object=record.object, modality=record.modality, condition=record.condition,
                valid_from=record.valid_from, valid_to=record.valid_to, recorded_at=record.recorded_at,
                source_episode_id=episode.episode_id, status="current",
            )
            outcome = manager.ingest(IngestRequest(
                request_id="phase4-request-" + record.id, episode=episode, candidate=fact,
                analysis=record.analysis, processed_at=record.recorded_at + timedelta(minutes=1),
            ))
            actions.append(outcome.event.action.value)
        projector = GraphProjector(store)
        snapshot = projector.refresh(fixture.user_id)
        query = PathQuery(start="用户", target="世界模型论文甲", mode="date", day=date(2026, 10, 15))
        answer = EvidenceReasoner(snapshot).query(query)
        for path in answer.certain + answer.uncertain:
            validate_path(snapshot, query, path)
        output.mkdir(parents=True, exist_ok=True)
        export_html(snapshot, output / "graph.html", answer=answer)
        export_html(snapshot, output / "latest.html", selection=GraphFilter())
        export_html(snapshot, output / "history.html", selection=GraphFilter(mode="date", day=date(2026, 9, 10)))
        before = projector.refresh(fixture.user_id, known_at=fixture.records[0].recorded_at + timedelta(minutes=1))
        conditioned = EvidenceReasoner(snapshot).query(PathQuery(
            start="自动驾驶世界模型", target="科研申报甲", mode="date", day=date(2026, 10, 15), max_hops=1,
        ))
        confirmed_condition = EvidenceReasoner(snapshot).query(conditioned.query.model_copy(update={
            "satisfied_conditions": frozenset({"导师批准"}),
        }))
        checks = {
            "expected_actions": actions == ["ADD", "ADD", "ADD", "ADD", "ADD", "SUPERSEDE", "MERGE", "CONFIRM", "IGNORE"],
            "one_hop_certain": any(len(path.steps) == 1 for path in answer.certain),
            "two_hop_unknown_end": any(len(path.steps) == 2 for path in answer.uncertain),
            "condition_requires_verification": bool(conditioned.uncertain) and not conditioned.certain,
            "explicit_condition_can_be_checked": bool(confirmed_condition.certain),
            "merge_keeps_sources": any(len(edge.sources) == 2 for edge in snapshot.edges),
            "pending_ignored_excluded": not {"机器人", "面"} & {node.label for node in snapshot.nodes},
            "historical_date": [edge.revision.fact.object for edge in selected_edges(snapshot, GraphFilter(mode="date", day=date(2026, 9, 10)))] == ["NLP"],
            "past_knowledge_has_no_future_facts": len(before.edges) == 1 and not before.replacements,
            "latest_omits_retired": all(edge.revision.fact.retired_at is None for edge in selected_edges(snapshot, GraphFilter())),
        }
        import networkx
        from importlib.metadata import version
        report = {
            "execution_mode": "synthetic_manual_no_model", "dataset_version": fixture.version,
            "dataset_sha256": sha256(raw).hexdigest(), "actions": actions, "checks": checks,
            "integration_checks_passed": all(checks.values()), "snapshot": snapshot.model_dump(mode="json"),
            "answer": answer.model_dump(mode="json"), "conditional_answer": conditioned.model_dump(mode="json"),
            "dependencies": {"networkx": networkx.__version__, "pyvis": version("pyvis")},
            "model_quality_verified": False, "note": "Development function replay only, not Phase 5 evaluation.",
        }
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "runs/phase4")
    args = parser.parse_args()
    report = verify(args.output)
    print(json.dumps({"report": str(args.output / "report.json"), "html": str(args.output / "graph.html"),
                      "integration_checks_passed": report["integration_checks_passed"]}, ensure_ascii=False))
    return 0 if report["integration_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
