"""State API, persistence and actual Mock ingestion, without evaluation gold."""

from datetime import date, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest

from temporal_memory.contracts import IngestRequest, PolicyConfig, SemanticAnalysis, UpdateAction
from temporal_memory.contracts.state import StateDecision
from temporal_memory.memory.state import StateMemoryManager
from temporal_memory.memory.retention import RetentionMemoryManager
from temporal_memory.providers.config import load_settings
from temporal_memory.providers.mock import MockChatBackend
from temporal_memory.providers.state import build_state_pipeline
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.storage.sqlite import SQLiteStore
from temporal_memory.storage.state import StateStore
from temporal_memory.temporal.annotations import record_hash
from test_temporal_semantics import NOW, add, instant, move, request
from test_assertion_repairs import memory, extraction, episode, analysis


ROOT = Path(__file__).resolve().parents[1]
POLICY = PolicyConfig(single_valued_predicates=frozenset({"residence"}), multi_valued_predicates=frozenset({"interest"}))


def manager(store, **kwargs):
    return StateMemoryManager(store, POLICY, **kwargs)


def ingest(manager, name, **sem):
    record = next(a for a in manager.store.assertions("u") if a.episode_id == name)
    return manager.ingest(IngestRequest(request_id="write_" + name,
        episode=manager.store.get_episode(name), candidate=record.memory, analysis=SemanticAnalysis(**sem),
        processed_at=record.known_at, extraction_evidence=record.evidence))


def test_main_query_persists_new_state_without_modifying_legacy_boundaries(tmp_path):
    db = tmp_path / "state.sqlite3"
    with StateStore(db, clock=lambda: NOW) as store:
        add(store, "old", "从2026-01-01起直到现在，我住北京。", start=date(2026, 1, 1))
        service = manager(store)
        first = ingest(service, "old")
        assert first.event.action == UpdateAction.ADD
        old_versions = tuple(r.model_dump_json() for r in store.history("f_old"))
        add(store, "new", "我现在住上海。", "上海", received=instant(6))
        outcome = ingest(service, "new", intent="replace", target_fact_id="f_old", evidence_text="我现在住上海。")
        assert outcome.event.action == UpdateAction.CONFIRM
        answer = service.query_state(request(), decision_id="main_query")
        assert answer.resolution.value == "上海"
        assert service.preview_state(request()) == answer.resolution
        assert store.get_decision("main_query") == answer
        assert store.replay_decision(answer) == answer.resolution
        assert tuple(r.model_dump_json() for r in store.history("f_old")) == old_versions
        assert store.list_latest("u")[0].valid_to is None
        assert len(store.decisions("u")) == 3  # two update decisions and a query
    with StateStore(db, read_only=True, clock=lambda: NOW) as store:
        assert manager(store).preview_state(request()).value == "上海"
        assert store.replay_decision(store.get_decision("main_query")).value == "上海"


def test_explicit_transition_does_not_execute_implicit_legacy_cutoff():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "从2026-01-01开始，我现在住北京。", start=date(2026, 1, 1))
        service = manager(store)
        ingest(service, "old")
        text = "我在2026-05-13从北京搬到上海。"
        add(store, "change", text, "上海", received=instant(6), observation=False,
            start=date(2026, 5, 13), transition=move(text))
        result = ingest(service, "change", intent="replace", target_fact_id="f_old", evidence_text=text)
        assert result.event.action == UpdateAction.CONFIRM
        assert "旧 SUPERSEDE" in result.event.reason
        assert store.list_latest("u")[0].valid_to is None and len(store.history("f_old")) == 1
        assert service.query_state(request()).resolution.value == "上海"
        assert service.query_state(request("strict_history", day=date(2026, 4, 10))).resolution.status == "unknown"


