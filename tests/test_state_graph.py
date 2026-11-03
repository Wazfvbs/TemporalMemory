"""State graph consistency, source boundaries and bounded evidence paths."""

from datetime import date, timedelta, timezone
import json

import pytest
from pydantic import ValidationError

from temporal_memory.contracts import Episode, MemoryFact, PolicyConfig
from temporal_memory.contracts.assertions import AssertionRecord
from temporal_memory.contracts.graph import EntityAlias, GraphConfig
from temporal_memory.contracts.inference import ExtractionEvidence
from temporal_memory.contracts.state_graph import StateGraphQuery, StateGraphSnapshot
from temporal_memory.graph.state import StateGraphService, validate_snapshot
from temporal_memory.memory.state import StateMemoryManager
from temporal_memory.reasoning.state_paths import query_paths, validate_answer
from temporal_memory.storage.state import StateStore
from test_temporal_semantics import NOW, add, instant, move, request
from test_state_integration import ingest


POLICY = PolicyConfig(single_valued_predicates=frozenset({"residence"}),
    multi_valued_predicates=frozenset({"participates", "uses", "likes"}))


def query(mode="latest_known", **fields):
    return StateGraphQuery.model_validate(dict(user_id="u", start="user", mode=mode,
        known_as_of=instant(8), evaluated_at=NOW, interpretation="reanalysis",
        reference_at=instant(8) if mode == "latest_known" else None,
        valid_on=date(2026, 3, 1) if mode == "strict_history" else None) | fields)


def edge_source(store, name, subject, predicate, value, text, *, received=None,
                condition=None, scope=None, modality="current_fact", polarity="affirmed",
                uncertainty=(), user="u"):
    moment = received or instant(6)
    source = Episode(episode_id=name, user_id=user, source_type="test", source_text=text,
                     recorded_at=moment, created_at=moment)
    fact = MemoryFact(fact_id="f_" + name, subject=subject, predicate=predicate, object=value,
        modality=modality, condition=condition, recorded_at=moment, status="current", source_episode_id=name)
    record = AssertionRecord(assertion_id="a_" + name, user_id=user, episode_id=name, known_at=moment,
        memory=fact, evidence=ExtractionEvidence(evidence_text=text, start_expression=None,
            end_expression=None, earliest_start=None, latest_start=None, earliest_end=None, latest_end=None),
        content_status="explicit", polarity=polarity, condition_scope=scope or ("conditional" if condition else "unconditional"),
        uncertainty_dimensions=uncertainty)
    with store.transaction():
        store.add_episode(source)
        store.add_assertion(record)
    return record


def span(store, name, subject, predicate, value, *, start="2026-02-01", end="2026-04-01", **extra):
    return edge_source(store, name, subject, predicate, value,
                       f"从{start}到{end}，{subject}关联{value}。", **extra)


def service(store):
    return StateGraphService(store, POLICY)


def test_confirm_storage_can_have_new_graph_state_without_a_fake_revision():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        manager = StateMemoryManager(store, POLICY)
        ingest(manager, "old")
        old = store.history("f_old")
        add(store, "new", "我现在住上海。", "上海", received=instant(6))
        outcome = ingest(manager, "new", intent="replace", target_fact_id="f_old", evidence_text="我现在住上海。")
        assert outcome.event.action == "CONFIRM"
        snapshot, answer = service(store).query(query())
        assert [e.object for e in snapshot.edges] == ["上海"]
        assert snapshot.edges[0].resolution == manager.preview_state(request())
        assert snapshot.edges[0].state_status == "supported"
        assert answer.status == "uncertain_evidence"  # knowledge is not physical continuity
        assert any(e.assertion_id == "a_old" for e in snapshot.exclusions)
        assert store.history("f_old") == old and store.list_latest("u")[0].valid_to is None
        assert len(store.list_latest("u")) == 1


@pytest.mark.parametrize("day,status,value", [(date(2026, 3, 1), "supported", "北京"),
    (date(2026, 4, 12), "unknown", None), (date(2026, 6, 1), "supported", "上海")])
