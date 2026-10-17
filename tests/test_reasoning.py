from datetime import date

import pytest

pytest.importorskip("networkx")

from temporal_memory.contracts.graph import GraphFilter, PathQuery
from temporal_memory.graph import GraphProjector
from temporal_memory.memory import SemanticAnalysis
from temporal_memory.reasoning import EvidenceReasoner, selected_edges, validate_path


def connected(manager, request_factory, **changes):
    first = request_factory(predicate="primary_research_direction", object="世界模型",
                            valid_to=date(2026, 10, 31))
    manager.ingest(first)
    second = request_factory("paper", offset=1, subject="论文甲", predicate="topic", object="世界模型",
                             valid_from=date(2026, 10, 1), valid_to=date(2026, 10, 31), modality="fact", **changes)
    manager.ingest(second)
    return GraphProjector(manager.store).refresh("u1")


def test_two_hops_preserve_original_direction_and_provenance(manager, request_factory):
    snapshot = connected(manager, request_factory)
    query = PathQuery(start="user", target="论文甲", mode="date", day=date(2026, 10, 15))
    answer = EvidenceReasoner(snapshot).query(query)
    assert answer.status == "evidence_found" and len(answer.certain) == 1
    path = answer.certain[0]
    assert [step.reversed for step in path.steps] == [False, True]
    assert [step.edge.revision.fact.predicate for step in path.steps] == ["primary_research_direction", "topic"]
    assert path.common_dates.valid_from == date(2026, 10, 1)
    assert path.common_dates.valid_to == date(2026, 10, 31)
    assert "plan_is_not_completed_action" in path.reasons
    assert validate_path(snapshot, query, path) == path
    assert all(step.edge.sources for step in path.steps)
    assert EvidenceReasoner(snapshot).query(query.model_copy(update={"bidirectional": False})).status == "insufficient_evidence"
    assert EvidenceReasoner(snapshot).query(query.model_copy(update={"max_hops": 1})).status == "insufficient_evidence"


def test_unknown_end_and_condition_produce_uncertain_path(manager, request_factory):
    manager.ingest(request_factory(valid_to=None, condition="周末"))
    snapshot = GraphProjector(manager.store).refresh("u1")
    query = PathQuery(start="user", target="NLP", mode="date", day=date(2026, 10, 15))
    reasoner = EvidenceReasoner(snapshot)
    answer = reasoner.query(query)
    path = answer.uncertain[0]
    assert path.temporal_state == path.condition_state == "uncertain"
    assert reasoner.query(query.model_copy(update={"satisfied_conditions": frozenset({"周末"})})).uncertain[0].condition_state == "certain"
    assert reasoner.query(query.model_copy(update={"include_uncertain": False})).status == "insufficient_evidence"
    assert reasoner.query(query.model_copy(update={"day": date(2026, 8, 31)})).status == "insufficient_evidence"


def test_unmet_condition_stays_uncertain_with_known_dates(manager, request_factory):
    manager.ingest(request_factory(valid_to=date(2026, 10, 31), condition="晴天"))
    snapshot = GraphProjector(manager.store).refresh("u1")
    query = PathQuery(start="user", target="NLP", mode="date", day=date(2026, 10, 15))
    reasoner = EvidenceReasoner(snapshot)
    assert reasoner.query(query).uncertain[0].temporal_state == "certain"
    assert reasoner.query(query.model_copy(update={"satisfied_conditions": frozenset({"晴天"})})).certain


def test_path_needs_shared_date_not_pairwise_overlap(manager, request_factory):
    manager.ingest(request_factory(object="共同主题", valid_from=date(2026, 9, 1), valid_to=date(2026, 9, 30)))
    manager.ingest(request_factory("second", offset=1, subject="论文", predicate="topic", object="共同主题",
                                   valid_from=date(2026, 10, 1), valid_to=None))
    snapshot = GraphProjector(manager.store).refresh("u1")
    query = PathQuery(start="user", target="论文", mode="history")
    assert EvidenceReasoner(snapshot).query(query).status == "insufficient_evidence"
    assert len(selected_edges(snapshot, GraphFilter(mode="history"))) == 2