def test_late_evidence_changes_reanalysis_without_changing_saved_decisions():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "从2026年2月起到今天，我一直住北京。")
        add(store, "current", "我现在住上海。", "上海", received=instant(6))
        service = manager(store)
        query = request("strict_history", day=date(2026, 5, 22), cutoff=instant(6))
        before = service.query_state(query, decision_id="before")
        assert before.resolution.status == "unknown"
        constraint = "从2026年2月到现在这段时间里只搬过这一次"
        text = "我在2026-05-13从北京搬到上海，" + constraint + "。"
        add(store, "late", text, "上海", received=instant(7), observation=False, modality="historical_fact",
            transition=move(text, constraint=constraint, begin="2026年2月", through="现在"))
        after = service.query_state(request("strict_history", day=date(2026, 5, 22)), decision_id="after")
        assert after.resolution.value == "上海"
        assert service.preview_state(query) == before.resolution
        assert store.replay_decision(before) == before.resolution
        assert "a_late" not in {i.assertion_id for i in before.inputs}
        assert store.get_decision("before") == before


def test_new_backdated_input_cannot_rewrite_an_actual_saved_answer():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        service = manager(store)
        before = service.query_state(request(), decision_id="original")
        add(store, "late_import", "我现在住上海。", "上海", received=instant(7))
        assert service.query_state(request(), decision_id="fresh").resolution.value == "上海"
        assert store.replay_decision(before).value == "北京"
        assert service.query_state(request(), decision_id="original") == before


def test_late_old_message_uses_observation_time_and_receipt_cutoff_independently():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "recent", "我现在住上海。", "上海", received=instant(6))
        add(store, "late_old", "我现在住北京。", recorded=instant(3), received=instant(7))
        service = manager(store)
        assert service.query_state(request()).resolution.value == "上海"
        assert service.query_state(request("strict_history", day=date(2026, 3, 1), cutoff=instant(6))).resolution.status == "unknown"
        assert service.query_state(request("strict_history", day=date(2026, 3, 1))).resolution.value == "北京"


def test_utc_system_reference_uses_source_calendar_at_local_midnight():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "local", "我现在住上海。", "上海", received=instant(6, hour=0))
        now = instant(6, hour=0) + timedelta(minutes=30)
        answer = manager(store).query_state(request(cutoff=now, reference=now.astimezone(timezone.utc)))
        assert answer.resolution.value == "上海"
        assert answer.resolution.request.reference_at.utcoffset() == timedelta(hours=8)
        assert manager(store).query_state(request("strict_history", day=date(2026, 6, 1))).resolution.value == "上海"


def test_mixed_source_offsets_with_same_reference_day_allow_state_queries():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "local", "我现在住北京。")
        add(store, "utc", "我现在住上海。", "上海", received=instant(6).astimezone(timezone.utc))
        assert manager(store).query_state(request()).resolution.value == "上海"
        historical = manager(store).query_state(request("strict_history", day=date(2026, 3, 1)))
        assert historical.resolution.value == "北京"
        before = manager(store).query_state(request(cutoff=instant(5)))
        assert before.resolution.value == "北京"


def test_mixed_reference_days_return_a_local_gap_without_failing_writes():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "local", "我现在住北京。")
        add(store, "utc", "我现在住上海。", "上海", received=instant(6).astimezone(timezone.utc))
        service = manager(store)
        result = ingest(service, "utc")
        assert result.event.action in {UpdateAction.ADD, UpdateAction.COEXIST, UpdateAction.CONFIRM}
        answer = service.query_state(request(reference=instant(8, hour=0))).resolution
        assert answer.status == "unknown"
        assert answer.gaps == ("reference_calendar_day_ambiguous",)
        assert len(store.assertions("u")) == 2


def test_recorded_annotation_mode_and_decision_recording_time_are_not_backdated():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        service = manager(store)
        query = request().model_copy(update={"interpretation": "recorded"})
        decision = service.query_state(query)
        assert decision.resolution.status == "unknown"
        assert decision.recorded_at == NOW
        assert store.decisions("u", recorded_as_of=instant(8)) == ()
        assert len(store.decisions("u", recorded_as_of=NOW)) == 1
        assert store.annotations("u", evaluated_at=instant(8)) == ()


