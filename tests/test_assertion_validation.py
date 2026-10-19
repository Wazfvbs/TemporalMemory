import json
from pathlib import Path
import shutil

import pytest
from pydantic import SecretStr, ValidationError

from temporal_memory.evaluation import assertion_validation as module
from temporal_memory.evaluation.assertion_validation import AssertionValidationConfig, run_assertion_scenario
from temporal_memory.evaluation.telemetry import CallLedger, FixtureEmbedding
from temporal_memory.extraction.assertions import ScopedMemory
from temporal_memory.extraction.llm import ExtractedCandidate, ExtractedEpisode
from temporal_memory.providers.config import load_settings
from temporal_memory.providers.mock import MockChatBackend
from temporal_memory.providers.base import ModelCallError
from temporal_memory.storage.assertions import AssertionStore


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("update", [
    {"scenario_ids": ["TM-S1-001", "TM-S2-001", "TM-S7-001"]}, {"split": "test"},
    {"max_actual_calls": 81}, {"max_api_failures": 7}, {"max_attempts": 3},
    {"max_wall_seconds": 1801}, {"fact_budget": 4}, {"context_chars": 8001},
    {"authorization": "开始真实回归"}, {"formal_experiment": True},
])
def test_new_authorization_does_not_expand_scope_or_reuse_previous_run(update):
    raw = json.loads((ROOT / "configs/phase5.assertion-validation.json").read_bytes())
    with pytest.raises(ValidationError):
        AssertionValidationConfig.model_validate_json(json.dumps(raw | update))


def miniature_row():
    fixture = json.loads((ROOT / "experiments/fixtures/assertion_v2/s1.json").read_bytes())
    events = [dict(event_id=f"probe-E{i+1}", speaker="fictional_user", text=e["source_text"], recorded_at=e["recorded_at"])
              for i, e in enumerate(fixture["episodes"])]
    row = dict(scenario_id="probe", category="S1", split="dev", timezone="Asia/Shanghai", events=events,
        checkpoints=[dict(checkpoint_id=f"cp{i}", after_event_id=e["event_id"], knowledge_cutoff=e["recorded_at"], queries=[
            dict(query_id=f"probe-Q{i}", query_type="CURRENT_STATE", question="已知喜欢的语言有哪些？", valid_at=None, known_as_of=e["recorded_at"])])
            for i, e in enumerate(events)])
    return row, fixture


class FixtureChat(MockChatBackend):
    def generate(self, messages, schema):
        payload = json.loads(messages[1]["content"])
        if "memories" in schema["properties"]:
            text = payload["episode"]["source_text"]
            raw = json.loads((ROOT / "experiments/fixtures/assertion_v2/s1.json").read_bytes())["mock_replies"]
            reply = json.loads(raw[0] if "另外" not in text else raw[2])
        else:
            value, memories = payload["candidate"]["object"], payload["memories"]
            reply = dict(intent="assert", retain=True, uncertain=False, target_fact_id=None, evidence_text=None,
                relations=[{"fact_id": f["fact_id"], "relation": "equivalent" if f["object"] == value else "complementary"} for f in memories],
                compatibility=[{"fact_id": f["fact_id"], "same_assertion": f["object"] == value,
                    "can_coexist": True if f["object"] != value else None,
                    "evidence_text": payload["source_text"] if f["object"] != value else None} for f in memories])
        self.calls.append([dict(m) for m in messages])
        from temporal_memory.providers.base import ChatReply
        return ChatReply(json.dumps(reply, ensure_ascii=False))


def test_live_adapter_uses_production_v2_and_shared_writes_without_a_real_api(tmp_path):
    row, _ = miniature_row()
    config = load_settings(ROOT / "configs/assertion.runtime.v2.json")
    ledger = CallLedger()
    result = run_assertion_scenario(row, config, FixtureEmbedding(), output=tmp_path / "run", ledger=ledger,
                                    chat=FixtureChat([]), smoke_first=True)
    assert not ledger.calls
    assert [w["outcome"]["event"]["action"] for w in result["writes"]] == ["ADD", "COEXIST", "MERGE"]
    assert all(len(set(state["write_state_sha256"].values())) == 1 for state in result["states"])
    assert all(len(values) == 2 for values in result["predictions"].values())
    assert result["predictions"]["B0"][-1].value == ["Go", "Python"]
    assert result["predictions"]["Ours"][-1].value == ["Go", "Python"]
    assert len(result["states"][-1]["B0"]["facts"]) == 3  # append-only remains append-only
    assert len(result["states"][-1]["versioned"]["facts"]) == 2
    assert (tmp_path / "run/smoke.json").is_file()
    assert all(event["source_retained_B0"] and event["source_retained_versioned"] for event in result["events"])


