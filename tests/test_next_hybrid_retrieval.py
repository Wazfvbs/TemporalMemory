"""Offline retrieval extension and bounded write safety checks."""

from datetime import date, datetime, timedelta, timezone
from math import hypot

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import ComparisonResult, MemoryContent, MemoryProposal, MemoryView, SourceMessage, SourceQuote, SourceSupport
from temporal_memory_next.retrieval.contracts import QueryNeed
from temporal_memory_next.retrieval.search import (
    MemoryRetriever, _numbered_subqueries, _question_target_dates, _sanitize_embed_text, _source_embedding_text,
    embedding_text,
)
from temporal_memory_next.semantic.contracts import MemoryProposalBatch
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.temporal.models import TargetTime, TimeAnnotation


AT = datetime(2026, 1, 1, tzinfo=timezone.utc)


def value(obj, project=None):
    return MemoryContent(subject="我", relation="使用", object=obj, context=(("project", project),) if project else ())


def row(i, obj=None, project=None):
    return MemoryView(memory_id=f"m{i:04}", current_version_id=f"v{i:04}", version_ids=(f"v{i:04}",),
                      recorded_at=AT, content=value(obj or f"干扰{i:04}", project))


def proposal(sid, content, **extra):
    text = f"{content.subject}{content.relation}{content.object}。"
    return MemoryProposal(proposal_id=f"{sid}-p", session_id="session", source_id=sid, raw_text=text,
                          evidence=SourceQuote(source_id=sid, start=0, end=len(text), text=text),
                          content=content, **extra)


class FixtureVectors:
    """Two controlled directions to test ranking, not a model quality benchmark."""

    def __init__(self):
        self.batches = []

    def embed(self, texts):
        self.batches.append(tuple(texts))
        terms = {"电脑", "便携计算机", "移动工作站"}
        return tuple((1.0, 0.0) if terms.intersection(text.split(" | ")) else (-1.0, 0.0) for text in texts)


def test_query_passes_only_directly_referenced_visible_sources_to_recall():
    from datetime import timedelta
    from types import SimpleNamespace

    from temporal_memory_next.application.contracts import QueryRequest
    from temporal_memory_next.application.query import QueryApplication
    from temporal_memory_next.memory.models import MemorySnapshot, MemoryVersion

    later = AT + timedelta(days=1)
    # The backdated message is learned later. The orphan is known but supports no version.
    sources = tuple(SourceMessage(source_id=sid, session_id="s", text=sid, message_at=AT, known_at=known)
                    for sid, known in (("early", AT), ("backdated", later), ("orphan", AT)))
    versions = tuple(MemoryVersion(memory_id=s.source_id, version_id=s.source_id + "-v", source_ids=(s.source_id,),
                                   recorded_at=AT, kind="add", revision=1, content=value(s.source_id))
                     for s in sources[:2])
    snapshot = MemorySnapshot(versions=versions, sources=sources)
    calls = []

    class Capture(MemoryRetriever):
        def recall(self, need, records, *, question, reference_at, sources):
            calls.append((question, reference_at, {r.memory_id for r in records}, {s.source_id for s in sources}))
            return super().recall(need, records)

    app = QueryApplication(store=SimpleNamespace(read_snapshot=lambda _: snapshot),
                           retriever=Capture(), semantic=MockSemanticAdapter())
    question = "我使用什么？"
    for cutoff, expected in ((AT, {"early"}), (later, {"early", "backdated"})):
        app.ask(QueryRequest(session_id="s", question=question, reference_at=later, known_as_of=cutoff))
        assert calls[-1] == (question, later, expected, expected)


def test_default_hybrid_recovers_last_lexical_candidate_in_batches():
    records = tuple(row(i, "便携计算机" if i == 999 else None) for i in range(1000))
    content = MemoryContent(subject="甲", relation="购买", object="电脑")
    incoming = proposal("in", content)
    lexical = MemoryRetriever().find_for_write(incoming, records)
    assert records[-1] not in lexical.candidates
    vectors = FixtureVectors()
    hybrid = MemoryRetriever(embedding=vectors)
    result = hybrid.find_for_write(incoming, records)
    assert result.candidates[0] == records[-1]
    assert (result.coverage.visible_count, result.coverage.matched_count, result.coverage.returned_count,
            result.coverage.truncated, result.coverage.enumeration_complete) == (1000, None, 50, True, False)
    assert max(map(len, vectors.batches)) <= 32 and sum(map(len, vectors.batches)) == 1001
    call_count = len(vectors.batches)
    query = QueryNeed(subject="甲", relation="购买", object="电脑")
    assert hybrid.recall(query, records).candidates == result.candidates
    assert len(vectors.batches) == call_count
    listing = hybrid.recall(query.model_copy(update={"wants_list": True}), records)
    assert len(listing.candidates) == listing.coverage.returned_count == 200
    assert listing.candidates[0] == records[-1] and listing.coverage.matched_count is None
    assert listing.coverage.truncated and not listing.coverage.enumeration_complete
    assert len(vectors.batches) == call_count


