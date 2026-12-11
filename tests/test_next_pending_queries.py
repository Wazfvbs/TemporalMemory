"""Read-only clarification hints travel through the same answer and budget boundary."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.contracts import EvidenceBudget, QueryRequest
from temporal_memory_next.application.pending import _relevant_clarifications
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.clarifications import (ClarificationTarget, Resolution, confirm_change,
                                                       visible_pending_clarifications)
from temporal_memory_next.memory.models import SourceMessage
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.retrieval.search import MemoryRetriever
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter


START = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Responses:
    """Observe the actual wire messages without contacting a service."""
    def __init__(self):
        self.answers = []
        self.need = {"relation": "居住地"}
        self.assertion = {}
        self.comparison = {"relation": "uncertain"}
        self.extra_citations = []

    def complete(self, *, task, payload):
        inputs = json.loads(payload["messages"][1]["content"])
        if task == "extract":
            return {"assertions": [self.assertion]}
        if task == "compare":
            return self.comparison
        if task == "interpret":
            return self.need
        if task == "bind":
            return {"direct_version_ids": [r["version_id"] for r in inputs["candidates"]
                                           if r["content"]["relation"] == self.need["relation"]]}
        assert task == "answer"
        self.answers.append(payload["messages"])
        return {"text": "有待确认的记录。", "version_citations": [
            *(r["current_version_id"] for r in inputs["context"]["facts"]), *self.extra_citations,
        ]}


class Scenario:
    def __init__(self, path):
        self.store = SQLiteStore(path)
        self.responses = Responses()
        self.semantic = RemoteSemanticAdapter(self.responses)

    def write(self, sid, day, relation, obj, *, intent="correct", kind=None, context=None, message_at=None):
        text = f"我在记录中提到{relation}为{obj}。"
        known_at = START + timedelta(days=day)
        source = SourceMessage(source_id=sid, session_id="s", text=text,
                               known_at=known_at, message_at=message_at or known_at)
        self.responses.assertion = {"explicit_intent": intent, "quote": text, "content": {
            "subject": "我", "relation": relation, "object": obj, "object_type": kind, "context": context or {},
        }}
        return WriteApplication(store=self.store, semantic=self.semantic, clock=lambda: known_at).remember(source)

    def ask(self, *, cutoff=None, budget=None):
        return QueryApplication(store=self.store, semantic=self.semantic).ask(QueryRequest(
            session_id="s", question="这些记录说明了什么？", reference_at=START + timedelta(days=100),
            known_as_of=cutoff, evidence_budget=budget))

    def answer_input(self):
        return json.loads(self.responses.answers[-1][1]["content"])


def test_unknown_answer_exposes_only_visible_pending_summary_with_exact_wire_budget(tmp_path):
    case = Scenario(tmp_path / "memory.sqlite3")
    message_at = START - timedelta(days=1)
    first = case.write("repair", 1, "居住地", "上海", message_at=message_at)
    pending, = first.deferred
    assert first.status == "needs_clarification"
    assert case.write("unrelated", 1, "喜欢吃", "苹果").deferred
    assert case.write("future", 2, "居住地", "杭州", message_at=START).deferred
    cutoff = START + timedelta(days=1)
    answer = case.ask(cutoff=cutoff)
    assert answer.status == answer.evidence.status == "unknown"
    assert answer.evidence.gaps.count("pending_clarification_exists") == 1
    assert answer.answer_mode == "model" and answer.version_citations == ()
    assert answer.evidence.records == answer.evidence.witnesses == answer.evidence.provenance_sources == ()
    data = case.answer_input()
    assert data["pending_clarifications"] == [{
        "proposal_id": pending.proposal.proposal_id, "reason": pending.reason, "source_id": "repair",
        "message_at": message_at.isoformat(), "content": pending.proposal.content.model_dump(mode="json"),
        "quote": pending.proposal.evidence.model_dump(mode="json"),
    }]
    assert answer.evidence.usage.input_token_bound == 128 + sum(
        len(m["content"].encode("utf-8")) for m in case.responses.answers[-1])
    assert len(case.store.read_snapshot("s").versions) == 0

    case.responses.extra_citations = [pending.proposal.proposal_id]
    invalid = case.ask(cutoff=cutoff)
    assert invalid.answer_error == "citation_outside_evidence" and invalid.version_citations == ()
    calls = len(case.responses.answers)
    over_budget = case.ask(cutoff=cutoff, budget=EvidenceBudget(max_model_tokens=1))
    assert over_budget.status == "unknown" and over_budget.answer_error == "answer_model_token_limit"
    assert len(case.responses.answers) == calls


def test_answer_and_queue_match_prefix_replay_after_later_confirmation(tmp_path, monkeypatch):
    case = Scenario(tmp_path / "memory.sqlite3")
    first = case.write("first", 0, "居住地", "杭州", intent=None)
    first_version, = first.commits[0].version_ids
    assert case.write("repair", 1, "居住地", "上海").deferred
    cutoff = START + timedelta(days=1)
    earlier = case.ask(cutoff=START)
    assert earlier.status == "supported" and "pending_clarification_exists" not in earlier.evidence.gaps
    assert "pending_clarifications" not in case.answer_input()
    prefix = case.ask(cutoff=cutoff)
    prefix_inputs = case.answer_input()
    assert prefix.status == "partial" and prefix.version_citations == (first_version,)
    assert [s["source_id"] for s in prefix_inputs["pending_clarifications"]] == ["repair"]
    item, = case.store.clarifications("s")
    target, = item.candidates
    selection = Resolution(action="confirm", target_memory_id=target.memory_id, target_version_id=target.version_id,
                           expected_version_id=target.expected_version_id)
    confirmation_at = START + timedelta(days=3)
    source = SourceMessage(session_id="s", source_id="confirmed", text=selection.model_dump_json(),
                           known_at=confirmation_at, message_at=START)
    decision = confirm_change(MemoryService(), item, selection, case.store.read_snapshot("s"), source)
    confirmed = case.store.finish_clarification("s", item.deferred.proposal.proposal_id, selection, decision,
                                               source, "confirm-run", confirmation_at)
    sources = case.store.read_snapshot("s").sources
    assert visible_pending_clarifications((confirmed,), sources, cutoff) == (item,)
    assert visible_pending_clarifications((confirmed,), sources, confirmation_at) == ()
    assert visible_pending_clarifications((confirmed,), sources, None) == ()
    assert visible_pending_clarifications((confirmed,), tuple(s for s in sources if s.source_id != "confirmed"), cutoff) == ()
    assert visible_pending_clarifications((item,), tuple(s for s in sources if s.source_id != "repair"), cutoff) == ()
    assert visible_pending_clarifications((item.model_copy(update={"status": "ignored"}),), sources, cutoff) == ()
    ignored, = case.write("ignored", 4, "居住地", "北京").deferred
    case.store.finish_clarification("s", ignored.proposal.proposal_id, Resolution(action="ignore", reason="重复"),
                                    None, None, "ignore-run", START + timedelta(days=5))
    reads = []
    read = case.store.clarifications

    def track(session_id, *, statuses):
        rows = read(session_id, statuses=statuses)
        reads.append((statuses, tuple(row.status for row in rows)))
        return rows

    monkeypatch.setattr(case.store, "clarifications", track)
    replay = case.ask(cutoff=cutoff)
    assert reads[-1] == (("pending", "confirmed"), ("confirmed",))
    assert replay.status == "partial" and replay.evidence == prefix.evidence
    assert prefix_inputs == case.answer_input()
    assert [r.content.object for r in case.ask(cutoff=confirmation_at).evidence.records] == ["上海"]
    assert "pending_clarifications" not in case.answer_input()
    assert case.ask().status == "supported" and "pending_clarifications" not in case.answer_input()
    assert reads[-1] == (("pending",), ())


def test_topical_only_list_hints_are_sorted_capped_and_preserve_supported(tmp_path):
    case = Scenario(tmp_path / "memory.sqlite3")
    options = {"context": {"project": "甲"}, "kind": "location"}
    for i in reversed(range(7)):
        assert case.write(f"p{i}", 1, "居住地", str(i), message_at=START + timedelta(hours=i // 2), **options).deferred
    assert case.write("other_project", 0, "居住地", "A", context={"project": "乙"}).deferred
    assert case.write("other_type", 0, "居住地", "B", context={"project": "甲"}, kind="fruit").deferred
    case.write("fact", 2, "居住地", "杭州", intent=None, **options)
    case.responses.need.update(context={"project": "甲"}, object_type="location")
    assert case.ask().status == "supported"
    assert "pending_clarifications" not in case.answer_input()
    case.responses.need["wants_list"] = True
    result = case.ask()
    assert result.status == "supported" and result.evidence.gaps.count("pending_clarification_exists") == 1
    assert [s["source_id"] for s in case.answer_input()["pending_clarifications"]] == [f"p{i}" for i in range(5)]


@pytest.mark.parametrize("legacy", [False, True], ids=["memory-retriever", "custom-retriever"])
def test_pending_semantic_synonym_uses_retriever_vector_cache(tmp_path, legacy):
    class Embedding:
        def __init__(self):
            self.calls = []

        def embed(self, texts):
            self.calls.append(tuple(texts))
            return tuple((1.0, 0.0) if any(word in t for word in ("居住地", "落脚")) else (0.0, 1.0) for t in texts)

    case = Scenario(tmp_path / "memory.sqlite3")
    case.write("synonym", 0, "落脚", "杭州")
    case.write("unrelated", 0, "爱好", "跑步")
    embedding = Embedding()
    class OlderRetriever:
        def __init__(self, embedding):
            self.embedding = embedding
            self.retriever = MemoryRetriever(embedding=embedding)

        def recall(self, need, records):
            return self.retriever.recall(need, records)

    retriever = OlderRetriever(embedding) if legacy else MemoryRetriever(embedding=embedding)
    app = QueryApplication(store=case.store, semantic=case.semantic, retriever=retriever)
    for _ in range(2):
        assert app.ask(QueryRequest(session_id="s", question="我在哪里居住？", reference_at=START)).evidence.records == ()
        assert [s["source_id"] for s in case.answer_input()["pending_clarifications"]] == ["synonym"]
    assert len(embedding.calls) == 1 and len(embedding.calls[0]) == 3


@pytest.mark.parametrize("target_field", ["comparison", "proposal", "candidates"])
def test_direct_overlap_only_downgrades_when_an_answered_memory_is_targeted(tmp_path, target_field):
    case = Scenario(tmp_path / "memory.sqlite3")
    case.write("pending", 0, "喜欢吃", "面条")
    case.write("fact", 1, "居住地", "杭州", intent=None)
    result = case.ask()
    assert result.status == "supported" and "pending_clarifications" not in case.answer_input()
    fact, = result.evidence.records
    item, = case.store.clarifications("s")
    if target_field == "comparison":
        item = item.model_copy(update={"comparison": item.comparison.model_copy(update={"target_memory_id": fact.memory_id})})
    elif target_field == "proposal":
        proposal = item.deferred.proposal.model_copy(update={"target_memory_id": fact.memory_id})
        item = item.model_copy(update={"deferred": item.deferred.model_copy(update={"proposal": proposal})})
    else:
        offered = ClarificationTarget(memory_id=fact.memory_id, version_id=fact.current_version_id,
                                      expected_version_id=fact.current_version_id)
        item = item.model_copy(update={"candidates": (offered,)})
    sources = case.store.read_snapshot("s").sources
    updated, summaries = _relevant_clarifications(result.query_need, (item,), result.evidence, sources, retriever=None)
    assert updated.status == "partial" and updated.records == (fact,)
    assert len(summaries) == 1 and summaries[0]["source_id"] == "pending"

    # A qualified-out memory still identifies the clarification, but cannot contest this answer's fact.
    other_fact = fact.model_copy(update={"memory_id": "other", "current_version_id": "other-v1"})
    evidence = result.evidence.model_copy(update={"records": (other_fact,)})
    updated, hints = _relevant_clarifications(result.query_need, (item,), evidence, sources, retriever=None)
    assert hints == summaries and updated.gaps.count("pending_clarification_exists") == 1
    assert updated.status == "supported"


@pytest.mark.parametrize("target_field", ["comparison", "proposal"])
def test_explicit_target_takes_precedence_over_other_offered_memories(tmp_path, monkeypatch, target_field):
    case = Scenario(tmp_path / "memory.sqlite3")
    fact = case.write("home", 0, "居住地", "杭州", intent=None).commits[0].memory_ids[0]
    case.responses.comparison = {"relation": "new"}
    other = case.write("office", 1, "工作地", "宁波", intent=None).commits[0].memory_ids[0]
    case.responses.comparison = {"relation": "uncertain"}
    assert case.write("pending", 2, "居住地", "上海").deferred
    item, = case.store.clarifications("s")
    proposal = item.deferred.proposal
    assert proposal.target_memory_id is None and item.comparison.target_memory_id is None
    assert {target.memory_id for target in item.candidates} == {fact, other}

    # An unresolved target still falls back to all offered memories.
    untargeted = case.ask()
    assert untargeted.status == "partial" and "pending_clarification_exists" in untargeted.evidence.gaps
    assert [r.memory_id for r in untargeted.evidence.records] == [fact]

    if target_field == "comparison":
        item = item.model_copy(update={"comparison": item.comparison.model_copy(update={"target_memory_id": other})})
    else:
        proposal = proposal.model_copy(update={"target_memory_id": other})
        item = item.model_copy(update={"deferred": item.deferred.model_copy(update={"proposal": proposal})})
    monkeypatch.setattr(case.store, "clarifications", lambda session_id: (item,))

    answered = case.ask()
    assert answered.status == "supported" and "pending_clarification_exists" not in answered.evidence.gaps
    assert [r.memory_id for r in answered.evidence.records] == [fact]
    assert "pending_clarifications" not in case.answer_input()

    case.responses.need["wants_list"] = True
    listed = case.ask()
    assert listed.status == "supported" and listed.evidence.gaps.count("pending_clarification_exists") == 1
    assert [summary["source_id"] for summary in case.answer_input()["pending_clarifications"]] == ["pending"]


@pytest.mark.parametrize("relation,obj,pending_relation,pending_obj", [
    ("参观学习", "绍兴", "参访学艺", "绍县"),
    ("最近参加的运动项目", None, "尝试", "在高山上参加挑战"),
    (None, "面条", "烹制", "面条"),
    (None, "我", "方式", "跑步"),
])
def test_non_subject_lexical_matching_arms(tmp_path, relation, obj, pending_relation, pending_obj):
    case = Scenario(tmp_path / "memory.sqlite3")
    case.write("pending", 0, pending_relation, pending_obj)
    case.responses.need = {"relation": relation, "object": obj}
    assert case.ask().status == "unknown"
    assert [s["source_id"] for s in case.answer_input()["pending_clarifications"]] == ["pending"]


def test_truncated_change_pool_does_not_target_facts_but_its_topic_can_still_match_a_list(tmp_path):
    case = Scenario(tmp_path / "memory.sqlite3")
    relations = {}
    case.responses.comparison = {"relation": "new"}
    for i, (relation, obj) in enumerate((("居住地", "杭州"), ("工作地", "宁波"), ("擅长乐器", "钢琴"))):
        memory_id, = case.write(f"fact-{i}", 0, relation, obj, intent=None).commits[0].memory_ids
        relations[memory_id] = relation

    text = "我擅长的乐器改为吉他。"
    source = SourceMessage(source_id="change", session_id="s", text=text, known_at=START, message_at=START)
    case.responses.assertion = {"explicit_intent": "change", "quote": text,
                                "content": {"subject": "我", "relation": "擅长乐器", "object": "吉他"}}
    writer = WriteApplication(store=case.store, semantic=case.semantic, retriever=MemoryRetriever(write_limit=2))
    assert writer.remember(source).deferred[0].reason == "change_candidate_scope_truncated"
    pending, = case.store.clarifications("s")
    assert pending.deferred.proposal.target_memory_id is None and pending.comparison.target_memory_id is None
    offered_topics = [relations[target.memory_id] for target in pending.candidates]
    case.responses.need = {"relation": next(topic for topic in offered_topics if topic != "擅长乐器")}
    answered = case.ask()
    assert answered.status == "supported" and "pending_clarification_exists" not in answered.evidence.gaps
    assert answered.evidence.records[0].content.relation == case.responses.need["relation"]
    assert "pending_clarifications" not in case.answer_input()

    case.responses.need = {"relation": "擅长乐器", "wants_list": True}
    listed = case.ask()
    assert listed.status == "supported" and listed.evidence.gaps.count("pending_clarification_exists") == 1
    assert [s["source_id"] for s in case.answer_input()["pending_clarifications"]] == ["change"]


@pytest.mark.parametrize("relation,obj", [
    ("2025年跑步", "完成"),           # The date alone would also meet the fuzzy ratio.
    ("锻炼", "2025年跑步"),
    ("记录", "这个月的步数"),
    ("徒步", "山地20公里"),
])
def test_shared_date_digits_and_function_words_do_not_surface_unrelated_pending(tmp_path, relation, obj):
    case = Scenario(tmp_path / "memory.sqlite3")
    assert case.write("pending", 0, relation, obj).deferred
    case.responses.need = {"relation": "2025年8月的行程", "wants_list": True}
    result = case.ask()
    assert result.status == "unknown" and "pending_clarification_exists" not in result.evidence.gaps
    assert "pending_clarifications" not in case.answer_input()
