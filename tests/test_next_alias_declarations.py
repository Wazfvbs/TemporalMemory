"""The user's own explicit identity statements are the evidence for cross-name reads."""

from datetime import datetime, timezone

import pytest

from temporal_memory_next.bootstrap import build_backend
from temporal_memory_next.memory.changes import propose_change
from temporal_memory_next.memory.models import ComparisonResult, MemoryContent, MemoryView, SourceMessage
from temporal_memory_next.memory.project_aliases import ProjectAliases
from temporal_memory_next.memory.views import select_views
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter
from temporal_memory_next.temporal.models import QueryTimeScope


def message(day, text):
    at = datetime(2026, 6, day, 9, tzinfo=timezone.utc)
    return SourceMessage(source_id=f"s{day}", session_id="projects", text=text, message_at=at, known_at=at)


def test_direct_graph_replays_competing_sources_at_their_knowledge_cutoffs(tmp_path):
    backend = build_backend(tmp_path / "aliases.sqlite")
    messages = [
        message(1, "我 1 号说的北辰就是晨星项目。"),
        message(2, "晨星项目和北辰是同一个项目。"),
        message(3, "晨星项目也叫银帆。"),
        message(4, "北辰和晨星项目是两个项目。"),
    ]
    outcomes = [backend["write"].remember(s) for s in messages]
    assert [outcome.changes[0].kind for outcome in outcomes] == ["add", "merge", "add", "add"]

    snapshot = backend["store"].read_snapshot("projects")
    def names(day, name):
        at = messages[day - 1].known_at
        visible = select_views(snapshot, QueryTimeScope(reference_at=at, known_as_of=at))
        return ProjectAliases.from_visible(visible, sources=snapshot.sources).lookup(name)

    assert names(1, "北辰").accepted["晨星项目"][0].source_ids == ("s1",)
    assert names(2, "晨星项目").accepted["北辰"][0].source_ids == ("s1", "s2")
    assert set(names(3, "北辰").accepted) == {"晨星项目"}
    assert names(4, "北辰").accepted == {}
    assert {sid for row in names(4, "晨星项目").disputed["北辰"] for sid in row.source_ids} == {"s1", "s2", "s4"}
    assert set(names(4, "晨星项目").accepted) == {"银帆"}


@pytest.mark.parametrize("text,quote", [
    ("同事说北辰就是银帆。", "北辰就是银帆"),
    ("如果北辰就是银帆，事情就好办了。", "北辰就是银帆"),
    ("我没说过「北辰就是银帆」。", "北辰就是银帆"),
    ("北辰以后改名为银帆。", "北辰以后改名为银帆。"),
    ("我猜北辰就是银帆。", "我猜北辰就是银帆。"),
    ("北辰就是银帆吗？", "北辰就是银帆"),
    ("北辰和银帆是两个项目。", "北辰和银帆是两个项目。"),
    ("北辰和银帆都使用 Go。", "北辰和银帆都使用 Go。"),
])
def test_positive_model_claim_without_direct_user_evidence_is_retained_for_review(text, quote):
    class Transport:
        def complete(self, *, task, payload):
            assert task == "extract"
            return {"assertions": [{"quote": quote, "content": {
                "subject": "北辰", "relation": "project_alias", "object": "银帆", "object_type": "project",
            }}]}

    source = message(1, text)
    proposed, = RemoteSemanticAdapter(Transport()).extract(source).proposals
    decision = propose_change(proposed, (), ComparisonResult(), recorded_at=source.known_at)
    assert decision.deferred.proposal == proposed
    assert decision.deferred.reason == "project_alias_declaration_needs_confirmation"


def test_existing_open_relation_and_unsupported_sources_cannot_forge_alias_witnesses(tmp_path):
    backend = build_backend(tmp_path / "aliases.sqlite")
    first = message(1, "星河-01项目也叫银帆。")
    backend["write"].remember(first)
    row, = backend["store"].snapshot("projects")
    other = message(2, "同事说星河-01项目也叫银帆。")
    row = row.model_copy(update={"source_ids": ("s1", "s2")})
    assert not ProjectAliases.from_visible((row,), sources=(other,)).lookup("银帆").accepted
    witness, = ProjectAliases.from_visible((row,), sources=(first, other)).lookup("银帆").accepted["星河-01项目"]
    assert witness.source_ids == ("s1",)


def test_negative_declaration_does_not_establish_identity_without_a_positive_source(tmp_path):
    backend = build_backend(tmp_path / "aliases.sqlite")
    backend["write"].remember(message(1, "北辰和银帆不是同一个项目。"))
    names = ProjectAliases.from_visible(backend["store"].snapshot("projects")).lookup("北辰")
    assert names.accepted == names.disputed == {}


