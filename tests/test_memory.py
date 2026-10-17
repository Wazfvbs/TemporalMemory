from datetime import date

import pytest
from pydantic import ValidationError

from temporal_memory.contracts import UpdateAction
from temporal_memory.memory import IngestRequest, RelationAssessment, SemanticAnalysis
from temporal_memory.memory.manager import revised
from temporal_memory.retrieval import CandidateRetriever, RetrievalResult


def relation(fact_id="fact_r1", value="different"):
    return SemanticAnalysis(relations=(RelationAssessment(fact_id=fact_id, relation=value),))


def replacement(target="fact_r1", intent="replace"):
    return SemanticAnalysis(intent=intent, target_fact_id=target, evidence_text="明确变更")


def test_add_is_idempotent_and_request_id_reuse_is_rejected(manager, request_factory):
    request = request_factory()
    result = manager.ingest(request)
    assert result.event.action is UpdateAction.ADD
    assert manager.ingest(request) == result
    assert len(manager.store.list_outcomes("u1")) == 1
    with pytest.raises(ValueError, match="different content"):
        manager.ingest(request_factory(object="其他内容"))
    assert manager.accepted("u1")[0].object == "NLP"


def test_merge_only_appends_evidence(manager, request_factory):
    original = request_factory()
    manager.ingest(original)
    duplicate = request_factory("repeat", offset=1)
    result = manager.ingest(duplicate)
    assert result.event.action is UpdateAction.MERGE
    assert result.accepted_fact_id == original.candidate.fact_id
    assert manager.accepted("u1") == (original.candidate,)
    assert len(manager.store.history(original.candidate.fact_id)) == 1
    assert len(manager.store.sources(original.candidate.fact_id)) == 2
    assert len(manager.store.sources(original.candidate.fact_id, known_at=original.processed_at)) == 1


def test_supersede_preserves_snapshots_sources_and_bitemporal_queries(manager, request_factory):
    original = request_factory()
    manager.ingest(original)
    new = request_factory(
        "change", offset=1, object="世界模型", valid_from=date(2026, 10, 16),
        analysis=replacement(), source_text="明确变更主要研究方向为世界模型",
    )
    result = manager.ingest(new)
    assert result.event.action is UpdateAction.SUPERSEDE
    history = manager.store.history("fact_r1")
    assert len(history) == 2
    assert history[0].fact == original.candidate
    assert history[1].fact.valid_to == date(2026, 10, 15)
    assert history[1].fact.retired_at == new.processed_at
    assert [f.fact_id for f in manager.accepted("u1")] == ["fact_change"]
    assert manager.accepted("u1", known_at=original.processed_at) == (original.candidate,)
    assert [f.fact_id for f in manager.at("u1", date(2026, 9, 10)).certain] == ["fact_r1"]
    assert [f.fact_id for f in manager.at("u1", date(2026, 10, 16)).uncertain] == ["fact_change"]
    assert [f.fact_id for f in manager.lineage("u1", "fact_change")] == ["fact_change", "fact_r1"]
    assert manager.store.history("fact_change")[0].update_id == new.request_id


def test_multi_valued_attribute_can_coexist(manager, request_factory):
    manager.ingest(request_factory(predicate="interest", object="茶"))
    result = manager.ingest(request_factory(
        "other", offset=1, predicate="interest", object="咖啡", analysis=relation(),
    ))
    assert result.event.action is UpdateAction.COEXIST
    assert len(manager.accepted("u1")) == 2


@pytest.mark.parametrize("changes", [
    {"condition": "周末"}, {"modality": "future_plan"},
    {"valid_from": date(2026, 10, 4), "valid_to": date(2026, 10, 5)},
])
def test_distinct_contexts_or_known_disjoint_dates_coexist(manager, request_factory, changes):
    manager.ingest(request_factory(valid_to=date(2026, 10, 3)))
    result = manager.ingest(request_factory("other", offset=1, object="世界模型", **changes))
    assert result.event.action is UpdateAction.COEXIST


@pytest.mark.parametrize("semantic_relation", ["different", "contradictory", "equivalent", "complementary", "unknown"])
def test_unresolved_single_value_conflict_is_pending(manager, request_factory, semantic_relation):
    original = request_factory()
    manager.ingest(original)
    result = manager.ingest(request_factory(
        "conflict", offset=1, object="世界模型", analysis=relation(value=semantic_relation),
    ))
    assert result.event.action is UpdateAction.CONFIRM
    assert result.event.approved is False
    assert manager.accepted("u1") == (original.candidate,)
    assert len(manager.store.pending("u1")) == 1
    assert not manager.store.fact_exists("fact_conflict")


