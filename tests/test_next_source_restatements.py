"""Restatements are idempotent while distinct observations remain traceable."""

from datetime import date, datetime, timezone

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.events import StageFailure
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import ComparisonResult, MemoryContent, MemoryProposal, SourceMessage, SourceQuote
from temporal_memory_next.semantic.contracts import MemoryProposalBatch
from temporal_memory_next.semantic.mock import RecordedResponseAdapter
from temporal_memory_next.temporal.models import TimeAnnotation


NOW = datetime(2026, 1, 15, tzinfo=timezone.utc)


def fixed_message(source_id, text, objects):
    source = SourceMessage(session_id="preferences", source_id=source_id, text=text, message_at=NOW, known_at=NOW)
    proposals = tuple(
        MemoryProposal(
            proposal_id=f"{source_id}:p{index}", source_id=source_id, session_id=source.session_id,
            raw_text=text, evidence=SourceQuote(source_id=source_id, start=0, end=len(text), text=text),
            content=MemoryContent(subject="我", relation="喜欢", object=value, modality="preference"),
        )
        for index, value in enumerate(objects)
    )
    return source, proposals


def write(store, message, *, comparisons=None, on_stage=None):
    source, proposals = message
    responses = {("extract", source.source_id): MemoryProposalBatch(proposals=proposals)}
    for proposal in proposals:
        responses["compare", proposal.proposal_id] = (comparisons or {}).get(proposal.proposal_id, ComparisonResult())
    return WriteApplication(store=store, semantic=RecordedResponseAdapter(responses)).remember(source, on_stage=on_stage)


def test_one_source_confirms_three_preferences_once_despite_redundant_summary(tmp_path):
    path = tmp_path / "preferences.db"
    store = SQLiteStore(path)
    languages = ("Python", "Go", "Rust")
    first = write(store, fixed_message("first", "我喜欢 Python、Go 和 Rust。", languages))
    rust = first.commits[2].memory_ids[0]
    confirmation = fixed_message("again", "我依然喜欢 Python，之前说喜欢 Go 和 Rust 也没有改变。",
                                 (*languages, "对 Go 和 Rust 的喜欢"))
    comparison = ComparisonResult(relation="equivalent", target_memory_id=rust, same_identity=True)
    events = []

    def capture(stage, status, ids, **context):
        events.append((stage, status, context["proposal_id"], ids))

    result = write(store, confirmation, comparisons={"again:p3": comparison}, on_stage=capture)
    assert result.status == "completed" and not result.pending_proposal_ids
    assert len(result.proposals) == len(result.comparisons) == 4
    assert result.comparisons[-1] == comparison
    assert [change.kind for change in result.changes] == ["merge"] * 3
    assert len(result.commits) == 3
    versions = SQLiteStore(path).versions(rust)
    assert [version.kind for version in versions] == ["add", "merge"]
    assert versions[-1].source_ids == ("first", "again")
    assert result.warnings == (f"source_already_supports_version:again:p3:{versions[-1].version_id}",)
    assert ("commit", "skipped", "again:p3", (versions[-1].version_id,)) in events

    # An identical sentence received as a separate message is another observation.
    third = write(store, fixed_message("third", confirmation[0].text, languages))
    assert [change.kind for change in third.changes] == ["merge"] * 3
    assert store.versions(rust)[-1].source_ids == ("first", "again", "third")


def test_replayed_exact_source_is_completed_without_a_new_commit(tmp_path):
    store = SQLiteStore(tmp_path / "replay.db")
    message = fixed_message("one", "我喜欢 Rust。", ("Rust",))
    first = write(store, message)
    repeated = write(store, message)
    assert repeated.status == "completed" and repeated.pending_proposal_ids == ()
    assert repeated.changes == repeated.commits == ()
    assert len(store.versions(first.commits[0].memory_ids[0])) == 1


def test_one_message_preserves_two_observation_days_across_restatement_and_replay(tmp_path):
    path = tmp_path / "observations.db"
    first_day, next_day = date(2026, 1, 1), date(2026, 1, 8)
    statements = ("1月1日我住在杭州。", "1月8日我也住在杭州。", "再确认一下，1月1日住在杭州。")
    source, _ = fixed_message("residence", "".join(statements), ())
    proposals = []
    for index, (statement, day) in enumerate(zip(statements, (first_day, next_day, first_day))):
        start = source.text.index(statement)
        proposals.append(MemoryProposal(
            proposal_id=f"observation-{index}", source_id=source.source_id, session_id=source.session_id,
            raw_text=source.text, evidence=SourceQuote(source_id=source.source_id, start=start,
                                                       end=start + len(statement), text=statement),
            content=MemoryContent(subject="我", relation="居住在", object="杭州", time=TimeAnnotation(observed_on=day)),
        ))

    message = (source, tuple(proposals))
    result = write(SQLiteStore(path), message)
    assert result.status == "completed"
    assert [change.kind for change in result.changes] == ["add", "merge"]
    memory_id, = result.commits[0].memory_ids
    assert result.commits[1].memory_ids == (memory_id,)

    reopened = SQLiteStore(path)
    repeat = write(reopened, message)
    assert repeat.status == "completed" and repeat.commits == ()
    versions = reopened.versions(memory_id)
    assert [v.source_observation for v in versions] == [first_day, next_day]
    assert [v.source_quote.text for v in versions] == list(statements[:2])
    for version in versions:
        assert version.source_ids == (source.source_id,)
        assert version.content.time.valid_from is None and version.content.time.valid_to is None


@pytest.mark.parametrize("fault", ["span", "source", "session"])
def test_noop_validates_the_reference_to_the_saved_message(tmp_path, fault):
    store = SQLiteStore(tmp_path / "reference.db")
    source, proposals = fixed_message("one", "我喜欢 Rust。", ("Rust",))
    first = write(store, (source, proposals))
    other, _ = fixed_message("two", source.text, ("Rust",))
    if fault == "span":
        quote = proposals[0].evidence.model_copy(update={"text": "我喜欢 Perl。"})
        proposals = (proposals[0].model_copy(update={"evidence": quote}),)
    elif fault == "source":
        source = other
    else:
        proposals = (proposals[0].model_copy(update={"session_id": "another-session"}),)
    with pytest.raises(StageFailure):
        write(store, (source, proposals))
    assert len(store.versions(first.commits[0].memory_ids[0])) == 1