@pytest.mark.parametrize("content_update", [
    {"condition": "若获批"}, {"modality": "hypothesis"}, {"polarity": "unknown"},
    {"context": (("project", "第三项目"),)}, {"object": "北辰"},
])
def test_qualified_or_reflexive_alias_proposals_do_not_expand_scope(content_update):
    source = message(1, "北辰就是银帆。")
    proposed, = MockSemanticAdapter().extract(source).proposals
    changed = proposed.model_copy(update={"content": proposed.content.model_copy(update=content_update)})
    assert propose_change(changed, (), ComparisonResult(), recorded_at=source.known_at).deferred


@pytest.mark.parametrize("text,subject", [
    ("同事说银帆就是北辰。", "同事说银帆"),
    ("我猜银帆就是北辰。", "我猜银帆"),
    ("我就是北辰。", "我"),
    ("对方表示北极星项目就是北辰。", "对方表示北极星项目"),
    ("银帆并不就是北辰。", "银帆并不"),
])
def test_contaminated_or_deictic_name_is_not_a_project_identifier(text, subject):
    claim, = MockSemanticAdapter().extract(message(1, "银帆就是北辰。")).proposals
    claim = claim.model_copy(update={
        "raw_text": text, "content": claim.content.model_copy(update={"subject": subject}),
        "evidence": claim.evidence.model_copy(update={"start": 0, "end": len(text), "text": text}),
    })
    assert propose_change(claim, (), ComparisonResult(), recorded_at=message(1, text).known_at).deferred


def test_delimited_long_project_names(tmp_path):
    backend = build_backend(tmp_path / "long.sqlite")
    original = message(1, "「自然语言处理研究课题」也叫「对话与认知工程」。")
    backend["write"].remember(original)
    aliases = ProjectAliases.from_visible(backend["store"].snapshot("projects"), sources=(original,))
    assert set(aliases.lookup("对话与认知工程").accepted) == {"自然语言处理研究课题"}


@pytest.mark.parametrize("left,right", [
    ("北极星项目", "启明星"),
    ("区域公共数据治理工程", "森林"),
    ("自然语言处理研究课题", "NLP2026-B2.3"),
    ("航天试验A-02", "FY2026-03"),
])
def test_unquoted_names_and_project_identifiers_use_the_same_source_check(left, right):
    source = message(1, f"{left}也叫{right}。")
    proposed, = MockSemanticAdapter().extract(source).proposals
    assert (proposed.content.subject, proposed.content.object) == (left, right)
    assert propose_change(proposed, (), ComparisonResult(), recorded_at=source.known_at).change_set


@pytest.mark.parametrize("intent,expected", [(None, "add"), ("correct", "defer"), ("withdraw", "defer")])
def test_comparison_cannot_change_the_original_project_of_a_fact(tmp_path, intent, expected):
    backend = build_backend(tmp_path / "physical.sqlite")
    original = message(1, "银帆就是北辰。")
    result = backend["write"].remember(original)
    declaration, = backend["store"].snapshot("projects")
    old_tool = MemoryContent(subject="银帆", relation="使用", object="Go")
    candidate = MemoryView(memory_id="tool", current_version_id="tool:v1", source_ids=("tool-source",),
                           content=old_tool, recorded_at=original.known_at)
    proposal = result.proposals[0].model_copy(update={
        "content": old_tool.model_copy(update={"subject": "北辰"}), "explicit_intent": intent,
    })
    comparison = ComparisonResult(relation="equivalent", same_identity=True, target_memory_id="tool")
    decision = propose_change(proposal, (declaration, candidate), comparison, recorded_at=original.known_at,
                              sources=(original,))
    if expected == "add":
        change, = decision.change_set.changes
        assert (change.kind, change.proposal.content.subject, change.target_memory_id) == ("add", "北辰", None)
    else:
        assert decision.deferred.reason == "project_revision_requires_literal_scope"


def test_failed_alias_commit_creates_no_identity_evidence(tmp_path, monkeypatch):
    from temporal_memory_next.application.events import StageFailure

    backend = build_backend(tmp_path / "failed.sqlite")
    def fail(_change):
        raise RuntimeError("simulated commit failure")
    monkeypatch.setattr(backend["store"], "commit", fail)
    original = message(1, "银帆就是北辰。")
    with pytest.raises(StageFailure) as failure:
        backend["write"].remember(original)
    assert failure.value.result.source_saved and failure.value.result.pending_proposal_ids
    snapshot = backend["store"].read_snapshot("projects")
    assert snapshot.sources == (original,) and not snapshot.versions
