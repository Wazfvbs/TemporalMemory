"""Historical corrections through S, public A use cases and a reopened store."""

from datetime import date, datetime, timezone
import json

import pytest

from temporal_memory_next.adapters.sqlite import SQLiteStore
from temporal_memory_next.application.browse import BrowseApplication
from temporal_memory_next.application.contracts import QueryRequest
from temporal_memory_next.application.query import QueryApplication
from temporal_memory_next.application.write import WriteApplication
from temporal_memory_next.memory.models import ComparisonResult, SourceMessage
from temporal_memory_next.memory.service import MemoryService
from temporal_memory_next.retrieval.contracts import QueryBinding, QueryNeed
from temporal_memory_next.semantic.mock import MockSemanticAdapter
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter
from temporal_memory_next.temporal.models import QueryTimeScope


def clock(day):
    return datetime(2026, 5, day, 12, tzinfo=timezone.utc)


def claim(role, day):
    return {"role": role, "value": day, "basis": day, "precision": "day"}


class Replies:
    """Supply the extract/compare DTOs and retain actual comparison inputs."""

    def __init__(self, assertion, comparison):
        self.assertion, self.comparison = assertion, comparison
        self.comparisons = []

    def complete(self, *, task, payload):
        if task == "extract":
            return {"assertions": [self.assertion]}
        assert task == "compare"
        inputs = json.loads(payload["messages"][1]["content"])
        self.comparisons.append(inputs)
        return self.comparison


def write(store, sid, day, location, *, months=("2026-01-01", "2026-02-28"), intent=None,
          target=None, comparison=None, session="homes"):
    prefix = {"correct": "更正旧居住记录，", "change": "我已搬家，"}.get(intent, "")
    text = f"{prefix}从{months[0]}至{months[1]}，我住在{location}。"
    assertion = {
        "explicit_intent": intent, "quote": text,
        "content": {"subject": "我", "relation": "居住", "object": location,
                    "time": [claim("valid_from", months[0]), claim("valid_to", months[1])]},
    }
    if target:
        assertion["target_version_id"] = target
    transport = Replies(assertion, comparison or {"relation": "new"})
    source = SourceMessage(source_id=sid, session_id=session, text=text, known_at=clock(day), message_at=clock(day))
    result = WriteApplication(store=store, semantic=RemoteSemanticAdapter(transport)).remember(source)
    return result, transport


def two_segments(store):
    first, _ = write(store, "first", 1, "甲")
    memory, = first.commits[0].memory_ids
    moved, _ = write(store, "move", 2, "乙", months=("2026-03-01", "2026-04-30"), intent="change",
                     comparison={"relation": "contradictory", "target_memory_id": memory})
    assert moved.changes[0].kind == "state_change"
    return memory, first.commits[0].version_ids[0], moved.commits[0].version_ids[0]


class ResidenceQuery(MockSemanticAdapter):
    def __init__(self, historical):
        self.need = (QueryNeed(relation="居住", mode="strict_history", valid_on=date(2026, 2, 15))
                     if historical else QueryNeed(relation="居住"))

    def interpret(self, question, *, reference_at):
        return self.need

    def bind(self, question, need, candidates):
        return QueryBinding(direct_version_ids=tuple(row.current_version_id for row in candidates))


def test_implicit_residence_change_keeps_old_observation_and_knowledge_prefix(tmp_path):
    store = SQLiteStore(tmp_path / "homes.db")
    memory_id = None
    known_times = [datetime(2026, 7, day, tzinfo=timezone.utc) for day in (1, 2, 3)]
    for sid, city, observed_day, known_at in zip(
        ("winter", "summer", "undated"), ("杭州", "上海", "苏州"), ("2026-01-01", "2026-06-01", None), known_times
    ):
        text = f"{observed_day or ''}我住在{city}。"
        assertion = {"quote": text, "content": {"subject": "我", "relation": "居住", "object": city,
                     "time": [claim("observed", observed_day)] if observed_day else None}}
        transport = Replies(assertion, {"relation": "contradictory", "target_memory_id": memory_id,
                                        "same_identity": True})
        source = SourceMessage(source_id=sid, session_id="homes", text=text, known_at=known_at, message_at=known_at)
        result = WriteApplication(store=store, semantic=RemoteSemanticAdapter(transport)).remember(source)
        if memory_id is None:
            memory_id, = result.commits[0].memory_ids
        elif observed_day:
            change, = result.changes
            assert (change.kind, change.reason, change.target_memory_id) == (
                "state_change", "implicit_temporal_state_change", memory_id)
        else:
            assert not result.commits and result.deferred[0].reason == "conflict_without_explicit_revision"

    reopened = SQLiteStore(store.path)
    old, current = BrowseApplication(store=reopened).versions("homes", memory_id)
    assert [(v.content.object, v.content.time.observed_on, v.content.time.valid_to) for v in (old, current)] == [
        ("杭州", date(2026, 1, 1), None), ("上海", date(2026, 6, 1), None),
    ]
    assert current.target_version_id == old.version_id
    assert reopened.snapshot("homes")[0].current_version_id == current.version_id
    for cutoff, expected, source_id in zip(known_times[:2], (old, current), ("winter", "summer")):
        answer = QueryApplication(store=reopened, semantic=ResidenceQuery(historical=False)).ask(
            QueryRequest(session_id="homes", question="我住在哪儿？", reference_at=known_times[-1], known_as_of=cutoff))
        assert answer.status == "supported"
        assert answer.version_citations == (expected.version_id,) and answer.source_citations == (source_id,)