@pytest.mark.parametrize("width", [16, 96])
def test_warming_vectors_in_another_session_cannot_influence_prefix_results(width):
    records = tuple(row(i, "移动工作站" if i == 99 else None) for i in range(100))
    need = QueryNeed(relation="使用", object="电脑")
    cold = FixtureVectors()
    expected = MemoryRetriever(candidate_limit=2, embedding=cold, shortlist_width=width).recall(need, records)
    assert sum(map(len, cold.batches)) == width + 1
    vectors = FixtureVectors()
    shared = MemoryRetriever(candidate_limit=2, embedding=vectors, shortlist_width=width)
    shared.recall(need, (row(1000, "移动工作站"), row(1001, "尺子")))  # independent session's visible view
    assert any("移动工作站" in text for batch in vectors.batches for text in batch)
    assert shared.recall(need, records) == expected and shared.recall(need, records) == expected
    assert records[99] not in expected.candidates


def test_semantic_match_outranks_subject_only_match():
    class ControlledVectors:
        def embed(self, texts):
            # The broad same-subject record is orthogonal to the requested meaning.
            return tuple((0., 1.) if "工资" in text else (1., 0.) for text in texts)

    weak = row(0).model_copy(update={"content": MemoryContent(subject="司机", relation="领取", object="工资")})
    strong = row(1).model_copy(update={"content": MemoryContent(subject="驾驶员", relation="开", object="汽车")})
    retriever = MemoryRetriever(embedding=ControlledVectors())
    result = retriever.recall(QueryNeed(subject="司机"), (weak, strong))
    assert result.candidates == (strong, weak)
    assert [score for _, score in result.scores] == pytest.approx([0.8, 0.6])


@pytest.mark.parametrize(("options", "resident"), [({}, 8192), ({"vector_cache_size": 10000}, 8194)])
def test_full_pool_can_exceed_resident_vector_cache(options, resident):
    records = tuple(row(i, "移动工作站" if i == 8192 else None) for i in range(8193))
    retriever = MemoryRetriever(candidate_limit=1, embedding=FixtureVectors(), **options)
    assert retriever.recall(QueryNeed(object="电脑"), records).candidates == (records[-1],)
    assert len(retriever._vectors) == resident


def test_small_cache_updates_recency_and_evicts_only_after_all_cosines_are_scored():
    contents = tuple(value(str(i)) for i in range(7))
    texts = tuple(map(embedding_text, contents))
    raw = {text: (1.25, i - 2.5, 0.75) for i, text in enumerate(texts)}

    class Vectors:
        def embed(self, batch):
            return tuple(raw[text] for text in batch)

    retriever = MemoryRetriever(embedding=Vectors(), vector_cache_size=4)
    retriever.warm_embeddings(contents[:4])
    retriever.warm_embeddings((contents[0], contents[4]))
    assert tuple(retriever._vectors) == (texts[2], texts[3], texts[0], texts[4])
    scores = retriever.embedding_similarities(contents[0], contents[1:])
    expected = [sum(a * b for a, b in zip(raw[texts[0]], raw[text])) / (hypot(*raw[texts[0]]) * hypot(*raw[text]))
                for text in texts[1:]]
    assert scores == pytest.approx(expected, abs=1e-14, rel=1e-14)
    assert tuple(retriever._vectors) == texts[-4:]


def test_warm_embeddings_deduplicates_texts_and_evicts_oldest_after_large_batch():
    contents = tuple(value(f"物品{i}") for i in range(8193))
    vectors = FixtureVectors()
    retriever = MemoryRetriever(embedding=vectors)
    retriever.warm_embeddings((*contents, contents[-1]))
    assert sum(map(len, vectors.batches)) == len(contents)
    assert max(map(len, vectors.batches)) == 32
    assert tuple(retriever._vectors) == tuple(embedding_text(content) for content in contents[1:])


def test_list_budget_applies_after_context_filtering():
    records = tuple(row(i, project="甲" if i < 60 else "乙") for i in range(250))
    query = QueryNeed(context=(("project", "甲"),), wants_list=True)
    complete = MemoryRetriever().recall(query, records)
    assert complete.coverage.visible_count == 250
    assert complete.coverage.matched_count == complete.coverage.returned_count == 60
    assert complete.coverage.enumeration_complete and not complete.coverage.truncated
    capped = MemoryRetriever(list_candidate_limit=20).recall(query, records)
    assert capped.candidates == complete.candidates[:20] and capped.coverage.truncated
    assert capped.coverage.matched_count is None and not capped.coverage.enumeration_complete


@pytest.mark.parametrize("setting", ["shortlist_width", "write_compare_limit", "list_candidate_limit", "vector_cache_size"])
@pytest.mark.parametrize("invalid", [True, 0, -1, 1.5])
def test_budget_and_shortlist_parameters_validate_positive_integers(setting, invalid):
    with pytest.raises(ValueError, match=f"{setting}_must_be_positive"):
        MemoryRetriever(**{setting: invalid})


def test_shared_object_can_match_the_subject_of_a_write_candidate():
    related = row(2).model_copy(update={"content": MemoryContent(subject="血脂", relation="记录", object="指标")})
    other = row(1).model_copy(update={"content": MemoryContent(subject="丙", relation="记录", object="天气")})
    incoming = proposal("in", MemoryContent(subject="甲", relation="记录", object="血脂"))
    result = MemoryRetriever(write_compare_limit=1).find_for_write(incoming, (other, related))
    assert result.candidates == (related,)


def test_frequent_shared_entity_keeps_its_normal_lexical_weight():
    records = tuple(row(i).model_copy(update={"content": MemoryContent(
        subject="医生", relation="记录", object=f"记录{i}")}) for i in range(20))
    content = MemoryContent(subject="病人", relation="咨询", object="医生")
    retriever = MemoryRetriever()
    query = QueryNeed(subject=content.subject, relation=content.relation, object=content.object)
    assert retriever.find_for_write(proposal("in", content), records).scores == retriever.recall(query, records).scores


