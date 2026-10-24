"""Explicit demo inputs only. This is not a natural-language extraction model."""
import json

from temporal_memory.contracts.inference import GenerationSettings, ModelInfo
from temporal_memory.providers.base import ChatReply, ModelCallError


FIXTURES = {
    "residence-beijing": ("我现在住北京。", "user", "primary_residence", "北京", True, None),
    "residence-shanghai": ("我现在住上海。", "user", "primary_residence", "上海", True, None),
    "likes-python": ("我喜欢 Python。", "user", "likes_language", "Python", False, None),
    "likes-go": ("我也喜欢 Go。", "user", "likes_language", "Go", False, None),
    "project-member": ("在2026-05-13，我参与“晨星”项目。", "user", "participates_in", "晨星", False, "2026-05-13"),
    "project-language": ("在2026-05-13，“晨星”项目使用 Python。", "晨星", "uses_language", "Python", False, "2026-05-13"),
    "empty": ("你好。", None, None, None, False, None),
}


class FixtureChat:
    info = ModelInfo(provider="mock", model_id="online-fixtures-v1", is_mock=True)
    settings = GenerationSettings()

    def __init__(self, fixture_id, source):
        self.fixture = FIXTURES.get(fixture_id)
        self.source = source

    def generate(self, messages, schema):
        if self.fixture is None or self.source != self.fixture[0]:
            raise ModelCallError("mock_requires_exact_fixture")
        payload = json.loads(next(m["content"] for m in messages if m["role"] == "user"))
        text, subject, predicate, value, observation, day = self.fixture
        if "episode" in payload:
            memory = {"subject": subject, "predicate": predicate, "object": value,
                      "modality": "current_fact", "condition": None, "evidence_text": text,
                      "start_expression": day, "end_expression": day,
                      "uncertain": False, "polarity": "affirmed", "condition_scope": "unconditional",
                      "uncertainty_dimensions": [], "current_observation": observation,
                      "observation_evidence": text if observation else None, "transition": None}
            return ChatReply(json.dumps({"memories": [memory] if subject else []}, ensure_ascii=False))
        candidate, memories = payload["candidate"], payload["memories"]
        relations, compatibility = [], []
        singles = payload["predicate_cardinality"]["single_valued"]
        for old in memories:
            same_slot = (old["subject"], old["predicate"], old["condition"], old["modality"]) == (
                candidate["subject"], candidate["predicate"], candidate["condition"], candidate["modality"])
            same = same_slot and old["object"] == candidate["object"]
            conflict = same_slot and not same and candidate["predicate"] in singles
            relations.append({"fact_id": old["fact_id"], "relation":
                              "equivalent" if same else "contradictory" if conflict else "complementary"})
            compatibility.append({"fact_id": old["fact_id"], "same_assertion": same,
                                  "can_coexist": not conflict, "evidence_text": text})
        return ChatReply(json.dumps({"intent": "assert", "retain": True, "uncertain": False,
            "target_fact_id": None, "evidence_text": None, "relations": relations,
            "compatibility": compatibility, "retention_reason": "durable_assertion"}, ensure_ascii=False))
