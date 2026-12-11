"""Source-grounded, time-scoped self aliases through write, recall and model inputs."""

from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import (
    MemoryContent, MemorySnapshot, MemoryVersion, MemoryView, SourceMessage, SourceSupport,
)
from temporal_memory_next.memory.subject_aliases import (
    SELF_ALIAS, SelfAliases, eligible_self_declaration, match_self_declaration, parse_self_declaration,
)
from temporal_memory_next.retrieval.contracts import QueryNeed
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter
from temporal_memory_next.temporal.models import TimeAnnotation


AT = datetime(2026, 6, 1, tzinfo=timezone.utc)
NAME = "冯浩然"


def source(sid, text, day=0):
    return SourceMessage(source_id=sid, session_id="s", text=text, message_at=AT,
                         known_at=AT + timedelta(days=day))


def view(mid, subject, relation, obj, **kwargs):
    content = MemoryContent(subject=subject, relation=relation, object=obj, **kwargs)
    return MemoryView(memory_id=mid, current_version_id="v-" + mid, content=content,
                      source_ids=(mid,), recorded_at=AT)


@pytest.mark.parametrize("form", [
    "我是", "我叫", "本人是", "本人叫", "我就是", "我的名字是", "我的姓名是",
    "我不是", "我不叫", "本人不是", "本人不叫", "我的名字不是", "我的姓名不是",
])
def test_standalone_self_declarations_parse_and_extract(form):
    text = f"我确认：{form}「{NAME}」！"
    polarity = "negated" if "不" in form else "affirmed"
    assert parse_self_declaration(text) == (NAME, polarity)
    assert match_self_declaration(text, NAME, polarity)
    item, = MockSemanticAdapter().extract(source("s1", text)).proposals
    assert item.content == MemoryContent(subject="我", relation=SELF_ALIAS, object=NAME,
                                         object_type="person", polarity=polarity)
    assert item.evidence.text == text


@pytest.mark.parametrize("text", [
    "同事说我是冯浩然。", "我可能是冯浩然。", "如果我是冯浩然呢？", "我是冯浩然吗？",
    "我是不是冯浩然。", "我是冯浩然的同事。", "我是冯浩然。你呢？", "我叫“我”。",
    "我不是很喜欢苹果。", "我是喜欢吃苹果。", "我是周二到上海。", "我叫同事帮忙。",
    "我是为了参加比赛。", "我是程序员。", "我叫了外卖。", "我是一名医生。",
])
def test_reported_questions_and_predicates_cannot_establish_identity(text):
    assert parse_self_declaration(text) is None
    proposals = MockSemanticAdapter().extract(source("s1", text)).proposals
    assert all(p.content.relation != SELF_ALIAS for p in proposals)
    if "喜欢" in text:
        assert any(p.content.relation == "喜欢" for p in proposals)


@pytest.mark.parametrize("relation", [SELF_ALIAS, "是", "叫", "姓名", "名字"])
def test_name_lookup_requires_active_directly_grounded_facts(relation):
    confirmed = view("confirmed", "我", relation, NAME)
    lost = view("lost", "我", relation, "小林").model_copy(update={"status": "withdrawn"})
    no = view("denied", "我", relation, NAME, polarity="negated")
    hearsay = view("hearsay", "我", relation, "小张")
    old = view("old", "我", relation, NAME).model_copy(update={
        "source_ids": ("confirmed", "not-a-declaration"),
        "direct_support": (SourceSupport(source_id="not-a-declaration"),),
    })
    sources = (source("confirmed", "我是冯浩然。"), source("lost", "我叫小林"),
               source("hearsay", "同事说我叫小张"), source("denied", "我不是冯浩然。"))
    assert not SelfAliases.from_visible((old, hearsay, no), sources=sources).names
    aliases = SelfAliases.from_visible((confirmed, lost, hearsay, old), sources=sources)
    assert aliases.names == (NAME,) and aliases.accepted[NAME] == (confirmed,)
    conflict = SelfAliases.from_visible((confirmed, no), sources=sources)
    assert not conflict.names and conflict.disputed[NAME] == (confirmed, no)
    for change in ({"subject": "他"}, {"object": "我"}, {"relation": "认识"}, {"polarity": "unknown"},
                   {"modality": "plan"}, {"object_type": "project"}, {"condition": "如果"},
                   {"context": (("project", "甲"),)}, {"time": TimeAnnotation(observed_on=date(2026, 6, 1))}):
        assert not eligible_self_declaration(confirmed.content.model_copy(update=change))


@pytest.mark.parametrize(("incoming", "stored"), [("我", NAME), (NAME, "我")])
def test_alias_upweights_only_the_subject_in_both_read_and_write_recall(incoming, stored):
    unrelated = view("a", "李明", "居住", "杭州")
    relevant = view("z", stored, "居住", "杭州")
    need = QueryNeed(subject=incoming, relation="居住", object="杭州")
    retriever = MemoryRetriever(candidate_limit=1, write_limit=1)
    prop = MockSemanticAdapter().extract(source("p", "我是冯浩然")).proposals[0].model_copy(
        update={"content": MemoryContent(subject=incoming, relation="居住", object="杭州")})
    for fn, query in ((retriever.recall, need), (retriever.find_for_write, prop)):
        assert fn(query, (unrelated, relevant)).candidates == (unrelated,)
        ranked = fn(query, (unrelated, relevant), subject_aliases=(NAME,))
        assert ranked.candidates == (relevant,) and ranked.scores == (("z", 1.0),)