def test_ignore_has_audit_and_source_but_no_accepted_fact(manager, request_factory):
    result = manager.ingest(request_factory(analysis=SemanticAnalysis(retain=False)))
    assert result.event.action is UpdateAction.IGNORE
    assert manager.accepted("u1") == ()
    assert len(manager.store.list_outcomes("u1")) == 1
    assert len(manager.store.list_episodes("u1")) == 1
    assert manager.store.pending("u1") == ()


@pytest.mark.parametrize("start", [None, date(2026, 9, 1), date(2026, 8, 31)])
def test_replacement_unknown_same_day_or_earlier_date_requires_confirmation(manager, request_factory, start):
    manager.ingest(request_factory())
    result = manager.ingest(request_factory(
        "change", offset=1, object="世界模型", valid_from=start,
        analysis=replacement(), source_text="明确变更",
    ))
    assert result.event.action is UpdateAction.CONFIRM
    assert len(manager.store.history("fact_r1")) == 1


@pytest.mark.parametrize("analysis", [
    SemanticAnalysis(intent="replace", target_fact_id="missing", evidence_text="明确变更"),
    SemanticAnalysis(intent="replace", target_fact_id="fact_r1"),
    SemanticAnalysis(intent="replace", target_fact_id="fact_r1", evidence_text="来源里没有此内容"),
    SemanticAnalysis(intent="correct", target_fact_id="fact_r1", evidence_text="明确变更"),
])
def test_missing_target_evidence_or_correction_is_pending(manager, request_factory, analysis):
    manager.ingest(request_factory())
    result = manager.ingest(request_factory(
        "change", offset=1, object="世界模型", valid_from=date(2026, 10, 16),
        analysis=analysis, source_text="明确变更",
    ))
    assert result.event.action is UpdateAction.CONFIRM


def test_future_plan_cannot_replace_current_fact(manager, request_factory):
    original = request_factory()
    manager.ingest(original)
    result = manager.ingest(request_factory(
        "future", offset=1, modality="future_plan", valid_from=date(2026, 11, 1),
        object="世界模型", analysis=replacement(), source_text="明确变更",
    ))
    assert result.event.action is UpdateAction.CONFIRM
    assert manager.accepted("u1") == (original.candidate,)


def test_explicit_cancellation_closes_only_the_target_plan(manager, request_factory):
    manager.ingest(request_factory())
    result = manager.ingest(request_factory(
        "cancel", offset=1, modality="cancelled_plan", valid_from=date(2026, 10, 16),
        analysis=replacement(intent="cancel"), source_text="明确变更：取消原计划",
    ))
    assert result.event.action is UpdateAction.SUPERSEDE
    latest = manager.store.history("fact_r1")[-1].fact
    assert latest.status == "cancelled"
    assert latest.valid_to == date(2026, 10, 15)
    assert manager.store.history("fact_cancel")[0].fact.supersedes_fact_id == "fact_r1"


def test_cancellation_of_non_plan_requires_confirmation(manager, request_factory):
    manager.ingest(request_factory(modality="current_fact"))
    result = manager.ingest(request_factory(
        "cancel", offset=1, modality="cancelled_plan", valid_from=date(2026, 10, 16),
        analysis=replacement(intent="cancel"), source_text="明确变更",
    ))
    assert result.event.action is UpdateAction.CONFIRM


def test_failed_write_rolls_back_entire_replacement(manager, request_factory, monkeypatch):
    original = request_factory()
    manager.ingest(original)

    def fail(*args):
        raise RuntimeError("simulated storage failure")

    monkeypatch.setattr(manager.store, "add_source", fail)
    with pytest.raises(RuntimeError, match="storage failure"):
        manager.ingest(request_factory(
            "change", offset=1, object="世界模型", valid_from=date(2026, 10, 16),
            analysis=replacement(), source_text="明确变更",
        ))
    assert manager.accepted("u1") == (original.candidate,)
    assert len(manager.store.history("fact_r1")) == 1
    assert len(manager.store.list_outcomes("u1")) == 1
    assert manager.store.get_episode("episode_change") is None


def test_resolution_is_append_only_and_cannot_be_applied_twice(manager, request_factory):
    manager.ingest(request_factory())
    pending = request_factory("conflict", offset=1, object="世界模型", analysis=relation())
    manager.ingest(pending)
    approved = request_factory(
        "review", offset=2, object="世界模型", valid_from=date(2026, 10, 16),
        analysis=replacement(), source_text="明确变更", resolves_request_id="conflict",
    )
    result = manager.ingest(approved)
    assert result.event.action is UpdateAction.SUPERSEDE
    assert manager.store.pending("u1") == ()
    assert manager.store.get_outcome("conflict").event.action is UpdateAction.CONFIRM
    with pytest.raises(ValueError, match="unresolved CONFIRM"):
        manager.ingest(request_factory(
            "again", offset=3, resolves_request_id="conflict", analysis=SemanticAnalysis(retain=False),
        ))