def test_explicit_targets_and_declarations_survive_project_scope():
    noise = tuple(row(i, project=f"P{i}") for i in range(1000))
    alias = row(1001).model_copy(update={"content": MemoryContent(subject="目标项目", relation="project_alias",
                                                                 object="P800", object_type="project")})
    own = row(1002, project="目标项目")
    unscoped = row(1003)
    records = (*noise, alias, own, unscoped)
    incoming = proposal("in", own.content, target_version_id="v0999", explicit_intent="correct")
    result = MemoryRetriever(write_limit=5).find_for_write(incoming, records)
    assert result.candidates[0] == noise[999]
    assert set(r.memory_id for r in result.candidates) == {"m0999", "m0800", "m1001", "m1002", "m1003"}
    assert result.coverage.enumeration_complete and result.coverage.matched_count == 5
    assert result.coverage.reason == "write_project_scope" and result.coverage.visible_count == 1003
    capped = MemoryRetriever(write_limit=2).find_for_write(incoming, records)
    assert capped.candidates == (noise[999], alias) and capped.coverage.truncated


def test_small_pool_does_not_isolate_cross_name_target_or_make_literal_collision_unique():
    aliases = row(1).model_copy(update={"content": MemoryContent(subject="甲", relation="project_alias", object="乙")})
    target = row(2).model_copy(update={"content": MemoryContent(subject="乙", relation="使用", object="Go")})
    incoming = proposal("in", target.content.model_copy(update={"subject": "甲"}), target_memory_id=target.memory_id)
    pool = (aliases, target, row(3))
    retriever = MemoryRetriever(write_limit=1)
    result = retriever.find_for_write(incoming, pool)
    assert target not in result.candidates and result.coverage.truncated
    coupled = MemoryRetriever(write_limit=2).find_for_write(incoming, pool)
    assert set(r.memory_id for r in coupled.candidates) == {target.memory_id, aliases.memory_id}
    twins = (row(4, "Go"), row(5, "Go"))
    collision = retriever.find_for_write(proposal("in", twins[0].content), twins)
    assert not collision.candidates and collision.coverage.truncated and collision.coverage.matched_count is None


class WriteFixture:
    def __init__(self, item, relation):
        self.item, self.comparison_sizes = item, []
        self.relation = relation

    def extract(self, source):
        return MemoryProposalBatch(proposals=(self.item,))

    def compare(self, item, candidates):
        self.comparison_sizes.append(len(candidates))
        return ComparisonResult(relation=self.relation)


def remember(store, retriever, sid, content, *, relation="compatible", on_stage=None, **extra):
    item = proposal(sid, content, **extra)
    semantic = WriteFixture(item, relation)
    source = SourceMessage(source_id=sid, session_id="session", text=item.raw_text, message_at=AT, known_at=AT)
    result = WriteApplication(store=store, retriever=retriever, semantic=semantic).remember(source, on_stage=on_stage)
    return result, semantic


@pytest.mark.parametrize("seeded", [False, True], ids=["empty", "nonempty"])
def test_remember_warms_remaining_proposals_without_bypassing_shortlist(tmp_path, seeded):
    def message(sid, text):
        return SourceMessage(source_id=sid, session_id="session", text=text, message_at=AT, known_at=AT)

    seed = message("seed", "我喜欢电脑、书包、雨衣、围巾。")
    incoming = message("incoming", "我喜欢电脑桌、电脑椅、电脑架、电脑屏、电脑柜。")
    semantic = MockSemanticAdapter()
    texts = tuple(embedding_text(p.content) for p in semantic.extract(incoming).proposals)
    assert len(texts) == 5

    class RecordingRetriever(MemoryRetriever):
        def __init__(self):
            super().__init__(embedding=FixtureVectors(), shortlist_width=1)
            self.results, self.call_counts = [], []

        def find_for_write(self, proposal, records, **kwargs):
            result = super().find_for_write(proposal, records, **kwargs)
            self.results.append(result)
            self.call_counts.append(len(self.embedding.batches))
            return result

    def run(warm):
        store = SQLiteStore(tmp_path / ("warm.db" if warm else "cold.db"))
        if seeded:
            WriteApplication(store=store, semantic=semantic, clock=lambda: AT).remember(seed)
        retriever = RecordingRetriever()
        if not warm:
            retriever.warm_embeddings = None
        result = WriteApplication(store=store, retriever=retriever, semantic=semantic,
                                  clock=lambda: AT).remember(incoming)
        assert result.status == "completed" and len(result.commits) == 5
        return retriever

    warm, cold = run(True), run(False)
    assert warm.results == cold.results
    batches = warm.embedding.batches
    if seeded:
        # The five proposal texts share one request. Only 电脑 enters a lexical prefix.
        prefix = embedding_text(semantic.extract(seed).proposals[0].content)
        assert batches == [texts, (prefix,)]
    else:
        # The first proposal commits with no embeddings. The other four warm together;
        # the first proposal is then embedded once in its role as a visible candidate.
        assert warm.call_counts[0] == 0
        assert batches == [texts[1:], texts[:1]]