def test_strict_history_matches_main_state_without_filling_gaps(day, status, value):
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        add(store, "new", "我现在住上海。", "上海", received=instant(6))
        snapshot, answer = service(store).query(query("strict_history", valid_on=day))
        state = StateMemoryManager(store, POLICY).preview_state(request("strict_history", day=day))
        assert snapshot.resolutions == (state,)
        assert (state.status, state.value) == (status, value)
        if value:
            assert [e.object for e in snapshot.edges] == [value]
            assert answer.status == "evidence_found"
        else:
            assert all(p.status == "uncertain" for p in answer.paths)
            assert not service(store).query(query("strict_history", valid_on=day, include_uncertain=False))[1].paths


def test_coverage_end_is_not_real_termination():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "span", "从2026-01-01到2026-03-01，我住北京。", observation=False,
            start=date(2026, 1, 1), end=date(2026, 3, 1))
        snapshot, result = service(store).query(query("strict_history", valid_on=date(2026, 3, 2)))
        assert snapshot.resolutions[0].status == "unknown"
        assert result.paths and result.paths[0].status == "uncertain"


def test_late_evidence_and_frozen_graph_replay():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "从2026年2月起到今天，我一直住北京。")
        add(store, "current", "我现在住上海。", "上海", received=instant(6))
        q = query("strict_history", valid_on=date(2026, 5, 22), known_as_of=instant(6))
        before, answer = service(store).query(q)
        constraint = "从2026年2月到现在这段时间里只搬过这一次"
        text = "我在2026-05-13从北京搬到上海，" + constraint + "。"
        add(store, "late", text, "上海", received=instant(7), observation=False, modality="historical_fact",
            transition=move(text, constraint=constraint, begin="2026年2月", through="现在"))
        assert service(store).query(q) == (before, answer)
        after, result = service(store).query(q.model_copy(update={"known_as_of": instant(8)}))
        assert after.resolutions[0].value == "上海" and result.status == "evidence_found"
        assert after.edges[0].kind == "derived"
        assert "a_late" in result.paths[0].assertion_ids
        assert validate_answer(before, answer) == answer
        assert "a_late" not in {i.record.assertion_id for i in before.inputs}


def test_new_backdated_source_does_not_change_frozen_snapshot():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        snapshot, answer = service(store).query(query())
        add(store, "late_import", "我现在住上海。", "上海", received=instant(6))
        assert service(store).project(query()).edges[0].object == "上海"
        assert query_paths(snapshot) == answer


def test_same_day_conflicts_are_not_certain_paths():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "a", "我现在住北京。")
        add(store, "b", "我现在住上海。", "上海")
        snapshot, answer = service(store).query(query("strict_history"))
        assert len(snapshot.edges) == 2
        assert snapshot.resolutions[0].status == "conflicting"
        assert all(p.temporal_status == "conflicting" and p.budget.assertion_count == 2 for p in answer.paths)


def test_negation_does_not_resurrect_an_older_alternative():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        add(store, "new", "我现在住上海。", "上海", received=instant(6))
        add(store, "negative", "我现在不住上海。", "上海", received=instant(7), polarity="negated")
        snapshot, answer = service(store).query(query())
        assert snapshot.resolutions[0].status == "unknown"
        assert snapshot.edges == () and answer.paths == ()


@pytest.mark.parametrize("modality,polarity,scope,uncertainty", [
    ("plan", "affirmed", "unconditional", ()), ("hypothesis", "affirmed", "unconditional", ()),
    ("current_fact", "negated", "unconditional", ()),
    ("current_fact", "affirmed", "unknown", ()),
    ("current_fact", "affirmed", "unconditional", ("content",)),
])
def test_ineligible_claims_remain_auditable_without_fact_edges(modality, polarity, scope, uncertainty):
    with StateStore(clock=lambda: NOW) as store:
        edge_source(store, "claim", "user", "likes", "Python", "我可能喜欢Python。",
                    modality=modality, polarity=polarity, scope=scope, uncertainty=uncertainty)
        snapshot, answer = service(store).query(query())
        assert len(snapshot.inputs) == 1 and len(snapshot.exclusions) == 1
        assert not snapshot.edges and not answer.paths


