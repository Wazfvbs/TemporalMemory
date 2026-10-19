"""Hard-limited, blind-only development experiment orchestration."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from typing import Literal
from zipfile import ZipFile, ZIP_DEFLATED

from pydantic import Field, model_validator

from temporal_memory.contracts.models import StrictRecord
from temporal_memory.evaluation.data import ArchiveDataset, strict_loads
from temporal_memory.evaluation.experiment import VARIANTS, run_scenario
from temporal_memory.evaluation.protocol import ADAPTER_VERSION
from temporal_memory.evaluation.telemetry import CallLedger, CachedChat, CachedEmbedding, FixtureEmbedding
from temporal_memory.providers.config import build_backends, load_env_settings, load_settings, RuntimeSettings


class PilotConfig(StrictRecord):
    version: str
    archive_sha256: str
    split: Literal["dev"]
    scenario_ids: tuple[str, ...] = Field(min_length=5, max_length=10)
    fact_budget: int = Field(ge=1, le=20)
    context_chars: int = Field(ge=500, le=32000)
    max_actual_calls: int = Field(ge=1, le=200)
    max_api_failures: int = Field(ge=1, le=8)
    max_wall_seconds: int = Field(ge=1, le=1800)
    max_attempts: int = Field(ge=1, le=2)
    timeout_seconds: float = Field(gt=0, le=90)
    formal_experiment: Literal[False]
    price_configuration: None = None

    @model_validator(mode="after")
    def unique_scenarios(self):
        if len(set(self.scenario_ids)) != len(self.scenario_ids):
            raise ValueError("pilot scenario IDs must be unique")
        return self


class RepairRegressionConfig(PilotConfig):
    """One authorized three-scene run; the general pilot still requires 5–10."""

    version: Literal["phase5-repair-live-regression-v1"]
    scenario_ids: tuple[Literal["TM-S1-001"], Literal["TM-S2-001"], Literal["TM-S6-001"]]
    fact_budget: Literal[3]
    context_chars: Literal[8000]
    max_actual_calls: int = Field(ge=1, le=80)
    max_api_failures: int = Field(ge=1, le=6)
    authorization: Literal["开始真实回归"]
    authorization_date: Literal["2026-10-19"]


def freeze_repair_runtime(config):
    """Pin the same settings for all variants, preserving in-memory credentials."""
    if (config.chat.model_id, config.embedding.model_id) != ("Qwen/Qwen3.5-35B-A3B", "BAAI/bge-m3"):
        raise ValueError("repair regression requires the previously agreed Qwen/BGE model IDs")
    raw = config.model_dump()
    raw.update(chat=config.chat, embedding=config.embedding,
               generation={"temperature": 0.0, "max_tokens": 4096, "seed": 0,
                           "response_mode": "json_schema", "enable_thinking": False})
    return RuntimeSettings.model_validate(raw)


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def run_pilot(*, root, archive, source_lock, pilot_path, runtime_path, fixture_path, output, mode, env_file=None,
              repair_regression=False):
    root, output = Path(root).resolve(), Path(output).resolve()
    if mode not in {"structured", "live"}:
        raise ValueError("explicit structured or live mode required")
    if output.exists():
        raise ValueError("experiment output must be a new directory; previous runs are immutable")
    protected = [Path(p).resolve() for p in (archive, source_lock, pilot_path, runtime_path, fixture_path, env_file) if p]
    if any(output == p or output in p.parents for p in protected) or any(output.is_relative_to(root / p) for p in ("data", "src", "docs", "configs", "experiments", ".venv", ".git")):
        raise ValueError("output must not overwrite project inputs or source")
    if repair_regression and mode != "live":
        raise ValueError("authorized repair regression uses live mode only")
    config_type = RepairRegressionConfig if repair_regression else PilotConfig
    pilot = config_type.model_validate_json(Path(pilot_path).read_bytes())
    dataset = ArchiveDataset(archive)
    lock = strict_loads(Path(source_lock).read_bytes())
    if dataset.sha256 != pilot.archive_sha256 or dataset.sha256 != lock["archive_sha256"]:
        raise ValueError("pilot source differs from audited archive")
    # This process never reads data/*, expected, or oracle annotations.
    rows = {r["scenario_id"]: r for r in dataset.rows("blind", "dev")}
    if not set(pilot.scenario_ids) <= rows.keys():
        raise ValueError("pilot contains a missing or non-dev scenario")
    fixture = None
    if mode == "structured":
        fixture = strict_loads(Path(fixture_path).read_bytes())
        if fixture["archive_sha256"] != dataset.sha256:
            raise ValueError("manual input fixture source mismatch")
        required = {e["event_id"] for sid in pilot.scenario_ids for e in rows[sid]["events"]}
        if not required <= fixture["events"].keys():
            raise ValueError("manual input fixture does not cover selected scenarios")
    config = load_settings(runtime_path)
    if mode == "live":
        if env_file is None:
            raise ValueError("live pilot requires an explicit env file")
        config = load_env_settings(env_file, config)
        if repair_regression:
            config = freeze_repair_runtime(config)
        # Bound retries/timeout and use the already verified non-thinking mode.
        raw = config.model_dump()
        raw["chat"] = config.chat.model_dump() | {"api_key": config.chat.api_key, "timeout_seconds": pilot.timeout_seconds}
        raw["embedding"] = config.embedding.model_dump() | {"api_key": config.embedding.api_key, "timeout_seconds": pilot.timeout_seconds}
        raw["generation"] = config.generation.model_dump() | {"enable_thinking": False}
        raw["max_attempts"] = pilot.max_attempts
        config = RuntimeSettings.model_validate(raw)
        if config.chat.backend != "http" or config.embedding.backend != "http":
            raise ValueError("pilot uses existing HTTP services only")
    output.mkdir(parents=True)
    ledger = CallLedger(max_calls=pilot.max_actual_calls, max_failures=pilot.max_api_failures,
        max_seconds=pilot.max_wall_seconds, journal=output / "calls.jsonl")
    runtime_files = list((root / "src/temporal_memory").rglob("*.py"))
    frozen = {"started_at": datetime.now(timezone.utc).isoformat(), "execution_mode": mode,
              "pilot": pilot.model_dump(mode="json"), "runtime": config.model_dump(mode="json"),
              "adapter_version": ADAPTER_VERSION,
              "code_sha256": {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest() for p in runtime_files},
              "input_file_sha256": {Path(p).name: sha256(Path(p).read_bytes()).hexdigest() for p in (pilot_path, runtime_path) if p},
              "query_protocol": "bounded public-question parser; no gold and no free-form answer model",
              "cost": None, "formal_experiment": False}
    if repair_regression:
        frozen["regression_scope"] = {
            "single_run_only": True, "historical_max_tokens": 2048,
            "frozen_max_tokens": 4096, "paired_causal_comparison": False,
            "price_status": "unknown; user authorized the bounded request run, no monetary estimate",
            "validation_test_authorized": False,
        }
    if mode == "structured":
        frozen["manual_input_sha256"] = sha256(Path(fixture_path).read_bytes()).hexdigest()
    write_json(output / "configuration.json", frozen)  # freeze before any network call
    with ZipFile(output / "source_snapshot.zip", "w", compression=ZIP_DEFLATED) as snapshot:
        for path in runtime_files:
            snapshot.write(path, path.relative_to(root).as_posix())
        extra_scripts = (root / "scripts/run_phase5_regression.py",) if repair_regression else ()
        for path in (root / "scripts/run_phase5.py", root / "scripts/score_phase5_run.py", root / "pyproject.toml", *extra_scripts):
            snapshot.write(path, path.relative_to(root).as_posix())
    chat, embedding = None, FixtureEmbedding()
    if mode == "live":
        chat_backend, embedding_backend = build_backends(config)
        chat, embedding = CachedChat(chat_backend, ledger), CachedEmbedding(embedding_backend, ledger)
    completed = []
    for sid in pilot.scenario_ids:
        result = run_scenario(rows[sid], config, embedding, output=output / sid, ledger=ledger, chat=chat,
            fixture=fixture["events"] if fixture else None, fact_budget=pilot.fact_budget, context_chars=pilot.context_chars)
        predictions = result.pop("predictions")
        for variant in VARIANTS:
            with (output / f"{variant}.jsonl").open("a", encoding="utf-8") as stream:
                stream.writelines(p.model_dump_json() + "\n" for p in predictions[variant])
        write_json(output / sid / "trace.json", result)
        completed.append(sid)
        metadata = {"execution_mode": mode, "completed_scenarios": completed.copy(),
            "actual_calls": len(ledger.calls), "api_failures": sum(c.status == "api_error" for c in ledger.calls),
            "calls": [c.model_dump(mode="json") for c in ledger.calls], "cache_hits": ledger.cache_hits,
            "cost": None, "formal_experiment": False, "finished_at": datetime.now(timezone.utc).isoformat()}
        write_json(output / "run.json", metadata)
        print(json.dumps({"scenario": sid, "completed": len(completed), "actual_calls": len(ledger.calls)}, ensure_ascii=False), flush=True)
    return metadata