@pytest.mark.parametrize("seeded", [False, True], ids=["empty", "nonempty"])
def test_single_proposal_uses_only_ordinary_retrieval_embeddings(tmp_path, seeded):
    store = SQLiteStore(tmp_path / "single.db")
    seed, incoming = value("电脑"), value("便携计算机")
    if seeded:
        remember(store, MemoryRetriever(), "seed", seed)
    vectors = FixtureVectors()
    result, _ = remember(store, MemoryRetriever(embedding=vectors), "incoming", incoming)
    assert result.status == "completed"
    expected = [(embedding_text(incoming), embedding_text(seed))] if seeded else []
    assert vectors.batches == expected


def test_compare_focus_only_limits_normal_adds(tmp_path):
    store = SQLiteStore(tmp_path / "focus.db")
    retriever = MemoryRetriever(write_limit=6, write_compare_limit=2)
    for i in range(4):
        assert remember(store, retriever, f"s{i}", value(f"物件{i}"))[0].status == "completed"
    for index, intent in enumerate((None, "add")):
        written, semantic = remember(store, retriever, f"add{index}", value(f"新品{index}"), explicit_intent=intent)
        assert written.status == "completed" and semantic.comparison_sizes == [2]
    for intent in ("correct", "change", "withdraw"):
        _, semantic = remember(store, retriever, intent, value("其他工具"), explicit_intent=intent)
        assert semantic.comparison_sizes == [6]

    records = tuple(row(i) for i in range(6))
    alias = proposal("alias", MemoryContent(subject="甲", relation="project_alias", object="乙"))
    assert len(retriever.find_for_write(alias, records).candidates) == 6
    capped = MemoryRetriever(write_limit=3, write_compare_limit=10)
    assert len(capped.find_for_write(proposal("add", value("新物件")), records).candidates) == 3


def test_public_write_continues_beyond_51_and_skips_truncated_revisions(tmp_path):
    store = SQLiteStore(tmp_path / "bounded.db")
    seed = MemoryRetriever()
    for i in range(51):
        result, _ = remember(store, seed, f"s{i}", value(f"物品{i}", "家"))
        assert result.status == "completed"
        assert not result.warnings
    for relation in ("new", "compatible"):
        added, semantic = remember(store, seed, relation, value(relation, "家"), relation=relation)
        assert semantic.comparison_sizes == [50]
        assert added.status == "completed" and len(added.commits) == 1
        assert added.changes[0].reason == "new_memory_bounded_scope"
        assert added.warnings == (f"bounded_write_scope:{relation}-p",)
    limited = MemoryRetriever(write_limit=5)
    for intent in ("withdraw", "correct", "change"):
        events = []
        def record_stage(stage, status, ids, **meta):
            if stage == "comparison":
                events.append((status, meta["proposal_id"]))
        revised, semantic = remember(store, limited, intent, value("另一物品", "家"),
                                     explicit_intent=intent, on_stage=record_stage)
        assert not semantic.comparison_sizes and events == [("skipped", f"{intent}-p")]
        assert revised.status == "needs_clarification" and not revised.commits and not revised.warnings
        assert revised.deferred[0].reason == "change_candidate_scope_truncated"
    reopened = SQLiteStore(store.path).read_snapshot("session")
    assert len(reopened.versions) == 53 and all(v.kind == "add" for v in reopened.versions)


def test_empty_bounded_pool_cannot_turn_literal_collisions_into_a_new_fact(tmp_path):
    store = SQLiteStore(tmp_path / "collisions.db")
    content = value("尺子")
    for modality in ("fact", "preference"):
        result, _ = remember(store, MemoryRetriever(), modality, content.model_copy(update={"modality": modality}))
        assert result.status == "completed"
    repeated, semantic = remember(store, MemoryRetriever(write_limit=1), "again", content)
    assert not semantic.comparison_sizes
    assert repeated.status == "needs_clarification" and not repeated.commits


def test_invalid_embedding_batch_does_not_poison_cache_or_silently_retry():
    class BadOnce(FixtureVectors):
        def embed(self, texts):
            result = super().embed(texts)
            return (*result[:-1], (1.0,)) if len(self.batches) == 1 else result

    adapter = BadOnce()
    retriever = MemoryRetriever(embedding=adapter)
    records = (row(1), row(2))
    with pytest.raises(ValueError, match="embedding_dimension_mismatch"):
        retriever.recall(QueryNeed(), records)
    assert len(adapter.batches) == 1
    assert retriever.recall(QueryNeed(), records).coverage.enumeration_complete
    assert adapter.batches[0] == adapter.batches[1]


def test_bad_later_warm_batch_preserves_validated_cache():
    class BadWarmBatch(FixtureVectors):
        max_batch_size = 2

        def embed(self, texts):
            vectors = super().embed(texts)
            return ((float("nan"), 0.0),) if len(self.batches) == 3 else vectors

    adapter = BadWarmBatch()
    retriever = MemoryRetriever(embedding=adapter)
    existing = value("已缓存")
    retriever.warm_embeddings((existing,))
    contents = tuple(value(f"新物件{i}") for i in range(3))
    with pytest.raises(ValueError, match="embedding_invalid_vector"):
        retriever.warm_embeddings(contents)
    assert tuple(retriever._vectors) == (embedding_text(existing),)
    retriever.warm_embeddings(contents)
    assert adapter.batches[1:3] == adapter.batches[3:]