def test_date_and_latest_views_keep_history_out_of_latest(manager, request_factory):
    first = request_factory()
    manager.ingest(first)
    manager.ingest(request_factory("new", offset=1, object="世界模型", valid_from=date(2026, 10, 15),
                                   source_text="明确改为世界模型", analysis=SemanticAnalysis(
                                       intent="replace", target_fact_id=first.candidate.fact_id, evidence_text="明确改为")))
    snapshot = GraphProjector(manager.store).refresh("u1")
    latest = selected_edges(snapshot, GraphFilter())
    historical = selected_edges(snapshot, GraphFilter(mode="date", day=date(2026, 9, 10)))
    assert [e.revision.fact.object for e in latest] == ["世界模型"]
    assert [e.revision.fact.object for e in historical] == ["NLP"]
    assert historical[0].revision.fact.status == "historical"
    reasoner = EvidenceReasoner(snapshot)
    assert reasoner.query(PathQuery(start="user", target="NLP")).status == "insufficient_evidence"
    assert reasoner.query(PathQuery(start="NLP", target="世界模型", mode="history")).status == "insufficient_evidence"
    before = GraphProjector(manager.store).refresh("u1", known_at=first.processed_at)
    assert EvidenceReasoner(before).query(PathQuery(start="user", target="NLP")).uncertain


def test_cancellation_keeps_historical_plan_and_explicit_cancellation_label(manager, request_factory):
    original = request_factory()
    manager.ingest(original)
    cancel = request_factory("cancel", offset=1, modality="cancelled_plan", valid_from=date(2026, 10, 15),
                             source_text="明确取消NLP计划", analysis=SemanticAnalysis(
                                 intent="cancel", target_fact_id=original.candidate.fact_id, evidence_text="明确取消"))
    manager.ingest(cancel)
    snapshot = GraphProjector(manager.store).refresh("u1")
    latest = selected_edges(snapshot, GraphFilter())
    assert len(latest) == 1 and latest[0].revision.fact.modality == "cancelled_plan"
    old = selected_edges(snapshot, GraphFilter(mode="date", day=date(2026, 10, 14)))
    assert len(old) == 1 and old[0].revision.fact.status == "cancelled"
    assert old[0].revision.fact.modality == "current_plan"
    assert len(snapshot.replacements) == 1


def test_simple_paths_never_reuse_edges_or_close_a_cycle(manager, request_factory):
    manager.ingest(request_factory(subject="A", predicate="p", object="B", modality="fact"))
    manager.ingest(request_factory("back", offset=1, subject="B", predicate="q", object="A", modality="fact"))
    manager.ingest(request_factory("self", offset=2, subject="B", predicate="self", object="B", modality="fact"))
    snapshot = GraphProjector(manager.store).refresh("u1")
    answer = EvidenceReasoner(snapshot).query(PathQuery(start="A", mode="history"))
    assert len(answer.uncertain) == 2
    assert all(len(path.steps) == 1 for path in answer.uncertain)


@pytest.mark.parametrize("kind", ["source", "direction", "certainty", "bounds", "disconnect"])
def test_evidence_path_tampering_is_rejected(manager, request_factory, kind):
    snapshot = connected(manager, request_factory)
    query = PathQuery(start="user", target="论文甲", mode="date", day=date(2026, 10, 15))
    path = EvidenceReasoner(snapshot).query(query).certain[0]
    if kind == "source":
        source = path.steps[0].edge.sources[0].model_copy(update={"source_text": "伪造"})
        edge = path.steps[0].edge.model_copy(update={"sources": (source,)})
        steps = (path.steps[0].model_copy(update={"edge": edge}), path.steps[1])
        path = path.model_copy(update={"steps": steps})
    elif kind == "direction":
        path = path.model_copy(update={"steps": (path.steps[0], path.steps[1].model_copy(update={"reversed": False}))})
    elif kind == "certainty":
        path = path.model_copy(update={"state": "uncertain"})
    elif kind == "bounds":
        path = path.model_copy(update={"common_dates": path.common_dates.model_copy(update={"valid_to": date(2026, 11, 1)})})
    else:
        path = path.model_copy(update={"steps": (path.steps[1], path.steps[0])})
    with pytest.raises(ValueError):
        validate_path(snapshot, query, path)


def test_predicate_filter_missing_nodes_and_budget_are_explicit(manager, request_factory):
    snapshot = connected(manager, request_factory)
    reasoner = EvidenceReasoner(snapshot)
    assert reasoner.query(PathQuery(start="不存在")).status == "insufficient_evidence"
    assert reasoner.query(PathQuery(start="user", target="论文甲", predicates=frozenset({"topic"}))).status == "insufficient_evidence"
    answer = reasoner.query(PathQuery(start="世界模型", max_paths=1))
    assert answer.truncated and len(answer.certain) + len(answer.uncertain) == 1
    limited = reasoner.query(PathQuery(start="user", target="论文甲", max_expansions=1))
    assert limited.truncated and limited.status == "search_incomplete"
    assert reasoner.query(PathQuery(start="user")) == reasoner.query(PathQuery(start="user"))


@pytest.mark.parametrize("settings", [{"max_hops": 3}, {"mode": "date"}, {"day": date(2026, 10, 15)}, {"max_paths": 0}])
def test_invalid_queries_are_rejected(settings):
    with pytest.raises(ValueError):
        PathQuery(start="user", **settings)