def test_multivalue_coexistence_and_bounded_historical_support():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "python", "user", "likes", "Python")
        span(store, "java", "user", "likes", "Java")
        snapshot, answer = service(store).query(query("strict_history"))
        assert {e.object for e in snapshot.edges} == {"Python", "Java"}
        assert len(answer.paths) == 2 and answer.status == "evidence_found"
        assert answer.budget.fact_count == answer.budget.assertion_count == 2
        assert all(e.state_status == "not_applicable" for e in snapshot.edges)


def test_unverified_condition_stays_uncertain_and_unknown_is_not_unconditional():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "conditional", "user", "likes", "Python", condition="工作时")
        uncertain = service(store).query(query("strict_history"))[1]
        assert uncertain.paths[0].condition_status == "unknown"
        supported = service(store).query(query("strict_history", satisfied_conditions=frozenset({"工作时"})))[1]
        assert supported.status == "evidence_found"


def test_single_condition_resolution_matches_main_query():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "conditional", "我现在住北京。", condition="工作时", scope="conditional")
        snapshot = service(store).project(query("strict_history", satisfied_conditions=frozenset({"工作时"})))
        expected = StateMemoryManager(store, POLICY).preview_state(request("strict_history", day=date(2026, 3, 1),
                         condition="工作时", satisfied_conditions=frozenset({"工作时"})))
        assert snapshot.resolutions == (expected,)
        assert expected.value == "北京"


def test_two_hop_common_date_is_required_not_each_edges_own_date():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "one", "user", "participates", "Project", start="2026-02-01", end="2026-03-01")
        span(store, "two", "Project", "uses", "Python", start="2026-04-01", end="2026-05-01")
        q = query("strict_history", target="Python")
        snapshot, answer = service(store).query(q)
        assert len(answer.paths) == 1 and len(answer.paths[0].steps) == 2
        assert answer.paths[0].status == "uncertain"
        assert service(store).query(q.model_copy(update={"include_uncertain": False}))[1].paths == ()
        latest = service(store).query(query(target="Python"))[1]
        assert latest.paths[0].temporal_status == "unknown"


def test_two_hop_supported_path_charges_intermediate_and_all_sources():
    with StateStore(clock=lambda: NOW) as store:
        a = span(store, "one", "user", "participates", "Project")
        b = span(store, "two", "Project", "uses", "Python")
        snapshot, answer = service(store).query(query("strict_history", target="Python"))
        path = answer.paths[0]
        assert path.status == "supported" and len(path.steps) == 2
        assert path.budget.fact_count == path.budget.assertion_count == 2
        assert path.budget.source_chars == len(a.evidence.evidence_text) + len(b.evidence.evidence_text)
        assert validate_answer(snapshot, answer) == answer


@pytest.mark.parametrize("limit", [{"fact_budget": 1}, {"assertion_budget": 1}, {"context_char_budget": 1}])
def test_budget_never_returns_partial_proof(limit):
    with StateStore(clock=lambda: NOW) as store:
        span(store, "one", "user", "participates", "Project")
        span(store, "two", "Project", "uses", "Python")
        _, answer = service(store).query(query("strict_history", target="Python", **limit))
        assert answer.status == "search_incomplete" and answer.paths == ()
        assert answer.rejected_paths == 1 and answer.budget.fact_count == 0


def test_budget_is_union_of_all_returned_paths():
    with StateStore(clock=lambda: NOW) as store:
        for i in range(4):
            span(store, str(i), "user", "likes", "Language" + str(i))
        _, answer = service(store).query(query("strict_history"))
        assert len(answer.paths) == 3 and answer.budget.assertion_count == 3
        assert answer.incomplete and answer.rejected_paths == 1