def test_state_schema_migration_preserves_old_rows_and_p4_readers(tmp_path):
    db = tmp_path / "legacy.sqlite3"
    with AssertionStore(db) as store:
        add(store, "old", "我现在住北京。")
        original = store.assertions("u")[0].model_dump_json()
    with StateStore(db, clock=lambda: NOW) as store:
        assert store.assertions("u")[0].model_dump_json() == original
        assert store.annotations("u", evaluated_at=NOW) == ()
        assert manager(store).preview_state(request()).status == "unknown"
        created = store.annotate_existing("u")
        assert created[0].created_at == NOW and created[0].evidence_known_at == instant(3)
        assert manager(store).preview_state(request()).value == "北京"
        assert store._connection.execute("PRAGMA user_version").fetchone()[0] == 2
    with SQLiteStore(db, read_only=True) as store:
        assert store.get_episode("old").source_text == "我现在住北京。"
        assert store.list_latest("u") == ()


@pytest.mark.parametrize("table", ["temporal_annotations", "state_decisions", "state_decision_inputs", "temporal_state_extension"])
def test_all_state_tables_are_append_only(table):
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        manager(store).query_state(request())
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            store._connection.execute("DELETE FROM " + table)


def test_read_only_queries_do_not_write_and_cannot_silently_upgrade_old_db(tmp_path):
    old = tmp_path / "old.sqlite3"
    with AssertionStore(old):
        pass
    with pytest.raises(ValueError, match="explicit copy"):
        StateStore(old, read_only=True)
    db = tmp_path / "new.sqlite3"
    with StateStore(db, clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
    before = db.read_bytes()
    with StateStore(db, read_only=True, clock=lambda: NOW) as store:
        assert manager(store).preview_state(request()).value == "北京"
        with pytest.raises(RuntimeError, match="read-only"):
            manager(store).query_state(request())
    assert db.read_bytes() == before


def test_missing_future_or_foreign_sources_and_forged_answers_are_rejected():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        service = manager(store)
        original = service.query_state(request(), decision_id="original")
        forged = original.model_copy(update={"decision_id": "forged", "resolution": original.resolution.model_copy(update={"value": "上海"})})
        with store.transaction(), pytest.raises(ValueError, match="reproduce"):
            store.add_decision(forged)
        future = original.inputs[0].model_copy(update={"assertion_id": "future"})
        forged = original.model_copy(update={"decision_id": "missing", "inputs": (future,)})
        with pytest.raises(ValueError):
            store.replay_decision(forged)


def test_omitting_competitor_or_annotation_from_frozen_inputs_is_rejected():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "one", "我现在住北京。", received=instant(6))
        add(store, "two", "我现在住上海。", "上海", received=instant(6))
        service = manager(store)
        decision = service.query_state(request(), decision_id="conflict")
        assert decision.resolution.status == "conflicting"
        fake_answer = decision.resolution.model_copy(update={"status": "supported", "value": "北京",
            "supports": tuple(s for s in decision.resolution.supports if s.value == "北京"),
            "assertion_ids": ("a_one",), "episode_ids": ("one",)})
        fake = decision.model_copy(update={"decision_id": "omission", "inputs": decision.inputs[:1], "resolution": fake_answer})
        with store.transaction(), pytest.raises(ValueError, match="complete visible"):
            store.add_decision(fake)
        hidden = tuple(i.model_copy(update={"annotation_sha256": None}) if i.assertion_id == "a_two" else i
                       for i in decision.inputs)
        fake = decision.model_copy(update={"decision_id": "hidden_annotation", "inputs": hidden,
                                           "resolution": fake_answer})
        with store.transaction(), pytest.raises(ValueError, match="every available annotation"):
            store.add_decision(fake)


def test_invalid_clock_and_reused_query_id_are_not_semantic_unknown():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        service = manager(store)
        service.query_state(request(), decision_id="same")
        with pytest.raises(ValueError, match="another query"):
            service.query_state(request("strict_history", day=date(2026, 5, 1)), decision_id="same")
        with pytest.raises(ValueError, match="future"):
            service.query_state(request().model_copy(update={"evaluated_at": NOW + timedelta(days=1)}))
        with pytest.raises(ValueError, match="another query"):
            manager(store, evidence_budget=1).query_state(request(), decision_id="same")


def test_evidence_budget_and_condition_uncertainty_are_preserved_through_main_api():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。", received=instant(6))
        add(store, "new", "我现在住上海。", "上海", received=instant(6))
        answer = manager(store, evidence_budget=1).query_state(request()).resolution
        assert answer.status == "unknown" and answer.gaps == ("evidence_budget_exceeded",)
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        add(store, "unclear", "我现在住上海。", "上海", received=instant(6).astimezone(timezone.utc), scope="unknown")
        assert manager(store).query_state(request()).resolution.value == "北京"