@pytest.mark.parametrize("select_at", ["extract", "compare"])
def test_revision_of_old_segment_preserves_current_and_bitemporal_answers(tmp_path, select_at):
    store = SQLiteStore(tmp_path / "history.db")
    mid, old, current = two_segments(store)
    verdict = {"relation": "contradictory", "target_memory_id": mid}
    if select_at == "compare":
        verdict["target_version_id"] = old
    corrected, transport = write(store, "fix", 3, "丙", intent="correct",
                                 target=old if select_at == "extract" else None, comparison=verdict)
    assert corrected.status == "completed"
    assert {(r["version_id"], r["segment_status"]) for r in transport.comparisons[0]["candidates"]} == {
        (old, "superseded"), (current, "active")}
    change, = corrected.changes
    assert (change.target_version_id, change.expected_version_id) == (old, current)
    reopened = SQLiteStore(store.path)
    row, = reopened.snapshot("homes")
    assert (row.current_version_id, row.content.object, row.source_ids) == (current, "乙", ("first", "move"))
    versions = BrowseApplication(store=reopened).versions("homes", mid)
    assert [v.content.object for v in versions] == ["甲", "乙", "丙"]
    assert versions[-1].target_version_id == old and versions[-1].previous_version_id == current
    assert versions[-1].source_ids == ("first", "fix")
    for at, historical_value, historical_source, latest_value, latest_source in (
        (1, "甲", "first", "甲", "first"), (2, "甲", "first", "乙", "move"), (3, "丙", "fix", "乙", "move"),
    ):
        for historical, expected, source in ((True, historical_value, historical_source),
                                              (False, latest_value, latest_source)):
            result = QueryApplication(store=reopened, semantic=ResidenceQuery(historical)).ask(
                QueryRequest(session_id="homes", question="我住哪里？", reference_at=clock(4), known_as_of=clock(at)))
            assert result.status == "supported"
            assert [r.content.object for r in result.evidence.records] == [expected]
            assert result.source_citations == (source,)


def test_targets_are_visible_unique_and_current_within_the_selected_segment(tmp_path):
    store = SQLiteStore(tmp_path / "targets.db")
    mid, old, current = two_segments(store)
    verdict = {"relation": "contradictory", "target_memory_id": mid}
    ambiguous, _ = write(store, "amb", 3, "丙", intent="correct", comparison=verdict)
    assert ambiguous.deferred[0].reason == "change_target_ambiguous"
    for sid, day, session, target in (("cross", 3, "other", old), ("future", 1, "homes", current)):
        result, _ = write(store, sid, day, "丙", intent="correct", target=target, session=session, comparison=verdict)
        assert result.deferred[0].reason == "target_version_outside_candidates" and not result.commits
    fix, _ = write(store, "fix", 3, "丙", intent="correct", target=old, comparison=verdict)
    assert fix.changes[0].kind == "correction"
    stale, _ = write(store, "stale", 4, "丁", intent="correct", target=old, comparison=verdict)
    assert stale.deferred[0].reason == "target_segment_version_changed"
    assert len(SQLiteStore(store.path).versions(mid)) == 3


def test_global_compare_and_swap_and_segment_head_are_independent(tmp_path):
    store = SQLiteStore(tmp_path / "race.db")
    mid, old, current = two_segments(store)
    verdict = {"relation": "contradictory", "target_memory_id": mid}
    fix, _ = write(store, "fix", 3, "丙", intent="correct", target=old, comparison=verdict)
    stale = fix.commits[0].change_set
    with pytest.raises(ValueError, match="target_version_changed"):
        store.commit(stale)
    head, = fix.commits[0].version_ids
    new_lock_old_segment = stale.changes[0].model_copy(update={"expected_version_id": head})
    with pytest.raises(ValueError, match="target_segment_version_changed"):
        store.commit(stale.model_copy(update={"changes": (new_lock_old_segment,)}))

    # An existing caller can still explicitly revise the current segment by memory ID.
    source = fix.source.model_copy(update={"source_id": "current-fix", "known_at": clock(4)})
    store.save_source(source)
    proposal = fix.proposals[0].model_copy(update={"source_id": source.source_id, "target_memory_id": mid,
        "target_version_id": None, "evidence": fix.proposals[0].evidence.model_copy(update={"source_id": source.source_id})})
    snap = store.read_snapshot("homes")
    memory = MemoryService()
    views = memory.select_write_view(snap, proposal, QueryTimeScope(reference_at=clock(4)))
    decision = memory.propose_change(proposal, views, ComparisonResult(**verdict), recorded_at=clock(4), snapshot=snap)
    change, = decision.change_set.changes
    assert (change.target_version_id, change.expected_version_id) == (current, head)
    memory.apply_change(decision.change_set, store)
    assert store.snapshot("homes")[0].current_version_id == store.versions(mid)[-1].version_id