def test_duplicate_source_text_is_charged_once_but_assertions_are_separate():
    with StateStore(clock=lambda: NOW) as store:
        first = span(store, "one", "user", "likes", "Python")
        second = first.model_copy(update={"assertion_id": "a_second", "memory": first.memory.model_copy(update={"fact_id": "f_second"})})
        with store.transaction():
            store.add_assertion(second)
        _, answer = service(store).query(query("strict_history"))
        assert answer.budget.assertion_count == 2 and answer.budget.fact_count == 1
        assert answer.budget.source_chars == len(first.evidence.evidence_text)


def test_reverse_traversal_preserves_original_direction_and_exact_aliases():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "one", "user", "participates", "Project")
        span(store, "two", "Project", "uses", "Python")
        config = GraphConfig(aliases=(EntityAlias(alias="Py", canonical="Python"),))
        graph = StateGraphService(store, POLICY, config)
        snapshot, answer = graph.query(query("strict_history", start="Py", target="user"))
        assert len(answer.paths[0].steps) == 2 and all(s.reversed for s in answer.paths[0].steps)
        assert {e.subject for e in snapshot.edges} == {"user", "Project"}
        assert not graph.query(query("strict_history", start="Py", target="user", bidirectional=False))[1].paths


def test_limits_and_predicate_filters_are_explicit():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "one", "user", "participates", "Project")
        span(store, "two", "Project", "uses", "Python")
        assert not service(store).query(query("strict_history", target="Python", max_hops=1))[1].paths
        assert service(store).query(query("strict_history", max_expansions=1))[1].incomplete
        snapshot = service(store).project(query("strict_history", predicates=frozenset({"uses"})))
        assert all(e.predicate == "uses" for e in snapshot.edges)
        assert all(i.record.memory.predicate == "uses" for i in snapshot.inputs)


def test_forged_edges_paths_budgets_and_source_text_are_rejected():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "one", "我现在住北京。")
        snapshot, answer = service(store).query(query())
        forged = snapshot.model_copy(update={"edges": (snapshot.edges[0].model_copy(update={"temporal_status": "supported"}),)})
        with pytest.raises(ValueError, match="altered"):
            query_paths(forged)
        with pytest.raises(ValueError, match="altered"):
            validate_answer(snapshot, answer.model_copy(update={"expansions": answer.expansions + 1}))
        raw = json.loads(snapshot.model_dump_json())
        raw["inputs"][0]["source"]["source_text"] = "我现在住上海。"
        with pytest.raises(ValidationError):
            StateGraphSnapshot.model_validate_json(json.dumps(raw, ensure_ascii=False))
        with pytest.raises(ValueError, match="fingerprint"):
            validate_snapshot(snapshot.model_copy(update={"engine_sha256": "0" * 64}))


def test_knowledge_and_annotation_availability_are_distinct():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "one", "我现在住北京。")
        add(store, "future", "我现在住上海。", "上海", received=instant(9))
        before = service(store).project(query())
        assert {i.record.assertion_id for i in before.inputs} == {"a_one"}
        recorded = service(store).project(query(interpretation="recorded"))
        assert not recorded.edges and recorded.inputs[0].annotation is None
        assert recorded.exclusions[0].reason == "annotation_unavailable"


def test_utc_reference_and_late_old_observation_match_main_state():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "one", "我现在住上海。", "上海", received=instant(6, hour=0))
        add(store, "late", "我现在住北京。", recorded=instant(3), received=instant(7))
        moment = instant(6, hour=0) + timedelta(minutes=30)
        snapshot = service(store).project(query(known_as_of=moment, reference_at=moment.astimezone(timezone.utc)))
        assert snapshot.edges[0].object == "上海"
        assert service(store).project(query()).edges[0].object == "上海"


def test_foreign_sources_are_never_projected():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "other", "user", "likes", "Python", user="another")
        assert service(store).project(query()).inputs == ()


def test_read_only_projection_and_replay_leave_database_bytes_unchanged(tmp_path):
    path = tmp_path / "state.sqlite3"
    with StateStore(path, clock=lambda: NOW) as store:
        add(store, "one", "我现在住北京。")
    original = path.read_bytes()
    with StateStore(path, read_only=True, clock=lambda: NOW) as store:
        snapshot, answer = service(store).query(query())
        assert validate_answer(snapshot, answer) == answer
        assert store.decisions("u") == ()
    assert path.read_bytes() == original


