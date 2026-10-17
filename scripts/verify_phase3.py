"""Run synthetic Chinese integration cases; explicitly choose mock or live config."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from temporal_memory.contracts import Episode
from temporal_memory.extraction.llm import ExtractedMemory, make_candidate
from temporal_memory.extraction.pipeline import PipelineError
from temporal_memory.providers.base import ModelCallError
from temporal_memory.providers.config import build_backends, build_pipeline, load_env_settings, load_settings
from temporal_memory.providers.mock import MockChatBackend, MockEmbeddingBackend
from temporal_memory.retrieval.dense import fact_text
from temporal_memory.retrieval.smoke import RetrievalCases, retrieval_smoke
from temporal_memory.storage import SQLiteStore


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "data/samples/phase3_retrieval.json"


def episodes(run_id):
    texts = [
        "从2026年9月1日起，我计划主要研究NLP。",
        "从2026年10月15日起，我明确把主要研究方向改为自动驾驶世界模型。",
    ]
    return tuple(Episode(
        episode_id=f"{run_id}-{index}", user_id=run_id, source_type="synthetic",
        source_text=text, recorded_at=datetime(2026, 10, 15, index, tzinfo=timezone.utc),
        created_at=datetime(2026, 10, 15, index, tzinfo=timezone.utc),
    ) for index, text in enumerate(texts))


def mock_backends(config, sources):
    memories = [ExtractedMemory(
        subject="user", predicate="primary_research_direction", object=value,
        modality="current_plan", condition=None, evidence_text=source.source_text,
        start_expression=expression, end_expression=None, uncertain=False,
    ) for source, value, expression in zip(sources, ["NLP", "自动驾驶世界模型"], ["2026年9月1日", "2026年10月15日"])]
    facts = [make_candidate(source, memory, 0).fact for source, memory in zip(sources, memories)]
    replies = [
        json.dumps({"memories": [memories[0].model_dump()]}, ensure_ascii=False),
        json.dumps({"intent": "assert", "retain": True, "uncertain": False,
                    "target_fact_id": None, "evidence_text": None, "relations": []}),
        json.dumps({"memories": [memories[1].model_dump()]}, ensure_ascii=False),
        json.dumps({"intent": "replace", "retain": True, "uncertain": False,
                    "target_fact_id": facts[0].fact_id, "evidence_text": "明确把主要研究方向改为自动驾驶世界模型",
                    "relations": [{"fact_id": facts[0].fact_id, "relation": "different"}]}, ensure_ascii=False),
    ]
    # Engineered fixture vectors test plumbing only, never model quality.
    cases = RetrievalCases.model_validate_json(CASES.read_bytes())
    documents = list(cases.documents)
    basis = {key: tuple(float(i == index) for i in range(len(documents)))
             for index, key in enumerate(documents)}
    vectors = {text: basis[key] for key, text in cases.documents.items()}
    for query in cases.queries:
        vectors[(config.query_instruction or "") + query.text] = basis[query.relevant_ids[0]]
    vectors[(config.query_instruction or "") + fact_text(facts[1])] = basis[documents[0]]
    vectors[fact_text(facts[0])] = basis[documents[0]]
    return MockChatBackend(replies), MockEmbeddingBackend(vectors)


def verify(config, chat, embedding, *, database, run_id):
    sources = episodes(run_id)
    report = {
        "run_id": run_id, "execution_mode": "mock" if chat.info.is_mock or embedding.info.is_mock else "live",
        "model_quality_verified": False, "runtime_configuration": config.model_dump(mode="json"),
        "chat_model": chat.info.model_dump(mode="json"), "embedding_model": embedding.info.model_dump(mode="json"),
        "cases": [],
    }
    with SQLiteStore(database) as store:
        pipeline = build_pipeline(store, config, chat, embedding)
        for source in sources:
            try:
                prepared = pipeline.prepare(source, processed_at=source.created_at + timedelta(minutes=1))
                outcomes = pipeline.apply(prepared)
                report["cases"].append({
                    "episode_id": source.episode_id, "status": "validated_and_applied",
                    "memory_count": len(prepared.requests),
                    "prepared": prepared.model_dump(mode="json"),
                    "actions": [outcome.event.action.value for outcome in outcomes],
                })
            except PipelineError as error:
                report["cases"].append({
                    "episode_id": source.episode_id, "status": "rejected", "error_code": error.code,
                    "attempts": [item.model_dump(mode="json") for item in error.attempts],
                })
            except (ValueError, ModelCallError):
                report["cases"].append({"episode_id": source.episode_id, "status": "rejected", "error_code": "apply_or_configuration_failed"})
        try:
            report["retrieval"] = retrieval_smoke(pipeline.retriever, CASES)
        except ModelCallError as error:
            report["retrieval"] = {"status": "failed", "error_code": error.code}
        report["accepted_fact_count"] = len(pipeline.manager.accepted(run_id))
    report["schema_checks_passed"] = (
        all(case["status"] == "validated_and_applied" and case["memory_count"] > 0 for case in report["cases"])
        and report["retrieval"].get("status") != "failed"
    )
    expected = [("NLP", "2026-09-01", ["ADD"]), ("自动驾驶世界模型", "2026-10-15", ["SUPERSEDE"])]
    report["functional_examples_match"] = all(
        case.get("actions") == actions and case.get("memory_count") == 1
        and case["prepared"]["requests"][0]["candidate"]["object"] == obj
        and case["prepared"]["requests"][0]["candidate"]["valid_from"] == start
        and case["prepared"]["requests"][0]["candidate"]["modality"] == "current_plan"
        for case, (obj, start, actions) in zip(report["cases"], expected)
    )
    report["integration_checks_passed"] = report["schema_checks_passed"] and report["functional_examples_match"]
    report["note"] = ("Mock fixtures validate engineering only; live results remain pending." if report["execution_mode"] == "mock"
                      else "Development smoke only; model revision is supplied by configuration, not weight attestation. Phase 5 quality evaluation remains separate.")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--mock", action="store_true")
    group.add_argument("--config", type=Path)
    group.add_argument("--env-file", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "runs/phase3-report.json")
    parser.add_argument("--database", default=":memory:")
    args = parser.parse_args()
    run_id = "phase3-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    try:
        config = load_settings(args.config or ROOT / "configs/phase3.example.json")
        if args.env_file:
            config = load_env_settings(args.env_file, config)
        chat, embedding = mock_backends(config, episodes(run_id)) if args.mock else build_backends(config)
        report = verify(config, chat, embedding, database=args.database, run_id=run_id)
    except (ValueError, ModelCallError) as error:
        report = {"run_id": run_id, "execution_mode": "mock" if args.mock else "live",
                  "integration_checks_passed": False, "error_code": "provider_configuration_failed"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(args.output), "mode": report["execution_mode"],
                      "integration_checks_passed": report["integration_checks_passed"]}, ensure_ascii=False))
    return 0 if report["integration_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
