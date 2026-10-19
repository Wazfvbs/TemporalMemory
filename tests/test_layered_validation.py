import copy
import importlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from temporal_memory.evaluation.assertion_validation import (
    LayeredValidationConfig, run_assertion_scenario, validation_config,
)
from temporal_memory.evaluation.telemetry import CallLedger, FixtureEmbedding
from temporal_memory.providers.base import ChatReply, ModelCallError
from temporal_memory.providers.config import load_settings
from temporal_memory.providers.mock import MockChatBackend
from temporal_memory.storage.assertions import AssertionStore
from test_assertion_validation import FixtureChat, miniature_row


ROOT = Path(__file__).resolve().parents[1]


class NativeFixtureChat(FixtureChat):
    def generate(self, messages, schema):
        original = super().generate(messages, schema)
        reply = json.loads(original.content)
        if "relations" in reply:
            reply["retention_reason"] = "durable_assertion"
        return ChatReply(json.dumps(reply, ensure_ascii=False))


@pytest.mark.parametrize("update", [
    {"scenario_ids": ["TM-S1-001", "TM-S2-001", "TM-S7-001"]}, {"split": "test"},
    {"max_actual_calls": 81}, {"max_api_failures": 7}, {"max_attempts": 3},
    {"max_wall_seconds": 1801}, {"fact_budget": 4}, {"context_chars": 8001},
    {"authorization": "真实验证"}, {"formal_experiment": True},
])
def test_v3_authorization_keeps_original_bounded_scope(update):
    raw = json.loads((ROOT / "configs/phase5.layered-validation.json").read_bytes())
    with pytest.raises(ValidationError):
        validation_config(json.dumps(raw | update))


def test_v3_contract_is_distinct_and_v2_remains_available():
    value = validation_config((ROOT / "configs/phase5.layered-validation.json").read_bytes())
    assert isinstance(value, LayeredValidationConfig)
    assert validation_config((ROOT / "configs/phase5.assertion-validation.json").read_bytes()).authorization == "真实验证"


def test_v3_native_live_adapter_shares_extraction_and_writes_and_preserves_append_only(tmp_path):
    row, _ = miniature_row()
    config = load_settings(ROOT / "configs/assertion.runtime.v3.json")
    result = run_assertion_scenario(row, config, FixtureEmbedding(), output=tmp_path / "run", ledger=CallLedger(),
                                    chat=NativeFixtureChat([]), smoke_first=True)
    assert [w["outcome"]["event"]["action"] for w in result["writes"]] == ["ADD", "COEXIST", "MERGE"]
    assert all(e["extraction_status"] == "complete" for e in result["events"])
    assert all(a["protocol_version"] == "assertion-memory-v3" for a in result["assertions"])
    assert all(w["outcome"]["policy_version"] == "assertion-retention-v3" for w in result["writes"])
    assert all(len(set(s["write_state_sha256"].values())) == 1 for s in result["states"])
    assert len(result["states"][-1]["B0"]["facts"]) == 3
    assert len(result["states"][-1]["versioned"]["facts"]) == 2
    assert result["predictions"]["B0"][-1].value == result["predictions"]["Ours"][-1].value == ["Go", "Python"]


def test_partial_extraction_is_visible_and_never_labeled_complete(tmp_path):
    class PartialChat(NativeFixtureChat):
        def generate(self, messages, schema):
            original = super().generate(messages, schema)
            value = json.loads(original.content)
            if "memories" in value:
                bad = copy.deepcopy(value["memories"][0])
                bad["object"] = "unsupported-object"
                value["memories"].append(bad)
            return ChatReply(json.dumps(value, ensure_ascii=False))

    row, _ = miniature_row()
    result = run_assertion_scenario(row, load_settings(ROOT / "configs/assertion.runtime.v3.json"), FixtureEmbedding(),
        output=tmp_path / "partial", ledger=CallLedger(), chat=PartialChat([]), smoke_first=True)
    assert all(e["extraction_status"] == "partial" for e in result["events"])
    assert all(len(e["quarantined_items"]) == 1 for e in result["events"])
    assert len(result["assertions"]) == 3
    assert all(p.status == "ok" for predictions in result["predictions"].values() for p in predictions)


def test_v3_initial_smoke_failure_preserves_source_and_stops(tmp_path):
    row, _ = miniature_row()
    backend = MockChatBackend(["invalid", "invalid"])
    with pytest.raises(ModelCallError, match="initial_assertion_smoke_failed"):
        run_assertion_scenario(row, load_settings(ROOT / "configs/assertion.runtime.v3.json"), FixtureEmbedding(),
            output=tmp_path / "smoke", ledger=CallLedger(), chat=backend, smoke_first=True)
    with AssertionStore(tmp_path / "smoke/versioned.sqlite3", read_only=True) as store:
        assert len(store.list_episodes("actor_" + importlib.import_module("hashlib").sha256(b"probe").hexdigest()[:16])) == 1
    assert len(backend.calls) == 2


def test_scorer_replays_retention_policy_and_rejects_action_tampering(request_factory, monkeypatch):
    from temporal_memory.contracts import SemanticAnalysis, RelationAssessment
    from temporal_memory.contracts.inference import ExtractionEvidence
    from temporal_memory.memory.retention import RetentionPolicy
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    scorer = importlib.import_module("report_assertion_validation")
    policy = load_settings(ROOT / "configs/assertion.runtime.v3.json").policy
    old = request_factory("old", predicate="primary_residence", modality="current_fact", object="北京").candidate
    sem = SemanticAnalysis(intent="replace", retain=False, target_fact_id=old.fact_id,
        relations=(RelationAssessment(fact_id=old.fact_id, relation="contradictory"),))
    request = request_factory("new", predicate="primary_residence", modality="current_fact", object="上海",
        source_text="我现在住上海", analysis=sem).model_copy(update={"extraction_evidence": ExtractionEvidence(evidence_text="我现在住上海")})
    actual = RetentionPolicy(policy).decide(request, (old,))
    contexts = {"status": "frozen_actual_inputs", "contexts": [{"request": request.model_dump(mode="json"),
        "candidates": [old.model_dump(mode="json")], "policy_config": policy.model_dump(mode="json"),
        "event_id": "public-event", "stored_action": "CONFIRM", "declared_policy_replay_action": "IGNORE"}]}
    events = {request.request_id: actual.model_dump(mode="json")}
    result = scorer.replay_new_policy(contexts, events)
    assert result["status"] == "frozen_assertion_v3_actual_inputs"
    assert result["consistent"] == 1
    events[request.request_id]["action"] = "SUPERSEDE"
    with pytest.raises(ValueError, match="replay disagrees"):
        scorer.replay_new_policy(contexts, events)