def test_full_question_recovers_a_synonym_that_the_broad_structured_need_misses():
    need = QueryNeed(subject="我", relation="讨论")
    question = "那次聊的是哪种握手协议？"
    records = (row(1, "报销单"), row(2, "安全套接字"))

    class ProtocolVectors(FixtureVectors):
        def embed(self, texts):
            self.batches.append(tuple(texts))
            vectors = {question: (1., 0., 0.), embedding_text(records[1].content): (1., 0., 0.),
                       embedding_text(need): (0., 0., 1.)}
            return tuple(vectors.get(text, (0., 1., 0.)) for text in texts)

    def run(**kwargs):
        adapter = ProtocolVectors()
        retrieved = MemoryRetriever(embedding=adapter, candidate_limit=1, vector_cache_size=1).recall(
            need, records, **kwargs)
        return retrieved, adapter.batches

    legacy, batches = run()
    assert legacy.candidates == records[:1]
    assert run(question=None, reference_at=AT) == run(question="   ") == (legacy, batches)
    ranked, batches = run(question=question)
    assert ranked.candidates == records[1:]
    assert batches == [(embedding_text(need), question, *(embedding_text(r.content) for r in records))]


def test_numbered_views_share_one_embedding_batch_and_balance_six_events():
    numbered = ("1.", "2、", "3)", "4）", "（5）", "(6)")
    events = tuple(f"第{i}组线索" for i in range(6))
    question = "按时间排序\n" + "\n".join(f"{n} {event}" for n, event in zip(numbered, events))
    assert _numbered_subqueries(question) == events
    assert not _numbered_subqueries("1. 唯一非空子项\n2、   ")
    assert len(_numbered_subqueries("\n".join(f"{i}. 子项{i}" for i in range(15)))) == 12
    # Eight equivalents of event 0 would occupy all slots under a global Top-6.
    group_ids = [0] * 8 + list(range(1, 6))
    records = tuple(row(i, f"事件记录{i}") for i in range(len(group_ids)))
    groups = dict(zip(events, range(6)))
    groups.update((embedding_text(record.content), group) for record, group in zip(records, group_ids))

    class EventVectors(FixtureVectors):
        def embed(self, texts):
            self.batches.append(tuple(texts))
            return tuple(tuple(float(groups.get(text) == axis) for axis in range(6)) for text in texts)

    vectors = EventVectors()
    retriever = MemoryRetriever(embedding=vectors, candidate_limit=6, vector_cache_size=1)
    need = QueryNeed(relation="回忆")
    result = retriever.recall(need, tuple(reversed(records)), question=question)
    assert result.candidates == (records[0], *records[8:])
    assert result.coverage.returned_count == 6 and result.coverage.truncated
    assert len(vectors.batches) == 1 and vectors.batches[0][:7] == (*events, embedding_text(need))
    assert len(retriever._vectors) == 1


def test_entity_bonus_counts_distinct_rare_mentions_in_scope_and_excludes_self_subjects():
    records = tuple(row(i, "市场行情") for i in range(12))
    target = row(99, "渡鸦卫星", project="北斗工程")
    personal = row(12).model_copy(update={"content": value("泛话题").model_copy(update={"subject": "冯浩然"})})
    question = "冯浩然提过的市场行情、渡鸦卫星、北斗工程有什么联系？"
    pool = (*records, personal, target)
    need = QueryNeed()
    result = MemoryRetriever().recall(need, pool, question=question, subject_aliases=("冯浩然",))
    scores = dict(result.scores)
    assert scores[target.memory_id] == pytest.approx(1.16)
    assert all(scores[r.memory_id] == 1.0 for r in (*records, personal))
    vectors = FixtureVectors()
    hybrid = MemoryRetriever(embedding=vectors, shortlist_width=1, candidate_limit=1)
    best = hybrid.recall(need, pool, question=question, subject_aliases=("冯浩然",))
    assert best.candidates == (target,) and best.scores[0][1] == pytest.approx(1.16)
    assert vectors.batches == [(embedding_text(need), question, embedding_text(target.content))]


@pytest.mark.parametrize(("question", "expected_day", "anchor"), [
    ("4月30日出行135天后去了哪儿？", "2025-09-12", "2025-04-30"),
    ("2025年6月22号出发后的7个星期做了什么？", "2025-08-10", "2025-06-22"),
    ("12月1日聚餐的281天前发生了什么？", "2025-02-23", "2025-12-01"),
    ("2025-06-29的第二天去了哪儿？", "2025-06-30", "2025-06-29"),
    ("12月31日之后第1周的日程？", "2026-01-07", "2025-12-31"),
])
def test_offset_dates_boost_the_computed_day_anchor_and_neighbors(question, expected_day, anchor):
    reference = AT.replace(year=2025)
    target, origin = map(date.fromisoformat, (expected_day, anchor))
    assert _question_target_dates(question, reference) == ((target, origin), ())
    neighbor = row(1)
    neighbor = neighbor.model_copy(update={"content": neighbor.content.model_copy(update={
        "time": TimeAnnotation(observed_on=target + timedelta(days=1))})})
    known_target = row(2).model_copy(update={"source_ids": ("source-day",)})
    planned = row(3)
    planned = planned.model_copy(update={"content": planned.content.model_copy(update={
        "target_time": TargetTime(expression=anchor, earliest=origin)})})
    instant = datetime.combine(target, reference.timetz())
    source = SourceMessage(source_id="source-day", session_id="s", message_at=instant, known_at=AT, text="记录")
    distractor = row(0).model_copy(update={"recorded_at": instant})
    records = (distractor, neighbor, known_target, planned)
    need = QueryNeed()
    result = MemoryRetriever().recall(need, records, question=question, reference_at=reference, sources=(source,))
    assert result.candidates == (known_target, planned, neighbor, distractor)
    assert [score for _, score in result.scores] == pytest.approx([1.22, 1.22, 1.10, 1.0])
    hybrid = MemoryRetriever(embedding=FixtureVectors(), shortlist_width=1, candidate_limit=1)
    best = hybrid.recall(need, records, question=question, reference_at=reference, sources=(source,))
    assert best.candidates == (known_target,) and best.scores[0][1] == pytest.approx(1.22)


