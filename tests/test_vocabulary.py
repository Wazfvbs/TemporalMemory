from datetime import datetime, timezone

from temporal_memory.core.domain import SourceMessage
from temporal_memory.core.extraction import DraftAssertion, DraftObject, Mention
from temporal_memory.core.update import OpenMemoryBuilder
from temporal_memory.core.vocabulary import canonical_relation, relation_family


NOW = datetime(2026, 10, 25, 12, tzinfo=timezone.utc)


def draft(relation, text, value="苹果"):
    return DraftAssertion(key="a", subject=Mention(name="我", entity_type="person"), relation=relation,
                          object=DraftObject(value=value, kind="literal"), modality="preference",
                          polarity="affirmed", condition={"status": "unconditional"}, evidence_text=text)


def source(text):
    return SourceMessage(source_id="s1", session_id="u1", text=text, message_at=NOW, known_at=NOW)


def test_legacy_language_relation_aliases_to_generic_likes():
    assert canonical_relation("likes_language") == "likes"
    _, relation, assertion = OpenMemoryBuilder().build(source("我喜欢苹果"), draft("likes_language", "我喜欢苹果"))
    assert relation.name == "likes"
    assert relation.cardinality == "unknown"
    assert assertion.object.value == "苹果"


def test_eating_and_generic_liking_are_distinct_relations():
    _, eats, _ = OpenMemoryBuilder().build(source("我喜欢吃苹果"), draft("喜欢吃", "我喜欢吃苹果"))
    _, likes, _ = OpenMemoryBuilder().build(source("我喜欢苹果"), draft("喜欢", "我喜欢苹果"))
    assert eats.name == "eats"
    assert likes.name == "likes"


def test_relation_family_and_qualifiers_are_independent_from_entity_type():
    item = draft("likes", "我喜欢吃苹果").model_copy(update={
        "relation_family": "preference", "qualifiers": (("activity", "eat"),)
    })
    _, relation, assertion = OpenMemoryBuilder().build(source("我喜欢吃苹果"), item)
    assert relation.family == "preference"
    assert relation_family("likes") == "preference"
    assert assertion.qualifiers == (("activity", "eat"),)