def test_unrelated_fact_cannot_resolve_a_pending_conflict(manager, request_factory):
    manager.ingest(request_factory())
    manager.ingest(request_factory("conflict", offset=1, object="世界模型"))
    with pytest.raises(ValueError, match="same pending claim"):
        manager.ingest(request_factory(
            "unrelated", offset=2, predicate="other", resolves_request_id="conflict",
        ))
    assert len(manager.store.pending("u1")) == 1


def test_user_scope_and_foreign_relation_rejection(manager, request_factory):
    manager.ingest(request_factory())
    second = request_factory("second", offset=1, user_id="u2", object="世界模型")
    assert manager.ingest(second).event.action is UpdateAction.ADD
    assert manager.lineage("u2", "fact_r1") == ()
    with pytest.raises(ValueError, match="missing or foreign"):
        manager.ingest(request_factory("foreign", offset=2, user_id="u2", analysis=relation()))
    assert len(manager.store.list_outcomes("u2")) == 1


def test_clock_cannot_move_backwards(manager, request_factory):
    manager.ingest(request_factory(offset=1))
    with pytest.raises(ValueError, match="time cannot move backwards"):
        manager.ingest(request_factory("earlier", offset=0))


def test_unvalidated_copy_is_rejected_at_write_boundary(manager, request_factory):
    request = request_factory()
    bad_fact = request.candidate.model_copy(update={"valid_to": date(2026, 8, 1)})
    bad_request = request.model_copy(update={"candidate": bad_fact})
    with pytest.raises(ValidationError):
        manager.ingest(bad_request)
    assert manager.store.list_episodes("u1") == ()


def test_model_analysis_cannot_supply_a_write_action():
    with pytest.raises(ValidationError):
        SemanticAnalysis.model_validate_json('{"action":"SUPERSEDE"}')


def test_revision_cannot_change_original_claim(manager, request_factory):
    request = request_factory()
    manager.ingest(request)
    with pytest.raises(ValueError, match="original claim"):
        with manager.store.transaction():
            manager.store.append_revision(revised(request.candidate, object="篡改"), request.request_id)
    assert len(manager.store.history("fact_r1")) == 1


def test_candidate_cannot_supply_its_own_retirement_or_replacement(request_factory):
    request = request_factory()
    with pytest.raises(ValidationError):
        IngestRequest.model_validate(request.model_dump() | {
            "candidate": revised(request.candidate, supersedes_fact_id="some_fact").model_dump()
        })


def test_faulty_retriever_cannot_hide_an_attribute_conflict(manager, request_factory):
    class MissingRetriever(CandidateRetriever):
        def retrieve(self, query, memories):
            return RetrievalResult((), (), ())

    manager.ingest(request_factory())
    manager.retriever = MissingRetriever()
    outcome = manager.ingest(request_factory("conflict", offset=1, object="世界模型"))
    assert outcome.event.action is UpdateAction.CONFIRM


def test_unknown_bounds_stay_uncertain_in_current_queries(manager, request_factory):
    manager.ingest(request_factory(valid_from=None, valid_to=None))
    result = manager.at("u1", date(2026, 10, 15))
    assert result.certain == ()
    assert result.uncertain[0].valid_from is None


def test_unconfigured_cardinality_never_assumes_single_or_multi_value(manager, request_factory):
    manager.ingest(request_factory(predicate="unconfigured"))
    outcome = manager.ingest(request_factory(
        "other", offset=1, predicate="unconfigured", object="世界模型", analysis=relation(),
    ))
    assert outcome.event.action is UpdateAction.CONFIRM


def test_stale_replacement_cannot_retire_an_already_superseded_target(manager, request_factory):
    manager.ingest(request_factory())
    manager.ingest(request_factory(
        "change", offset=1, object="世界模型", valid_from=date(2026, 10, 15),
        analysis=replacement(), source_text="明确变更",
    ))
    outcome = manager.ingest(request_factory(
        "stale", offset=2, object="计算机视觉", valid_from=date(2026, 10, 16),
        analysis=replacement(), source_text="明确变更",
    ))
    assert outcome.event.action is UpdateAction.CONFIRM
    assert [f.fact_id for f in manager.accepted("u1")] == ["fact_change"]
