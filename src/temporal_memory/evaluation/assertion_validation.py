"""One bounded, blind-only assertion-v2 development validation.

Uses production ingestion unchanged. B0 shares extraction, B2/Ours share writes;
the new assertion-history view is a separate diagnostic, never a baseline bonus.
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from time import perf_counter
from typing import Literal
from zipfile import ZipFile, ZIP_DEFLATED

from pydantic import Field

from temporal_memory.contracts import Episode
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.evaluation.data import ArchiveDataset
from temporal_memory.evaluation.experiment import (
    VARIANTS, answer_case, append_candidates, checkpoint_state, failure_status,
)
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.pilot import freeze_repair_runtime, write_json
from temporal_memory.evaluation.protocol import ADAPTER_VERSION, parse_query
from temporal_memory.evaluation.telemetry import CallLedger, CachedChat, CachedEmbedding
from temporal_memory.extraction.assertions import AssertionExtractor, CompatibilityAnalyzer
from temporal_memory.extraction.durable import DurableMemoryPipeline
from temporal_memory.extraction.layered import LayeredExtractor, LayeredMemoryPipeline
from temporal_memory.extraction.llm import ExtractedCandidate, ExtractedEpisode
from temporal_memory.extraction.pipeline import PipelineError
from temporal_memory.extraction.structured import StructuredGenerator
from temporal_memory.memory.compatibility import CompatibilityMemoryManager
from temporal_memory.memory.retention import RetentionAnalyzer, RetentionMemoryManager
from temporal_memory.providers.base import ModelCallError
from temporal_memory.providers.config import RuntimeSettings, build_backends, load_env_settings, load_settings
from temporal_memory.retrieval.dense import DenseSemanticRetriever
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.temporal.assertion_history import AssertionHistory


class AssertionValidationConfig(StrictRecord):
    version: Literal["phase5-assertion-live-validation-v1"]
    archive_sha256: Literal["09bcdb380315288bc4f77a8eaa87c8834aa9db838916773bb5385d6accc3c369"]
    split: Literal["dev"]
    scenario_ids: tuple[Literal["TM-S1-001"], Literal["TM-S2-001"], Literal["TM-S6-001"]]
    fact_budget: Literal[3]
    context_chars: Literal[8000]
    max_actual_calls: int = Field(ge=1, le=80)
    max_api_failures: int = Field(ge=1, le=6)
    max_wall_seconds: int = Field(ge=1, le=1800)
    max_attempts: Literal[2]
    timeout_seconds: float = Field(gt=0, le=90)
    formal_experiment: Literal[False]
    price_configuration: None = None
    authorization: Literal["真实验证"]
    authorization_date: Literal["2026-10-19"]


class LayeredValidationConfig(AssertionValidationConfig):
    version: Literal["phase5-layered-live-validation-v1"]
    authorization: Literal["真实测试"]


def validation_config(payload):
    model = (LayeredValidationConfig if json.loads(payload).get("version") == "phase5-layered-live-validation-v1"
             else AssertionValidationConfig)
    return model.model_validate_json(payload)


class CapturingExtractor(AssertionExtractor):
    def __init__(self, *args, ledger, **kwargs):
        super().__init__(*args, **kwargs)
        self.ledger, self.extraction = ledger, None

    def extract(self, episode):
        with self.ledger.scope("extraction"):
            self.extraction = super().extract(episode)
        return self.extraction


class MeteredAnalyzer(CompatibilityAnalyzer):
    def __init__(self, *args, ledger):
        super().__init__(*args)
        self.ledger = ledger

    def analyze(self, *args):
        with self.ledger.scope("relations"):
            return super().analyze(*args)


class CapturingLayeredExtractor(LayeredExtractor):
    def __init__(self, *args, ledger, **kwargs):
        super().__init__(*args, **kwargs)
        self.ledger, self.extraction = ledger, None

    def extract(self, episode):
        with self.ledger.scope("extraction"):
            self.extraction = super().extract(episode)
        return self.extraction


class MeteredRetentionAnalyzer(RetentionAnalyzer):
    def __init__(self, *args, ledger):
        super().__init__(*args)
        self.ledger = ledger

    def analyze(self, *args):
        with self.ledger.scope("relations"):
            return super().analyze(*args)


def source_only_extraction(extraction):
    """Same scoped extraction gates as production, without relation decisions.

    Model outputs remain unchanged. In particular B0 cannot consume a negative
    or hypothetical statement as a positive fact just because it is append-only.
    """
    candidates = []
    for item in extraction.candidates:
        raw = item.raw
        blocked = ((item.uncertain and set(raw.uncertainty_dimensions) != {"time"})
                   or raw.polarity != "affirmed" or raw.modality == "hypothesis"
                   or bool(set(raw.uncertainty_dimensions) & {"content", "condition", "modality"}))
        candidates.append(ExtractedCandidate(item.fact, item.evidence, blocked))
    return ExtractedEpisode(tuple(candidates), extraction.attempts)


def assertion_view(store, user, case, config):
    query, citations = case.model_input()
    spec = parse_query(query)
    if spec.operation != "scalar" or spec.predicate not in config.policy.single_valued_predicates:
        return {"query_id": case.query_id, "status": "not_applicable", "reason": "bounded_single_value_assertion_view_only"}
    history = AssertionHistory(store, single_valued_predicates=config.policy.single_valued_predicates,
                               evidence_budget=3, context_char_budget=8000)
    if query.valid_at is None:
        answer = history.latest_observation(user, spec.subject, spec.predicate, known_at=query.known_as_of)
    else:
        answer = history.at(user, spec.subject, spec.predicate, query.valid_at, known_at=query.known_as_of)
    if not set(answer.evidence_episode_ids) <= citations.keys():
        raise ValueError("assertion view cites future or foreign evidence")
    return {"query_id": case.query_id, "status": "diagnostic_only", "answer": answer.model_dump(mode="json"),
            "evidence_event_ids": [citations[eid] for eid in answer.evidence_episode_ids],
            "shared_versioned_feature": True, "included_in_baseline_prediction": False}


def run_assertion_scenario(row, config, embedding, *, output, ledger, chat, fact_budget=3, context_chars=8000, smoke_first=False):
    cases = requests_from_scenario(row)  # strict blind-input allowlist
    opaque = {e["event_id"]: "ev_" + sha256(e["event_id"].encode()).hexdigest()[:24] for e in row["events"]}
    user = "actor_" + sha256(row["scenario_id"].encode()).hexdigest()[:16]
    source_map = {value: key for key, value in opaque.items()}
    by_checkpoint = {}
    for cp in row["checkpoints"]:
        by_checkpoint.setdefault(cp["after_event_id"], []).append(cp["checkpoint_id"])
    predictions, retrieval = {v: [] for v in VARIANTS}, {v: [] for v in VARIANTS}
    states, writes, views, events = [], [], [], []
    failures = {"B0": [], "B2": []}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    dense = DenseSemanticRetriever(embedding, top_k=10000, query_instruction=config.query_instruction)
    with AssertionStore(output / "versioned.sqlite3") as store, AssertionStore(output / "append.sqlite3") as append:
        layered = config.memory_protocol == "assertion-v3"
        policy = type(config.policy).model_validate(config.policy.model_dump() | {
            "version": "assertion-retention-v3" if layered else "assertion-compatible-v2"})
        manager = RetentionMemoryManager(store, policy) if layered else CompatibilityMemoryManager(store, policy)
        for raw_event in row["events"]:
            ledger.check()
            started = perf_counter()
            instant = datetime.fromisoformat(raw_event["recorded_at"])
            episode = Episode(episode_id=opaque[raw_event["event_id"]], user_id=user, source_type="synthetic_dev",
                              source_text=raw_event["text"], recorded_at=instant, created_at=instant)
            # Common source retention is not a contribution of graph retrieval.
            with append.transaction():
                append.add_episode(episode)
            generator = StructuredGenerator(chat, max_attempts=config.max_attempts, detailed_feedback=True)
            if layered:
                extractor = CapturingLayeredExtractor(generator, config.predicates, subjects=config.subjects, ledger=ledger,
                    entity_object_predicates=config.entity_object_predicates, object_kinds=config.object_kinds)
                analyzer = MeteredRetentionAnalyzer(generator, policy, ledger=ledger)
            else:
                subjects = ("user", *dict.fromkeys(re.findall(r'[“"]([^”"]+)[”"]', episode.source_text)))
                extractor = CapturingExtractor(generator, config.predicates, subjects=subjects, ledger=ledger)
                analyzer = MeteredAnalyzer(generator, policy, ledger=ledger)
            pipeline_type = LayeredMemoryPipeline if layered else DurableMemoryPipeline
            pipeline = pipeline_type(manager, extractor, analyzer,
                DenseSemanticRetriever(embedding, top_k=config.top_k, query_instruction=config.query_instruction))
            error = None
            attempts_before = len(store.attempts(user))
            try:
                with ledger.scope("write_retrieval"):
                    outcomes = pipeline.process(episode, processed_at=instant)
                for outcome in outcomes:
                    request = store.get_request(outcome.event.update_id)
                    writes.append({"event_id": raw_event["event_id"], "request": request.model_dump(mode="json"),
                                   "outcome": outcome.model_dump(mode="json")})
            except (PipelineError, ModelCallError) as exc:
                attempts = getattr(exc, "attempts", ())
                code = attempts[-1].status if attempts and exc.code == "model_output_rejected" else exc.code
                error = (failure_status(code), code)
                failures["B2"].append((episode.episode_id, error))
                writes.append({"event_id": raw_event["event_id"], "status": error[0], "error_code": code,
                               "attempts": [a.model_dump(mode="json") for a in attempts]})
            # Mirror source assertions, not B2 decisions or revisions, into B0.
            with append.transaction():
                for assertion in store.assertions(user):
                    if assertion.episode_id == episode.episode_id:
                        append.add_assertion(assertion)
            if extractor.extraction is not None:
                append_candidates(append, episode, source_only_extraction(extractor.extraction), config)
            else:
                failures["B0"].append((episode.episode_id, error or ("system_error", "missing_extraction")))
            events.append({"event_id": raw_event["event_id"], "elapsed_ms": (perf_counter() - started) * 1000,
                "status": "failed" if error else "processed", "error_code": error[1] if error else None,
                "source_retained_B0": append.get_episode(episode.episode_id) is not None,
                "source_retained_versioned": store.get_episode(episode.episode_id) is not None,
                "attempts": [a.model_dump(mode="json") for a in store.attempts(user)[attempts_before:]]})
            if layered:
                valid = [a for a in events[-1]["attempts"] if a["trace"]["task"] == "extraction" and a["trace"]["status"] == "valid"]
                notes = valid[-1]["diagnostics"] if valid else {}
                events[-1].update(extraction_status=("partial" if notes.get("rejected_items") else "complete") if valid else "rejected",
                    quarantined_items=notes.get("rejected_items", []), accepted_items=notes.get("accepted_items", 0))
            write_json(output / "event-progress.json", events)
            print(json.dumps({"event": raw_event["event_id"], "status": events[-1]["status"],
                              "actual_calls": len(ledger.calls)}, ensure_ascii=False), flush=True)
            if smoke_first and len(events) == 1:
                if error or extractor.extraction is None or not extractor.extraction.candidates:
                    raise ModelCallError("initial_assertion_smoke_failed")
                write_json(output / "smoke.json", {"status": "passed", "event_id": raw_event["event_id"],
                    "valid_extractions": len(extractor.extraction.candidates), "actual_calls": len(ledger.calls)})
            for cp_id in by_checkpoint.get(raw_event["event_id"], []):
                state = checkpoint_state(store, user)
                shared = sha256(json.dumps(state, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                states.append({"checkpoint_id": cp_id, "after_event_id": raw_event["event_id"],
                    "B0": checkpoint_state(append, user), "versioned": state,
                    "write_state_sha256": {variant: shared for variant in VARIANTS if variant != "B0"}})
                for case in (case for case in cases if case.checkpoint_id == cp_id):
                    visible = {e.event_id for e in case.model_input()[0].available_evidence}
                    for variant in VARIANTS:
                        failed = next((failure for eid, failure in failures["B0" if variant == "B0" else "B2"] if eid in visible), None)
                        with ledger.scope("query_retrieval:" + variant):
                            prediction, trace = answer_case(append if variant == "B0" else store, user, case, variant, dense,
                                fact_budget=fact_budget, context_chars=context_chars, failure=failed)
                        predictions[variant].append(prediction)
                        retrieval[variant].append(trace)
                    views.append(assertion_view(store, user, case, config))
        assertions = [a.model_dump(mode="json") for a in store.assertions(user)]
        attempts = [a.model_dump(mode="json") for a in store.attempts(user)]
        processing = [e.model_dump(mode="json") for e in store.processing_events(user)]
    return {"scenario_id": row["scenario_id"], "source_map": source_map, "states": states, "writes": writes,
            "predictions": predictions, "retrieval": retrieval, "events": events, "assertions": assertions,
            "model_attempts": attempts, "processing_events": processing, "assertion_views": views}


def run_validation(*, root, config_path, runtime_path, env_file, output, chat_backend=None, embedding_backend=None):
    root, output = Path(root).resolve(), Path(output).resolve()
    validation = validation_config(Path(config_path).read_bytes())
    if output.exists() or not output.is_relative_to(root / "runs"):
        raise ValueError("validation output must be a new directory under runs")
    dataset = ArchiveDataset(root / "data/TemporalMemory-Eval-v0.1.0.zip")
    if dataset.sha256 != validation.archive_sha256:
        raise ValueError("dataset differs from the frozen source")
    rows = {r["scenario_id"]: r for r in dataset.rows("blind", "dev")}
    for sid in validation.scenario_ids:
        requests_from_scenario(rows[sid])
    config = freeze_repair_runtime(load_env_settings(env_file, load_settings(runtime_path)))
    expected_protocol = "assertion-v3" if isinstance(validation, LayeredValidationConfig) else "assertion-v2"
    if config.memory_protocol != expected_protocol:
        raise ValueError("validation contract and runtime protocol must agree")
    values = config.model_dump()
    values.update(chat=config.chat.model_copy(update={"timeout_seconds": validation.timeout_seconds}),
                  embedding=config.embedding.model_copy(update={"timeout_seconds": validation.timeout_seconds}),
                  max_attempts=validation.max_attempts)
    config = RuntimeSettings.model_validate(values)
    old_report = json.loads((root / "experiments/reports/phase5_assertion_repairs_v1.json").read_bytes())
    historical = dict(old_report["historical_input_sha256"])
    if isinstance(validation, LayeredValidationConfig):
        layered_lock = json.loads((root / "experiments/reports/phase5_layered_repairs_inputs_v1.json").read_bytes())
        if any(sha256((root / name).read_bytes()).hexdigest() != value for name, value in layered_lock.items()):
            raise ValueError("layered historical inputs changed before validation")
        historical.update(layered_lock)
    for folder in ("experiments/reports", "experiments/annotations", "experiments/fixtures/assertion_v2", "experiments/fixtures/assertion_v3"):
        historical.update({p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest() for p in (root / folder).glob("*.json")})
    if any(sha256((root / name).read_bytes()).hexdigest() != value for name, value in old_report["historical_input_sha256"].items()):
        raise ValueError("historical inputs changed before validation")
    if any(sha256((root / name).read_bytes()).hexdigest() != value for name, value in historical.items()):
        raise ValueError("frozen historical artifacts changed before validation")
    sources = [*root.glob("src/temporal_memory/**/*.py"), root / "scripts/run_assertion_validation.py", Path(config_path), Path(runtime_path), root / "pyproject.toml"]
    hashes = {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest() for p in sources}
    output.mkdir(parents=True)
    write_json(output / "historical-inputs.json", historical)
    write_json(output / "blind-inputs.json", [rows[sid] for sid in validation.scenario_ids])
    frozen = {"version": validation.version, "started_at": datetime.now(timezone.utc).isoformat(),
        "execution_mode": "live", "pilot": validation.model_dump(mode="json"), "runtime": config.model_dump(mode="json"),
        "adapter_version": ADAPTER_VERSION, "code_sha256": hashes, "formal_experiment": False, "cost": None,
        "baseline_definitions_changed": False, "assertion_views_included_in_baseline_prediction": False,
        "timestamp_scope": "synthetic dev arrival timestamps are the shared simulated knowledge axis; actual wall times are in the call journal",
        "regression_scope": {"single_run_only": True, "paired_causal_comparison": False, "validation_test_authorized": False}}
    write_json(output / "configuration.json", frozen)  # before network access
    with ZipFile(output / "source_snapshot.zip", "w", ZIP_DEFLATED) as archive:
        for path in sources:
            archive.write(path, path.relative_to(root).as_posix())
    if chat_backend is None and embedding_backend is None:
        chat_backend, embedding_backend = build_backends(config)
    elif chat_backend is None or embedding_backend is None:
        raise ValueError("inject both offline backends or neither")
    ledger = CallLedger(max_calls=validation.max_actual_calls, max_failures=validation.max_api_failures,
        max_seconds=validation.max_wall_seconds, journal=output / "calls.jsonl")
    chat, embedding = CachedChat(chat_backend, ledger), CachedEmbedding(embedding_backend, ledger)
    completed, terminal_error = [], None
    try:
        for sid in validation.scenario_ids:
            trace = run_assertion_scenario(rows[sid], config, embedding, output=output / sid,
                ledger=ledger, chat=chat, fact_budget=validation.fact_budget, context_chars=validation.context_chars,
                smoke_first=sid == validation.scenario_ids[0])
            predictions = trace.pop("predictions")
            for variant in VARIANTS:
                with (output / f"{variant}.jsonl").open("a", encoding="utf-8") as stream:
                    stream.writelines(p.model_dump_json() + "\n" for p in predictions[variant])
            write_json(output / sid / "trace.json", trace)
            completed.append(sid)
    except Exception as error:
        terminal_error = getattr(error, "code", type(error).__name__)
        raise
    finally:
        write_json(output / "run.json", {"completed_scenarios": completed, "actual_calls": len(ledger.calls),
            "calls": [c.model_dump(mode="json") for c in ledger.calls], "cache_hits": ledger.cache_hits,
            "finished_at": datetime.now(timezone.utc).isoformat(), "terminal_error": terminal_error,
            "formal_experiment": False, "cost": None})
    if any(sha256((root / name).read_bytes()).hexdigest() != value for name, value in historical.items()):
        raise ValueError("historical inputs changed during validation")
    return {"output": output.as_posix(), "completed_scenarios": completed, "actual_calls": len(ledger.calls)}
