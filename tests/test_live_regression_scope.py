import json
from pathlib import Path

import pytest
from pydantic import ValidationError, SecretStr

from temporal_memory.evaluation.pilot import PilotConfig, RepairRegressionConfig, freeze_repair_runtime, run_pilot
from temporal_memory.providers.config import load_settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def regression_config():
    return json.loads((ROOT / "configs/phase5.repair-regression.json").read_bytes())


def test_three_scene_authorization_preserves_general_pilot_guard(regression_config):
    assert len(RepairRegressionConfig.model_validate_json(json.dumps(regression_config)).scenario_ids) == 3
    raw = {k: v for k, v in regression_config.items() if not k.startswith("authorization")}
    with pytest.raises(ValidationError):
        PilotConfig.model_validate_json(json.dumps(raw))


@pytest.mark.parametrize("changes", [
    {"scenario_ids": ["TM-S1-001", "TM-S2-001", "TM-S7-001"]},
    {"scenario_ids": ["TM-S1-001", "TM-S2-001", "TM-S6-001", "TM-S7-001"]},
    {"split": "test"}, {"max_actual_calls": 81}, {"max_api_failures": 7},
    {"max_attempts": 3}, {"fact_budget": 4}, {"context_chars": 8001},
    {"authorization": "not approved"},
])
def test_expanded_scope_or_budget_rejected(regression_config, changes):
    with pytest.raises(ValidationError):
        RepairRegressionConfig.model_validate_json(json.dumps(regression_config | changes))


def test_runtime_freeze_keeps_credentials_private_and_pins_settings():
    config = load_settings(ROOT / "configs/phase5.runtime.json")
    config = config.model_copy(update={
        "chat": config.chat.model_copy(update={"model_id": "Qwen/Qwen3.5-35B-A3B", "api_key": SecretStr("fixture-secret")}),
        "embedding": config.embedding.model_copy(update={"model_id": "BAAI/bge-m3"}),
    })
    frozen = freeze_repair_runtime(config)
    assert frozen.chat.api_key.get_secret_value() == "fixture-secret"
    assert "fixture-secret" not in frozen.model_dump_json()
    assert frozen.generation.max_tokens == 4096
    assert frozen.generation.temperature == 0 and frozen.generation.seed == 0
    assert frozen.generation.response_mode == "json_schema"
    assert frozen.generation.enable_thinking is False
    assert config.generation.max_tokens != frozen.generation.max_tokens
    config = config.model_copy(update={"chat": config.chat.model_copy(update={"model_id": "different-service-model"})})
    with pytest.raises(ValueError, match="model IDs"):
        freeze_repair_runtime(config)


def test_freeze_exists_before_backends_or_any_model_call(tmp_path, monkeypatch):
    import temporal_memory.evaluation.pilot as pilot

    config = load_settings(ROOT / "configs/phase5.runtime.json")
    config = config.model_copy(update={
        "chat": config.chat.model_copy(update={"model_id": "Qwen/Qwen3.5-35B-A3B"}),
        "embedding": config.embedding.model_copy(update={"model_id": "BAAI/bge-m3"}),
    })
    output = tmp_path / "regression"
    monkeypatch.setattr(pilot, "load_env_settings", lambda *args: config)

    def check_frozen(_):
        frozen = json.loads((output / "configuration.json").read_bytes())
        assert frozen["runtime"]["generation"]["max_tokens"] == 4096
        assert frozen["pilot"]["max_actual_calls"] == 80
        assert frozen["pilot"]["authorization"] == "开始真实回归"
        assert (output / "source_snapshot.zip").is_file()
        assert not (output / "calls.jsonl").exists()
        raise RuntimeError("stop before any network call")

    monkeypatch.setattr(pilot, "build_backends", check_frozen)
    with pytest.raises(RuntimeError, match="stop before"):
        run_pilot(root=ROOT, archive=ROOT / "data/TemporalMemory-Eval-v0.1.0.zip",
                  source_lock=ROOT / "experiments/data/source_lock.json",
                  pilot_path=ROOT / "configs/phase5.repair-regression.json",
                  runtime_path=ROOT / "configs/phase5.runtime.json", fixture_path=None,
                  output=output, mode="live", env_file=tmp_path / ".env", repair_regression=True)