def test_invalid_hops_and_naive_time_cannot_enter_graph():
    with pytest.raises(ValidationError):
        query(max_hops=3)
    with pytest.raises(ValidationError):
        query(known_as_of=instant(8).replace(tzinfo=None))


def test_derived_predecessor_keeps_all_assertions_and_separate_transition_audit():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "从2026年2月起到今天，我一直住北京。")
        add(store, "current", "我现在住上海。", "上海", received=instant(6))
        constraint = "从2026年2月到现在这段时间里只搬过这一次"
        text = "我在2026-05-13从北京搬到上海，" + constraint + "。"
        add(store, "late", text, "上海", received=instant(7), observation=False, modality="historical_fact",
            transition=move(text, constraint=constraint, begin="2026年2月", through="现在"))
        snapshot, answer = service(store).query(query("strict_history", valid_on=date(2026, 4, 10)))
        assert snapshot.edges[0].object == "北京" and snapshot.edges[0].kind == "derived"
        assert answer.paths[0].budget.assertion_count >= 2
        assert "a_late" in answer.paths[0].assertion_ids
        assert len(snapshot.transitions) == 1 and snapshot.transitions[0].kind == "asserted_transition"
        assert snapshot.transitions[0].previous_object == "北京"
        assert all(e.predicate == "residence" for e in snapshot.edges)
        limited, result = service(store).query(query("strict_history", valid_on=date(2026, 4, 10), assertion_budget=1))
        assert limited.resolutions[0].gaps == ("evidence_budget_exceeded",)
        assert not result.paths and result.incomplete


def test_negative_multivalue_evidence_cannot_be_hidden():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "yes", "user", "likes", "Python")
        span(store, "no", "user", "likes", "Python", polarity="negated")
        snapshot, answer = service(store).query(query("strict_history"))
        assert snapshot.edges[0].temporal_status == "conflicting"
        assert answer.paths[0].status == "uncertain" and answer.budget.assertion_count == 2


def test_later_dated_negative_does_not_rewrite_earlier_multivalue_support():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "yes", "user", "likes", "Python", start="2026-02-01", end="2026-03-01")
        span(store, "no", "user", "likes", "Python", start="2026-04-01", end="2026-05-01", polarity="negated")
        _, answer = service(store).query(query("strict_history"))
        assert answer.status == "evidence_found" and answer.paths[0].assertion_ids == ("a_yes",)


def test_future_asserted_dates_are_not_latest_membership():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "future", "user", "likes", "Python", start="2026-09-01", end="2026-10-01")
        assert not service(store).project(query()).edges


def test_single_future_asserted_date_is_not_latest_state():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "future", "从2026-09-01开始，我住北京。", observation=False, received=instant(6))
        snapshot, answer = service(store).query(query())
        assert snapshot.resolutions[0].status == "unknown" and not answer.paths


def test_mixed_source_offsets_match_main_state_queries():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "one", "我现在住北京。")
        add(store, "two", "我现在住上海。", "上海", received=instant(6).astimezone(timezone.utc))
        snapshot = service(store).project(query())
        assert snapshot.resolutions[0].value == "上海"
        assert {e.object for e in snapshot.edges} == {"上海"}
        ambiguous = service(store).project(query(reference_at=instant(8, hour=0)))
        assert ambiguous.resolutions[0].status == "unknown"
        assert "reference_calendar_day_ambiguous" in ambiguous.resolutions[0].gaps


def test_multivalue_graph_accepts_mixed_offsets_without_losing_cutoff():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "early", "user", "participates", "ProjectA", received=instant(3))
        span(store, "late", "user", "participates", "ProjectB", received=instant(6).astimezone(timezone.utc))
        latest = service(store).project(query())
        assert {e.object for e in latest.edges} == {"ProjectA", "ProjectB"}
        historical = service(store).project(query("strict_history"))
        assert all(e.temporal_status == "supported" for e in historical.edges)
        before = service(store).project(query(known_as_of=instant(5)))
        assert {e.object for e in before.edges} == {"ProjectA"}


