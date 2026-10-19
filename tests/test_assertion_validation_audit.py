import copy
import importlib
from pathlib import Path

import pytest

from temporal_memory.contracts import PolicyConfig, RelationAssessment, SemanticAnalysis
from temporal_memory.contracts.assertions import CompatibilityAssessment
from temporal_memory.memory.compatibility import CompatibilityPolicy


@pytest.fixture
def scorer(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    return importlib.import_module("report_assertion_validation")


@pytest.fixture
def context(request_factory):
    old = request_factory("old", predicate="interest", object="茶", modality="preference", valid_from=None).candidate
    text = "我喜欢咖啡，先前喜欢的茶也依然喜欢。"
    policy = PolicyConfig(version="assertion-compatible-v2", multi_valued_predicates=frozenset({"interest"}))
    analysis = SemanticAnalysis(relations=(RelationAssessment(fact_id=old.fact_id, relation="complementary"),),
        compatibility=(CompatibilityAssessment(fact_id=old.fact_id, same_assertion=False, can_coexist=True, evidence_text=text),))
    request = request_factory("new", offset=1, predicate="interest", object="咖啡", modality="preference", valid_from=None,
                              source_text=text, analysis=analysis)
    decision = CompatibilityPolicy(policy).decide(request, (old,))
    unit = {"event_id": request.episode.episode_id, "request": request.model_dump(mode="json"),
        "candidates": [old.model_dump(mode="json")], "policy_config": policy.model_dump(mode="json"),
        "stored_action": decision.action.value, "declared_policy_replay_action": "CONFIRM"}
    return {"status": "frozen_actual_inputs", "contexts": [unit]}, {request.request_id: decision.model_dump(mode="json")}


def test_independent_audit_uses_new_policy_without_relabeling_legacy_replay(scorer, context):
    contexts, actual = context
    result = scorer.replay_new_policy(contexts, actual)
    assert result["consistent"] == result["checked"] == 1
    unit = result["contexts"][0]
    assert unit["legacy_policy_replay_action"] == "CONFIRM"
    assert unit["new_policy_replay_action"] == "COEXIST"


@pytest.mark.parametrize("change", [{"action": "IGNORE"}, {"affected_fact_ids": ["foreign-target"]}, {"reason": "fabricated reason"}])
def test_independent_audit_rejects_altered_action_target_or_explanation(scorer, context, change):
    contexts, actual = context
    tampered = copy.deepcopy(actual)
    key = next(iter(tampered))
    tampered[key].update(change)
    with pytest.raises(ValueError, match="replay disagrees"):
        scorer.replay_new_policy(contexts, tampered)