def test_months_are_used_only_in_absence_of_valid_days_and_invalid_dates_are_skipped():
    reference = AT.replace(year=2025)
    question = "2024年12月和今年3月份记录了什么？"
    assert _question_target_dates(question, reference) == ((), ((2024, 12), (2025, 3)))
    assert _question_target_dates("2025年2月30日和13月份", reference) == ((), ())
    assert _question_target_dates("9999-12-31次日", reference) == ((date.max,), ())
    assert _question_target_dates("9月份和2024-12-12", reference) == ((date(2024, 12, 12),), ())
    first, second = row(2), row(3)
    first = first.model_copy(update={"content": first.content.model_copy(update={
        "time": TimeAnnotation(valid_from=date(2024, 12, 1))})})
    second = second.model_copy(update={"content": second.content.model_copy(update={
        "time": TimeAnnotation(observed_at=reference.replace(month=3, day=5))})})
    result = MemoryRetriever().recall(QueryNeed(), (row(1), first, second),
                                      question=question, reference_at=reference)
    assert result.candidates == (first, second, row(1))
    assert [score for _, score in result.scores] == pytest.approx([1.08, 1.08, 1.0])


def source(sid, text):
    return SourceMessage(source_id=sid, session_id="s", message_at=AT, known_at=AT, text=text)


def supported_row(index, obj, ids, *, relation="使用"):
    record = row(index, obj)
    return record.model_copy(update={"direct_support": tuple(SourceSupport(source_id=sid) for sid in ids),
                                     "content": record.content.model_copy(update={"relation": relation})})


@pytest.mark.parametrize("use_embedding", [False, True])
def test_query_diversifies_primary_sources_only_when_sources_and_question_are_supplied(use_embedding):
    need = QueryNeed(relation="使用")
    sources = tuple(source(sid, "记录") for sid in ("日记", "通话", "照片"))
    top = tuple(supported_row(i, "器材", ("日记", "照片")) for i in range(6))
    others = tuple(supported_row(i + 6, "器材", (s.source_id,), relation="收藏") for i, s in enumerate(sources[1:]))
    records = (*top, *others)
    retriever = MemoryRetriever(candidate_limit=4, embedding=FixtureVectors() if use_embedding else None)
    question = "有哪些记录？"
    ranked = retriever.recall(need, records, question=question, sources=sources)
    assert ranked.candidates == (*top[:2], *others)
    assert ranked.coverage.truncated and ranked.coverage.returned_count == 4
    assert ranked.scores[0][1] > ranked.scores[-1][1]
    assert retriever.recall(need, records, question=question).candidates == top[:4]
    assert retriever.recall(need, records, question=None, sources=sources) == retriever.recall(need, records)

    if use_embedding:
        numbered = retriever.recall(need, records, question="1. 第一项\n2. 第二项", sources=sources)
        assert numbered.candidates == top[:4]


def test_query_refills_from_same_source_in_rank_order_and_does_not_limit_unsourced_candidates():
    src = source("笔记", "记录")
    same = tuple(supported_row(i, "器材", (src.source_id,)) for i in range(6))
    other = row(6).model_copy(update={"content": value("器材").model_copy(update={"relation": "收藏"})})
    retriever = MemoryRetriever(candidate_limit=4)
    def recall(records):
        return retriever.recall(QueryNeed(relation="使用"), records, question="有哪些记录？", sources=(src,)).candidates

    assert recall((*reversed(same), other)) == (*same[:3], other)
    unsourced = tuple(row(i) for i in range(4))
    assert recall((*reversed(unsourced), *same[4:])) == unsourced


def test_source_dense_recall_only_fuses_eligible_visible_documents_for_a_question():
    need = QueryNeed()
    question = "我报的是哪个级别？"
    detail = source("note", "本次报名日语初级课程")
    hidden = source("other", "未传入的初级课程")
    unrelated = source("unused", "未被引用的初级课程")
    bulk = tuple(source(f"bulk-{i}", f"第{i}份日语初级课程记录") for i in range(11))
    many = [s.source_id for s in bulk]
    target = supported_row(5, "日语课程", (detail.source_id,))
    pool = (supported_row(0, "无关", (hidden.source_id,)),
            supported_row(1, "同名", many, relation="self_alias"),
            supported_row(2, "同名", (detail.source_id,), relation="self_alias"),
            supported_row(3, "长期课程", (*many, detail.source_id)), target)
    sources = (detail, unrelated, *bulk)

    class CourseVectors(FixtureVectors):
        def embed(self, texts):
            self.batches.append(tuple(texts))
            return tuple((1., 0., 0.) if text == question or "初级课程" in text else
                         (0., 1., 0.) if text == embedding_text(need) else (0., 0., 1.) for text in texts)

    def run(question, sources, *, width=None):
        adapter = CourseVectors()
        result = MemoryRetriever(embedding=adapter, shortlist_width=width, vector_cache_size=1).recall(
            need, pool, question=question, sources=sources)
        return result, adapter.batches

    legacy, base_batches = run(None, ())
    assert run(None, sources) == (legacy, base_batches)
    without_sources, ungrounded_batches = run(question, ())
    assert without_sources.candidates[0] == pool[0]
    assert not any(text.startswith("[") for batch in ungrounded_batches for text in batch)
    result, batches = run(question, sources)
    assert result.candidates[0] == target
    assert dict(result.scores)[target.memory_id] == pytest.approx(1.0)
    assert all(dict(result.scores)[r.memory_id] == pytest.approx(0.6) for r in pool[:-1])
    assert [s for batch in batches for s in batch if s.startswith("[")] == [_source_embedding_text(detail)]
    _, prefix_batches = run(question, sources, width=1)
    assert not any(text.startswith("[") for batch in prefix_batches for text in batch)