def test_state_ingestion_and_automatic_decision_are_atomic_on_failure(monkeypatch):
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        service = manager(store)
        def fail(_):
            raise RuntimeError("injected persistence failure")
        monkeypatch.setattr(store, "add_decision", fail)
        with pytest.raises(RuntimeError, match="injected"):
            ingest(service, "old")
        assert store.list_outcomes("u") == () and store.list_latest("u") == ()
        assert len(store.assertions("u")) == 1  # independently durable source survives
        assert store.decisions("u") == ()


def test_actual_mock_pipeline_reaches_state_api_without_new_prompt_or_calls():
    config = load_settings(ROOT / "configs/assertion.runtime.v3.json")
    first_text, second_text = "我现在住北京。", "我现在住上海。"
    raw_first = memory(first_text, predicate="primary_residence", object="北京", modality="current_fact",
        current_observation=True, observation_evidence=first_text)
    raw_second = memory(second_text, predicate="primary_residence", object="上海", modality="current_fact",
        current_observation=True, observation_evidence=second_text)
    relation = json.dumps(json.loads(analysis()) | {"retention_reason": "durable_assertion"}, ensure_ascii=False)
    replies = [extraction(raw_first), relation]
    backend = MockChatBackend(replies)
    with StateStore(clock=lambda: NOW) as store:
        pipeline = build_state_pipeline(store, config, backend)
        old = pipeline.process(episode("one", first_text, instant(3)), processed_at=instant(3))
        second_relation = json.dumps(json.loads(analysis(relations=[
            {"fact_id": old[0].accepted_fact_id, "relation": "contradictory"}], compatibility=[
            {"fact_id": old[0].accepted_fact_id, "same_assertion": False, "can_coexist": False,
             "evidence_text": second_text}])) |
            {"retention_reason": "valuable_update"}, ensure_ascii=False)
        replies.extend([extraction(raw_second), second_relation])
        new = pipeline.process(episode("two", second_text, instant(6)), processed_at=instant(6))
        query = request().model_copy(update={"predicate": "primary_residence"})
        assert old[0].event.action == UpdateAction.ADD and new[0].event.action == UpdateAction.CONFIRM
        assert pipeline.manager.query_state(query).resolution.value == "上海"
        assert len(backend.calls) == 4 and len(store.attempts("u")) == 4
        assert len(store.assertions("u")) == 2 and len(store.decisions("u")) == 3
        assert store.list_latest("u")[0].valid_to is None
        assert pipeline.process(episode("one", first_text, instant(3)), processed_at=instant(3)) == old
        assert len(backend.calls) == 4  # idempotent replay does not call the model


def test_legacy_action_compatibility_and_engine_fingerprint_are_explicit():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "我现在住北京。")
        service = manager(store)
        assert ingest(service, "old").policy_version == "state-storage-v1"
        original = service.query_state(request())
        changed = original.model_copy(update={"engine_sha256": "0" * 64})
        with pytest.raises(ValueError, match="archived"):
            store.replay_decision(changed)


def test_no_implicit_source_creation_when_bypassing_durable_ingestion():
    with StateStore(clock=lambda: NOW) as store:
        with AssertionStore() as temporary:
            add(temporary, "old", "我现在住北京。")
            record = temporary.assertions("u")[0]
            source = temporary.get_episode("old")
        raw = IngestRequest(request_id="unsafe", episode=source, candidate=record.memory,
                            analysis=SemanticAnalysis(), processed_at=instant(3))
        with pytest.raises(ValueError, match="durable"):
            manager(store).ingest(raw)


def test_main_state_manager_does_not_expose_legacy_projection_as_current_or_strict_history():
    with StateStore(clock=lambda: NOW) as store:
        service = manager(store)
        with pytest.raises(RuntimeError, match="query_state"):
            service.accepted("u")
        with pytest.raises(RuntimeError, match="strict_history"):
            service.at("u", date(2026, 5, 22))