def test_failed_initial_smoke_stops_before_other_messages(tmp_path):
    row, _ = miniature_row()
    config = load_settings(ROOT / "configs/assertion.runtime.v2.json")
    with pytest.raises(ModelCallError, match="initial_assertion_smoke_failed"):
        run_assertion_scenario(row, config, FixtureEmbedding(), output=tmp_path / "run", ledger=CallLedger(),
                              chat=MockChatBackend(["invalid", "invalid"]), smoke_first=True)
    with AssertionStore(tmp_path / "run/versioned.sqlite3", read_only=True) as store:
        assert len(store.list_episodes("actor_" + module.sha256(b"probe").hexdigest()[:16])) == 1


@pytest.mark.parametrize("update,blocked", [
    ({"uncertain": True, "uncertainty_dimensions": ["time"]}, False),
    ({"uncertain": True, "uncertainty_dimensions": []}, True),
    ({"polarity": "negated"}, True), ({"modality": "hypothesis"}, True),
    ({"uncertainty_dimensions": ["condition"]}, True),
])
def test_b0_applies_same_scoped_source_guards_without_inheriting_relations(update, blocked):
    fixture = json.loads((ROOT / "experiments/fixtures/assertion_v2/s1.json").read_bytes())
    raw = json.loads(fixture["mock_replies"][0])["memories"][0] | update
    memory = ScopedMemory.model_validate_json(json.dumps(raw))
    from temporal_memory.contracts import Episode
    from temporal_memory.extraction.llm import make_candidate
    episode = Episode.model_validate_json(json.dumps(fixture["episodes"][0]))
    base = make_candidate(episode, memory, 0)
    from temporal_memory.extraction.assertions import ScopedCandidate
    candidate = ScopedCandidate(base.fact, base.evidence, base.uncertain, memory)
    result = module.source_only_extraction(ExtractedEpisode((candidate,), ()))
    assert result.candidates[0].uncertain is blocked
    assert candidate.raw == memory


def test_freeze_and_source_snapshot_precede_backend_construction_and_exclude_secrets(monkeypatch, tmp_path):
    config = load_settings(ROOT / "configs/assertion.runtime.v2.json")
    chat = config.chat.model_copy(update={"model_id": "Qwen/Qwen3.5-35B-A3B", "api_key": SecretStr("fixture-secret")})
    embedding = config.embedding.model_copy(update={"model_id": "BAAI/bge-m3", "api_key": SecretStr("fixture-secret")})
    monkeypatch.setattr(module, "load_env_settings", lambda *_: config.model_copy(update={"chat": chat, "embedding": embedding}))
    # Minimal independent fixture: a clean checkout has no historical runs/.
    root = tmp_path / "workspace"
    for relative in ("data/TemporalMemory-Eval-v0.1.0.zip", "configs/phase5.assertion-validation.json",
                     "configs/assertion.runtime.v2.json", "scripts/run_assertion_validation.py",
                     "src/temporal_memory/evaluation/assertion_validation.py", "pyproject.toml"):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    reports = root / "experiments/reports"
    reports.mkdir(parents=True)
    (reports / "phase5_assertion_repairs_v1.json").write_text(
        json.dumps({"historical_input_sha256": {}}), encoding="utf-8")
    output = root / "runs/freeze-fixture"

    def cannot_start_network(runtime):
        assert (output / "configuration.json").is_file() and (output / "source_snapshot.zip").is_file()
        assert "fixture-secret" not in (output / "configuration.json").read_text(encoding="utf-8")
        assert runtime.chat.api_key.get_secret_value() == "fixture-secret"
        raise ModelCallError("fixture_backend_stop")

    monkeypatch.setattr(module, "build_backends", cannot_start_network)
    with pytest.raises(ModelCallError, match="fixture_backend_stop"):
        module.run_validation(root=root, config_path=root / "configs/phase5.assertion-validation.json",
            runtime_path=root / "configs/assertion.runtime.v2.json", env_file=root / "unused-fixture-env", output=output)