def test_source_cosines_also_feed_each_numbered_subquery_before_lru_eviction():
    first, second = "展览开幕", "报班情况"
    sources = (source("a", "策展人致辞"), source("b", "填写报名表"))
    pool = (supported_row(0, "记录甲", ("a",)), supported_row(1, "记录乙", ("a",)),
            supported_row(2, "记录丙", ("b",)))
    groups = {first: 0, _source_embedding_text(sources[0]): 0,
              second: 1, _source_embedding_text(sources[1]): 1}

    class EventVectors(FixtureVectors):
        def embed(self, texts):
            self.batches.append(tuple(texts))
            return tuple(tuple(float(groups.get(text) == i) for i in (0, 1)) for text in texts)

    adapter = EventVectors()
    retriever = MemoryRetriever(candidate_limit=2, embedding=adapter, vector_cache_size=1)
    result = retriever.recall(QueryNeed(), pool, question="1.展览\x00开幕\n2.报班\x07情况", sources=sources)
    assert result.candidates == (pool[0], pool[2])
    assert adapter.batches == [(first, second, embedding_text(QueryNeed()), *(embedding_text(r.content) for r in pool),
                                *(_source_embedding_text(s) for s in sources))]
    assert len(retriever._vectors) == 1


def test_rare_source_phrases_combine_with_entity_hits_without_repeats_or_extra_bonus():
    sources = (source("book", "参加cFa课程，读完街头回响。Metro"),
               source("acronym", "CFA，与 cfa 课程。Metro"),
               source("quoted", "片子别名是最后一班。Metro"),
               *(source(str(i), "常见的 Metro 记录") for i in range(11)))
    ids = tuple(s.source_id for s in sources)
    pool = (supported_row(0, "干扰", ("0",)), supported_row(1, "CFA", ("acronym",)),
            supported_row(2, "额外线索", ("book", "acronym")), supported_row(3, "图书", ("quoted",)),
            supported_row(4, "超大记录", ids), supported_row(5, "姓名", ("book",), relation="self_alias"))
    question = 'CFA 和 Metro 记录里的《街头回响》、“额外线索”、"最后一班"和「街头回响」有关吗？'
    result = MemoryRetriever().recall(QueryNeed(), pool, question=question, sources=sources)
    assert result.candidates[0] == pool[2]
    assert [dict(result.scores)[r.memory_id] for r in pool] == pytest.approx([1, 1.08, 1.16, 1.08, 1, 1])


def test_embedding_input_sanitizes_controls_preserves_dates_and_limits_sent_text():
    assert _sanitize_embed_text("\x00  甲 \t\t 乙\x0b \n\n 丙  丁 \x7f") == "甲\t乙\n丙 丁"
    assert _sanitize_embed_text("中文\ud800姓名🙂", max_chars=5) == "中文姓名🙂"
    early_date = source("dated", "日记 2026-01-01  开课")
    assert _source_embedding_text(early_date) == "日记 2026-01-01 开课"
    assert _source_embedding_text(source("late-date", "段" * 40 + "2026-01-01")).startswith("[2026-01-01] ")
    blank = source("blank", " \t\x00\x9f")
    assert not _source_embedding_text(blank)
    long_source = source("long", "\x00课程" + "课" * 1250)
    query = "\x00问  话" + "题" * 1250
    sources = (long_source, blank)
    term = "原样  字段"
    need = QueryNeed(subject=term)
    record = supported_row(0, term, (long_source.source_id, blank.source_id))
    adapter = FixtureVectors()
    MemoryRetriever(embedding=adapter).recall(need, (record,), question=query, sources=sources)
    assert adapter.batches == [(embedding_text(need), ("问 话" + "题" * 1250)[:1200],
                                embedding_text(record.content), ("[2026-01-01] 课程" + "课" * 1250)[:1200])]


@pytest.mark.parametrize(("question", "first", "last"), [
    ("2025年9月7日至11日", "2025-09-07", "2025-09-11"),
    ("8月11日至12日", "2025-08-11", "2025-08-12"),
    ("3月12日至20日", "2025-03-12", "2025-03-20"),
    ("2月2-4日", "2025-02-02", "2025-02-04"),
    ("8月28日到9月2日", "2025-08-28", "2025-09-02"),
    ("12月31日到1月2日", "2025-12-31", "2026-01-02"),
    ("2024年2月28日到3月1日", "2024-02-28", "2024-03-01"),
    ("2025-09-07", "2025-09-07", "2025-09-07"),
    ("1月1日至16日", "2025-01-01", "2025-01-16"),
])
def test_explicit_calendar_ranges_expand_in_chronological_order(question, first, last):
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    expected = tuple(start + timedelta(days=i) for i in range((end - start).days + 1))
    assert _question_target_dates(question, AT.replace(year=2025)) == (expected, ())