def test_legacy_writer_cannot_silently_reintroduce_factual_cutoff_into_state_store():
    with StateStore(clock=lambda: NOW) as store:
        add(store, "old", "从2026-01-01开始，我现在住北京。", start=date(2026, 1, 1))
        ingest(manager(store), "old")
        text = "我在2026-05-13从北京搬到上海。"
        add(store, "change", text, "上海", received=instant(6), observation=False,
            start=date(2026, 5, 13), transition=move(text))
        unsafe = RetentionMemoryManager(store, POLICY)
        with pytest.raises(ValueError, match="implicit factual cutoff"):
            ingest(unsafe, "change", intent="replace", target_fact_id="f_old", evidence_text=text)
        assert store.list_latest("u")[0].valid_to is None and len(store.history("f_old")) == 1


def test_primary_offline_cli_and_read_only_cli_are_reproducible(tmp_path):
    spec = importlib.util.spec_from_file_location("run_state", ROOT / "scripts/run_state_memory.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    text = "我现在住北京。"
    source = episode("cli", text, instant(3))
    raw = memory(text, predicate="primary_residence", object="北京", modality="current_fact",
                 current_observation=True, observation_evidence=text)
    relation = json.dumps(json.loads(analysis()) | {"retention_reason": "durable_assertion"}, ensure_ascii=False)
    query = request().model_copy(update={"predicate": "primary_residence"}).model_dump(mode="json")
    # Evaluation time must follow actual annotation generation in this command.
    from datetime import datetime, timezone
    query["evaluated_at"] = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    # Invalid future evaluations are reported separately, never as UNKNOWN.
    valid = {k: v for k, v in query.items() if k != "evaluated_at"}
    payload = dict(episodes=[source.model_dump(mode="json")], mock_replies=[extraction(raw), relation], queries=[valid, query])
    path = tmp_path / "input.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    report = module.run(load_settings(ROOT / "configs/assertion.runtime.v3.json"), path, tmp_path / "run")
    assert report["new_model_calls"] == 0 and report["mock_chat_calls"] == 2
    assert report["events"][0]["status"] == "applied"
    assert report["queries"][0]["decision"]["resolution"]["value"] == "北京"
    assert report["queries"][1]["status"] == "invalid_query"
    import subprocess
    import sys
    db = tmp_path / "run/state.sqlite3"
    before = db.read_bytes()
    decision_id = report["queries"][0]["decision"]["decision_id"]
    for arguments in (["--decision", decision_id], ["--request", str(path.with_name("query.json"))]):
        path.with_name("query.json").write_text(json.dumps(valid), encoding="utf-8")
        completed = subprocess.run([sys.executable, "-X", "utf8", "scripts/query_state_memory.py",
            "--db", str(db), *arguments], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True)
        assert json.loads(completed.stdout)["value"] == "北京"
    assert db.read_bytes() == before


def test_archived_real_assertions_use_primary_state_api_and_replay_after_reopen(tmp_path):
    spec = importlib.util.spec_from_file_location("verify_state", ROOT / "scripts/verify_state_integration.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.run(ROOT, tmp_path / "saved")
    assert len(report["queries"]) == 9 and len(report["per_event_probes"]) == 7
    assert len(report["annotations"]) == 7 and report["new_model_calls"] == 0
    assert all(q["matches_stage1"] and q["frozen_replay_verified"] and not q["future_references"] for q in report["queries"])


def test_shipped_mock_demo_exercises_storage_state_and_strict_history(tmp_path):
    spec = importlib.util.spec_from_file_location("demo_state", ROOT / "scripts/run_state_memory.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.run(load_settings(ROOT / "configs/assertion.runtime.v3.json"), ROOT / "data/samples/state_v1.json",
                        tmp_path / "demo")
    assert [e["status"] for e in report["events"]] == ["applied", "applied"]
    assert [e["storage_operations"][0]["event"]["action"] for e in report["events"]] == ["ADD", "CONFIRM"]
    assert [q["decision"]["resolution"]["value"] for q in report["queries"]] == ["上海", None, "上海"]
    assert report["legacy_fact_projection"][0]["valid_to"] is None
    assert report["new_model_calls"] == 0 and report["mock_chat_calls"] == 4
