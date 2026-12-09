"""Offline retrieval extension and bounded write safety checks."""

from datetime import datetime, timezone
from math import hypot

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import ComparisonResult, MemoryContent, MemoryProposal, MemoryView, SourceMessage, SourceQuote
from temporal_memory_next.retrieval.contracts import QueryNeed
from temporal_memory_next.retrieval.search import MemoryRetriever, embedding_text
from temporal_memory_next.semantic.contracts import MemoryProposalBatch
from temporal_memory_next.semantic.mock import MockSemanticAdapter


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