def test_source_cycles_do_not_create_circular_paths():
    with StateStore(clock=lambda: NOW) as store:
        span(store, "one", "user", "participates", "Project")
        span(store, "two", "Project", "uses", "user")
        _, answer = service(store).query(query("strict_history"))
        assert all(len(p.steps) == 1 for p in answer.paths)
        assert not service(store).query(query("strict_history", target="user"))[1].paths


def test_new_graph_cli_reads_and_replays_without_writing_database(tmp_path):
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("graph_cli_test", root / "scripts/query_state_graph.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    db, req, saved = tmp_path / "state.sqlite3", tmp_path / "query.json", tmp_path / "saved.json"
    with StateStore(db, clock=lambda: NOW) as store:
        add(store, "one", "我现在住北京。")
    original = db.read_bytes()
    req.write_text(query().model_dump_json(), encoding="utf-8")
    # Use actual configured predicate names only for this transport test.
    cfg = tmp_path / "runtime.json"
    raw = json.loads((root / "configs/assertion.runtime.v3.json").read_text(encoding="utf-8"))
    raw["policy"]["single_valued_predicates"].append("residence")
    raw["predicates"]["residence"] = "test residence"
    cfg.write_text(json.dumps(raw), encoding="utf-8")
    result = module.run(db=db, request=req, config=cfg)
    saved.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    assert module.run(saved=saved) == result
    assert db.read_bytes() == original
    # Sets in policy/query config must hash identically in a fresh interpreter.
    import os
    import subprocess
    import sys
    for seed in ("13", "177"):
        completed = subprocess.run([sys.executable, "-X", "utf8", str(root / "scripts/query_state_graph.py"),
            "--saved", str(saved)], capture_output=True, text=True, encoding="utf-8", check=True,
            env=dict(os.environ, PYTHONHASHSEED=seed))
        assert json.loads(completed.stdout) == result


def test_saved_real_assertions_graph_replay(tmp_path):
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("graph_replay_test", root / "scripts/verify_state_graph.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.run(root, tmp_path / "graph-run")
    assert len(report["queries"]) == 9 and len(report["per_event_probes"]) == 7
    assert all(r["state_resolution_equal"] and r["frozen_replay_verified"]
               and r["future_references"] == 0 for r in report["queries"] + report["per_event_probes"])
    assert report["new_model_calls"] == 0 and not report["formal_experiment"]


def test_v3_mock_export_preserves_original_model_json_order_across_processes(tmp_path):
    import importlib.util
    import os
    from pathlib import Path
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("state_demo_for_graph", root / "scripts/run_state_memory.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    from temporal_memory.providers.config import load_settings
    out = tmp_path / "demo"
    demo.run(load_settings(root / "configs/assertion.runtime.v3.json"), root / "data/samples/state_v1.json", out)
    saved = out / "graph.json"
    subprocess.run([sys.executable, "-X", "utf8", str(root / "scripts/query_state_graph.py"),
        "--db", str(out / "state.sqlite3"), "--request", str(root / "data/samples/state_graph_v1.json"),
        "--config", str(root / "configs/assertion.runtime.v3.json"), "--output", str(saved)],
        capture_output=True, check=True, env=dict(os.environ, PYTHONHASHSEED="13"))
    original = json.loads(saved.read_text(encoding="utf-8"))
    completed = subprocess.run([sys.executable, "-X", "utf8", str(root / "scripts/query_state_graph.py"),
        "--saved", str(saved)], capture_output=True, check=True, text=True, encoding="utf-8",
        env=dict(os.environ, PYTHONHASHSEED="177"))
    assert json.loads(completed.stdout) == original
    with StateStore(out / "state.sqlite3", read_only=True) as store:
        raw = {r.assertion_id: r.raw_memory for r in store.assertions("demo")}
    for item in original["snapshot"]["inputs"]:
        assert json.dumps(item["record"]["raw_memory"], ensure_ascii=False) == json.dumps(
            raw[item["record"]["assertion_id"]], ensure_ascii=False)