@pytest.mark.parametrize("question", ["1月1日至17日", "1月5日至1日", "2月27日至30日", "2月27日出发十一天后"])
def test_invalid_ranges_and_unsupported_quantities_keep_only_independent_days(question):
    days, months = _question_target_dates(question, AT.replace(year=2025))
    assert len(days) == 1 and not months


@pytest.mark.parametrize(("question", "anchor", "offset"), [
    ("9月5日夜游橘子洲后，过了71天", "09-05", 71),
    ("12月30日接妹妹的前两天", "12-30", -2),
    ("6月1日出发后的两周", "06-01", 14),
    ("6月1日出发前三天", "06-01", -3),
    ("6月1日出发两天前", "06-01", -2),
    ("6月1日出发两天后", "06-01", 2),
    ("6月1日出发两周后", "06-01", 14),
    ("6月1日出发十天后", "06-01", 10),
    ("1月1日" + "甲" * 45 + "之后, 过了三天", "01-01", 3),
])
def test_offsets_accept_chinese_quantities_and_separated_directions(question, anchor, offset):
    origin = date.fromisoformat("2025-" + anchor)
    assert _question_target_dates(question, AT.replace(year=2025)) == ((origin + timedelta(days=offset), origin), ())


def test_schedule_window_ranks_visible_dates_once_and_preserves_legacy_neighbors():
    reference = AT.replace(year=2025, month=7, day=28)
    deltas = tuple(range(-8, 4))
    sources = tuple(source(str(n), "身体状态").model_copy(update={"message_at": reference + timedelta(days=n)})
                    for n in deltas)
    records = tuple(supported_row(i, "状况记录", (s.source_id,)) for i, s in enumerate(sources))
    question = "我计划在7月28日去徒步，这个安排怎么样？"
    result = MemoryRetriever().recall(QueryNeed(), records, question=question, reference_at=reference, sources=sources)
    scores = dict(result.scores)
    assert [scores[r.memory_id] for r in records] == pytest.approx([1, *[1.12] * 7, 1.22, 1.12, 1.12, 1])

    facts = tuple(r.model_copy(update={"content": r.content.model_copy(update={
        "time": TimeAnnotation(observed_on=s.message_at.date())})}) for r, s in zip(records, sources))
    for text, visible in [(question, ()), ("7月28日去了哪里", sources)]:
        scores = dict(MemoryRetriever().recall(QueryNeed(), facts, question=text, reference_at=reference,
                                               sources=visible).scores)
        assert [scores[r.memory_id] for r in facts] == pytest.approx([*[1] * 7, 1.10, 1.22, 1.10, 1, 1])


def test_schedule_window_clips_at_calendar_bounds_and_excludes_all_anchors():
    from temporal_memory_next.retrieval.search import _schedule_window_days

    anchors = (date.min, date.min + timedelta(days=1), date.max)
    days = _schedule_window_days("这个安排合理吗？", anchors)
    assert days == {date.min + timedelta(days=2), date.min + timedelta(days=3),
                    *(date.max - timedelta(days=n) for n in range(1, 8))}


@pytest.mark.parametrize("question", ["我目前状态如何", "最近进展如何", "能否增加训练量"])
def test_recency_ranks_latest_nonfuture_date_only_for_current_state_questions(question):
    ages = (-1, 0, 7, 8, 21, 22, 45, 46, 60)
    sources = tuple(source(str(age), "身体状态").model_copy(update={"message_at": AT - timedelta(days=age)})
                    for age in ages)
    records = tuple(supported_row(i, "状况记录", (s.source_id,)) for i, s in enumerate(sources))
    # A future target and an older source leave the latest past observation in force.
    records = (*records[:-1], records[-1].model_copy(update={"content": records[-1].content.model_copy(update={
        "time": TimeAnnotation(observed_on=AT.date() - timedelta(days=40)),
        "target_time": TargetTime(expression="下月", earliest=AT.date() + timedelta(days=30))})}))

    def scores(text, visible=sources, reference=AT):
        result = MemoryRetriever().recall(QueryNeed(), records, question=text, reference_at=reference, sources=visible)
        by_id = dict(result.scores)
        return [by_id[r.memory_id] for r in records]

    assert scores(question) == pytest.approx([1, 1.10, 1.10, 1.06, 1.06, 1.03, 1.03, 1, 1.03])
    assert scores("情况如何") == scores(question, visible=()) == scores(question, reference=None) == [1] * len(ages)
    assert scores(question + "？另请说明2024年7月1日的情况") == [1] * len(ages)
    assert scores(question + "？另请说明2024年7月份的情况") == [1] * len(ages)


@pytest.mark.parametrize("question", ["9月7日至11日训练", "9月7日训练两天后"])
def test_range_and_chinese_offset_bonuses_require_visible_source_context(question):
    reference = AT.replace(year=2025)
    record = row(1)
    record = record.model_copy(update={"content": record.content.model_copy(update={
        "time": TimeAnnotation(observed_on=date(2025, 9, 9))})})
    retriever = MemoryRetriever()
    def score(sources):
        return retriever.recall(QueryNeed(), (record,), question=question, reference_at=reference,
                                sources=sources).scores[0][1]

    assert score(()) == 1
    assert score((source("marker", "记录"),)) == pytest.approx(1.22)