def test_write_uses_only_aliases_known_at_the_incoming_source(tmp_path):
    class NamedStatements(MockSemanticAdapter):
        def extract(self, message):
            batch = super().extract(message)
            if message.source_id == "named":
                proposal, = batch.proposals
                named = proposal.content.model_copy(update={"subject": NAME})
                return batch.model_copy(update={"proposals": (proposal.model_copy(update={"content": named}),)})
            return batch

    class WriteRetriever(MemoryRetriever):
        def find_for_write(self, proposal, records, *, subject_aliases=()):
            self.received = subject_aliases
            return super().find_for_write(proposal, records, subject_aliases=subject_aliases)

    retriever = WriteRetriever()
    app = WriteApplication(store=SQLiteStore(tmp_path / "memory.sqlite3"),
                           semantic=NamedStatements(), retriever=retriever)
    for message, expected in (
        (source("alias", "我是冯浩然。", 1), ()), (source("before", "我使用 Go。"), ()),
        (source("after", "我喜欢苹果。", 2), (NAME,)), (source("named", f"{NAME}喜欢面条。", 2), (NAME,)),
        (source("conflict", "我不是冯浩然。", 3), (NAME,)),
        (source("disputed", "我使用 Rust。", 4), ()),
    ):
        assert app.remember(message).commits
        assert retriever.received == expected


@pytest.mark.parametrize(("question_subject", "stored_subject"), [("我", NAME), (NAME, "我")])
def test_query_uses_visible_aliases_for_graph_binding_answer_and_budget(question_subject, stored_subject):
    class QueryTransport:
        def complete(self, *, task, payload):
            messages = payload["messages"]
            inputs = json.loads(messages[1]["content"])
            if task == "interpret":
                return {"subject": question_subject, "relation": "居住", "object": "杭州"}
            if task == "bind":
                self.bind_input = inputs
                legal_subjects = {question_subject}
                if inputs.get("subject_aliases"):
                    legal_subjects.update(("我", *inputs["subject_aliases"]["我"]))
                return {"direct_version_ids": [
                    r["version_id"] for r in inputs["candidates"]
                    if r["content"]["subject"] in legal_subjects and r["content"]["relation"] == "居住"]}
            assert task == "answer"
            self.answer_input = inputs
            self.answer_size = sum(len(m["content"].encode("utf-8")) for m in messages) + 128
            return {"text": "离线回答", "version_citations": [r["current_version_id"] for r in inputs["context"]["facts"]]}

    rows = (view("home", stored_subject, "居住", "杭州"), view("work", stored_subject, "职务", "经理"),
            view("pet", stored_subject, "照顾", "小猫"), view("alias", "我", SELF_ALIAS, NAME),
            view("conflict", "我", SELF_ALIAS, NAME, polarity="negated"))
    sources = (source("home", f"{stored_subject}住在杭州"), source("work", f"{stored_subject}是经理"),
               source("pet", f"{stored_subject}照顾小猫"), source("alias", "我是冯浩然。", 1),
               source("conflict", "我不叫冯浩然。", 2))
    snapshot = MemorySnapshot(sources=sources, versions=tuple(
        MemoryVersion(memory_id=r.memory_id, version_id=r.current_version_id, content=r.content, revision=1,
                      source_ids=r.source_ids, recorded_at=AT, kind="add") for r in rows))
    transport = QueryTransport()
    app = QueryApplication(store=SimpleNamespace(read_snapshot=lambda session: snapshot),
                           semantic=RemoteSemanticAdapter(transport), retriever=MemoryRetriever(candidate_limit=1))
    for day in (0, 1, 2):
        result = app.ask(QueryRequest(session_id="s", question=f"{question_subject}住在杭州吗？", reference_at=AT,
                                      known_as_of=AT + timedelta(days=day)))
        assert result.answer_mode == "model"
        assert result.evidence.usage.input_token_bound == transport.answer_size
        if day == 1:
            assert result.status == "supported" and result.version_citations == ("v-home",)
            assert transport.bind_input["subject_aliases"] == transport.answer_input["subject_aliases"] == {"我": [NAME]}
            # This small personal star is below the degree threshold. An accepted
            # alias explicitly excludes the named subject from graph expansion.
            assert len(transport.bind_input["candidates"]) == 1
            cand = transport.bind_input["candidates"][0]
            assert cand["version_id"].startswith("c_") and cand["version_id"][2:].isalpha()
            assert cand["content"]["relation"] == "居住"
        else:
            assert result.status == "unknown" and not result.version_citations
            assert "subject_aliases" not in transport.bind_input and "subject_aliases" not in transport.answer_input
            if stored_subject == NAME:
                assert len(transport.bind_input["candidates"]) > 1
