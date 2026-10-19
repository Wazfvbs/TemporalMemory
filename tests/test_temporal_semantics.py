"""Native temporal contracts, intentionally independent of dataset gold."""

from datetime import date, datetime, timedelta, timezone
import json

import pytest
from pydantic import ValidationError

from temporal_memory.contracts import Episode, MemoryFact
from temporal_memory.contracts.assertions import AssertionRecord
from temporal_memory.contracts.inference import ExtractionEvidence
from temporal_memory.contracts.layered import DatedTransition, LayeredAssertionRecord
from temporal_memory.contracts.temporal import TemporalAnnotation, TemporalRequest
from temporal_memory.storage.assertions import AssertionStore
from temporal_memory.temporal.annotations import annotate
from temporal_memory.temporal.semantics import TemporalResolver


ZONE = timezone(timedelta(hours=8))
NOW = datetime(2026, 10, 19, 12, tzinfo=ZONE)


def instant(month, day=1, hour=10):
    return datetime(2026, month, day, hour, tzinfo=ZONE)


def add(store, name, text, value="北京", *, received=None, recorded=None, known=None,
        observation=True, modality="current_fact", condition=None, scope="unconditional",
        polarity="affirmed", uncertainty=(), transition=None, start=None, end=None):
    recorded = recorded or received or instant(3)
    received = received or recorded
    source = Episode(episode_id=name, user_id="u", source_type="test", source_text=text,
                     recorded_at=recorded, created_at=received)
    fact = MemoryFact(fact_id="f_" + name, subject="user", predicate="residence", object=value,
        modality=modality, condition=condition, recorded_at=recorded, status="current",
        source_episode_id=name, valid_from=start, valid_to=end)
    common = dict(assertion_id="a_" + name, episode_id=name, user_id="u", known_at=known or received,
        memory=fact, evidence=ExtractionEvidence(evidence_text=text, start_expression=None,
            end_expression=None, earliest_start=None, latest_start=None, earliest_end=None, latest_end=None),
        content_status="explicit", polarity=polarity, condition_scope=scope,
        uncertainty_dimensions=uncertainty, current_observation=observation,
        observation_evidence=text if observation else None)
    if transition is not None:
        record = LayeredAssertionRecord(**common, transition=transition, transition_origin="model",
            observation_origin="model" if observation else "none", observation_time=recorded if observation else None,
            raw_memory={"unmodified": True})
    else:
        record = AssertionRecord(**common)
    with store.transaction():
        store.add_episode(source)
        store.add_assertion(record)
    return annotate(record, source, created_at=NOW)


def request(mode="latest_known", *, cutoff=None, day=None, reference=None, **extra):
    cutoff = cutoff or instant(8)
    return TemporalRequest(user_id="u", subject="user", predicate="residence", mode=mode,
        known_as_of=cutoff, evaluated_at=NOW, interpretation="reanalysis",
        reference_at=(reference or cutoff) if mode == "latest_known" else None,
        valid_on=day, **extra)


def resolver(store, annotations, **kwargs):
    return TemporalResolver(store, annotations, single_valued_predicates={"residence"}, **kwargs)


def move(text, *, constraint=None, begin=None, through=None):
    return DatedTransition(previous_object="北京", new_object="上海", change_expression="从北京搬到上海",
        event_date_expression="2026-05-13", evidence_text=text,
        single_change_evidence=constraint, constraint_evidence=constraint,
        scope_start_expression=begin, scope_end_expression=through)


def test_new_observation_exits_latest_without_rewriting_history_or_filling_gap():
    with AssertionStore() as store:
        annotations = [add(store, "old", "我现在住北京。"),
                       add(store, "new", "我现在住上海。", "上海", received=instant(6))]
        before = tuple(a.model_dump_json() for a in store.assertions("u"))
        service = resolver(store, annotations)
        latest = service.resolve(request())
        assert latest.value == "上海" and latest.assertion_ids == ("a_new",)
        assert "latest_known_is_defeasible_and_not_proof_of_current_validity" in latest.assumptions
        assert service.resolve(request("strict_history", day=date(2026, 5, 22))).status == "unknown"
        assert service.resolve(request("strict_history", day=date(2026, 3, 1))).value == "北京"
        assert tuple(a.model_dump_json() for a in store.assertions("u")) == before
        assert store.list_latest("u") == ()  # no legacy fact/version writes
        assert annotations[0].coverage_through is None and annotations[0].asserted_start is None


def test_until_today_is_coverage_not_termination_and_outside_is_unknown():
    with AssertionStore() as store:
        item = add(store, "span", "从2026-01-01起直到现在，我一直住北京。", received=instant(3),
                   start=date(2026, 1, 1), end=date(2026, 3, 1))
        assert (item.coverage_start, item.coverage_through) == (date(2026, 1, 1), date(2026, 3, 1))
        assert "coverage_end_is_not_fact_termination" in item.notes
        assert "legacy_valid_to_not_used_as_termination" in item.notes
        service = resolver(store, [item])
        assert service.resolve(request("strict_history", day=date(2026, 2, 1))).value == "北京"
        assert service.resolve(request("strict_history", day=date(2026, 3, 2))).status == "unknown"


def test_end_only_and_fuzzy_start_never_create_full_interval():
    with AssertionStore() as store:
        item = add(store, "fuzzy", "从2026年2月起到今天，我一直住北京。", end=date(2026, 3, 1),
                   uncertainty=("time",))
        assert item.coverage_start is None and item.asserted_start is None
        service = resolver(store, [item])
        assert service.resolve(request()).value == "北京"
        assert service.resolve(request("strict_history", day=date(2026, 2, 15))).status == "unknown"


@pytest.mark.parametrize("prefix", ["大概", "大约", "可能"])
def test_approximate_explicit_date_does_not_become_certain_onset(prefix):
    with AssertionStore() as store:
        item = add(store, "approx", prefix + "从2026-02-01开始，我住北京。", observation=False,
                   uncertainty=("time",), start=date(2026, 2, 1))
        assert item.asserted_start is None
        assert resolver(store, [item]).resolve(request("strict_history", day=date(2026, 2, 1))).status == "unknown"


def test_explicit_start_supports_that_day_but_not_an_unobserved_later_day():
    with AssertionStore() as store:
        item = add(store, "start", "从2026-02-01开始，我住北京。", observation=False,
                   start=date(2026, 2, 1))
        service = resolver(store, [item])
        assert service.resolve(request("strict_history", day=date(2026, 2, 1))).value == "北京"
        assert service.resolve(request("strict_history", day=date(2026, 2, 10))).status == "unknown"


def test_late_historical_statement_uses_referenced_day_instead_of_arrival_order():
    with AssertionStore() as store:
        annotations = [add(store, "new", "我现在住上海。", "上海", received=instant(6)),
            add(store, "late", "我在2026-03-01住北京。", received=instant(7), observation=False,
                modality="historical_fact", start=date(2026, 3, 1))]
        service = resolver(store, annotations)
        assert service.resolve(request()).value == "上海"
        assert service.resolve(request("strict_history", day=date(2026, 3, 1), cutoff=instant(6))).status == "unknown"
        assert service.resolve(request("strict_history", day=date(2026, 3, 1))).value == "北京"


def test_dated_transition_updates_latest_even_without_current_observation():
    with AssertionStore() as store:
        text = "我在2026-05-13从北京搬到上海。"
        annotations = [add(store, "old", "我现在住北京。"),
            add(store, "change", text, "上海", received=instant(6), observation=False,
                modality="historical_fact", transition=move(text))]
        service = resolver(store, annotations)
        assert service.resolve(request()).value == "上海"
        assert service.resolve(request("strict_history", day=date(2026, 4, 10))).status == "unknown"
        assert service.resolve(request("strict_history", day=date(2026, 5, 13))).value == "上海"
        assert store.assertions("u")[0].memory.valid_to is None


def test_late_bounded_proof_changes_present_account_but_not_past_knowledge():
    with AssertionStore() as store:
        constraint = "从2026年2月到现在这段时间里只搬过这一次"
        text = "我在2026-05-13从北京搬到上海，" + constraint + "。"
        annotations = [add(store, "old", "从2026年2月起到今天，我一直住北京。"),
            add(store, "new", "我现在住上海。", "上海", received=instant(6)),
            add(store, "late", text, "上海", received=instant(7), observation=False, modality="historical_fact",
                transition=move(text, constraint=constraint, begin="2026年2月", through="现在"))]
        service = resolver(store, annotations)
        before = service.resolve(request("strict_history", day=date(2026, 5, 22), cutoff=instant(6)))
        after = service.resolve(request("strict_history", day=date(2026, 5, 22)))
        assert before.status == "unknown" and "a_late" not in before.assertion_ids
        assert after.value == "上海" and any(s.kind == "derived_coverage" for s in after.supports)
        assert service.resolve(request("strict_history", day=date(2026, 4, 10))).value == "北京"
        assert service.resolve(request("strict_history", day=date(2026, 2, 1))).status == "unknown"
        assert service.resolve(request("strict_history", day=date(2026, 7, 2))).status == "unknown"
        assert service.resolve(request("strict_history", day=date(2026, 5, 22), cutoff=instant(6))) == before


@pytest.mark.parametrize("modality", ["future_plan", "hypothesis", "preference"])
def test_nonfacts_do_not_replace_observed_fact(modality):
    with AssertionStore() as store:
        annotations = [add(store, "old", "我现在住北京。"),
            add(store, "plan", "从2026-07-01开始，我计划住上海。", "上海", received=instant(6),
                observation=False, modality=modality)]
        assert resolver(store, annotations).resolve(request()).value == "北京"


def test_future_observation_and_future_start_do_not_override_earlier_reference():
    with AssertionStore() as store:
        annotations = [add(store, "old", "我现在住北京。"),
            add(store, "future", "从2026-09-01开始，我住上海。", "上海", received=instant(7), observation=False)]
        assert resolver(store, annotations).resolve(request()).value == "北京"


def test_same_day_opposing_observations_are_conflicting_without_invented_order():
    with AssertionStore() as store:
        annotations = [add(store, "one", "我现在住北京。", received=instant(6, hour=10)),
            add(store, "two", "我现在住上海。", "上海", received=instant(6, hour=12))]
        service = resolver(store, annotations)
        assert service.resolve(request()).status == "conflicting"
        assert service.resolve(request("strict_history", day=date(2026, 6, 1))).status == "conflicting"
        assert service.resolve(request(reference=instant(6, hour=11))).value == "北京"


def test_negative_observation_does_not_resurrect_an_older_alternative():
    with AssertionStore() as store:
        annotations = [add(store, "old", "我现在住北京。"),
            add(store, "new", "我现在住上海。", "上海", received=instant(6)),
            add(store, "negative", "我现在不是住上海。", "上海", received=instant(7), polarity="negated")]
        answer = resolver(store, annotations).resolve(request())
        assert answer.status == "unknown" and answer.value is None
        assert set(answer.assertion_ids) == {"a_new", "a_negative"}


@pytest.mark.parametrize("scope,condition", [("unknown", None), ("conditional", "获批")])
def test_unknown_or_different_conditions_do_not_override_unconditional_state(scope, condition):
    with AssertionStore() as store:
        annotations = [add(store, "old", "我现在住北京。"),
            add(store, "conditional", "获批时我现在住上海。", "上海", received=instant(6), scope=scope, condition=condition)]
        service = resolver(store, annotations)
        assert service.resolve(request()).value == "北京"
        if condition:
            assert service.resolve(request(condition=condition)).status == "unknown"
            assert service.resolve(request(condition=condition, satisfied_conditions=frozenset({condition}))).value == "上海"


def test_reanalysis_does_not_claim_annotations_were_available_in_the_past():
    with AssertionStore() as store:
        item = add(store, "old", "我现在住北京。")
        service = resolver(store, [item])
        assert service.resolve(request()).value == "北京"
        q = request().model_copy(update={"interpretation": "recorded"})
        assert service.resolve(q).status == "unknown"


def test_future_evidence_is_filtered_before_even_validating_its_annotation():
    with AssertionStore() as store:
        old = add(store, "old", "我现在住北京。")
        new = add(store, "future", "我现在住上海。", "上海", received=instant(7))
        corrupt_future = new.model_copy(update={"assertion_sha256": "0" * 64})
        service = resolver(store, [old, corrupt_future])
        assert service.resolve(request(cutoff=instant(6))).value == "北京"
        with pytest.raises(ValueError, match="altered"):
            service.resolve(request())


def test_annotation_tampering_and_source_rebinding_are_rejected():
    with AssertionStore() as store:
        item = add(store, "old", "我现在住北京。")
        forged = item.model_copy(update={"coverage_start": date(2026, 1, 1), "coverage_through": date(2026, 7, 1)})
        with pytest.raises(ValueError, match="altered"):
            resolver(store, [forged]).resolve(request())
        with pytest.raises(ValueError, match="duplicate"):
            resolver(store, [item, item])
        payload = json.loads(item.model_dump_json()) | {"created_at": "2026-01-01T00:00:00Z"}
        with pytest.raises(ValidationError, match="backdated"):
            TemporalAnnotation.model_validate_json(json.dumps(payload))


def test_evidence_and_character_budgets_do_not_turn_incomplete_proofs_into_answers():
    with AssertionStore() as store:
        annotations = [add(store, "one", "我现在住北京。", received=instant(6)),
                       add(store, "two", "我现在住上海。", "上海", received=instant(6))]
        assert resolver(store, annotations, evidence_budget=1).resolve(request()).gaps == ("evidence_budget_exceeded",)
        assert resolver(store, annotations, context_char_budget=1).resolve(request()).status == "unknown"


def test_dates_from_another_clause_and_unverified_legacy_bounds_are_not_coverage():
    with AssertionStore() as store:
        item = add(store, "unrelated", "从2026-01-01开始，我负责北京项目，而我住上海。", "上海",
                   observation=False, start=date(2026, 1, 1), end=date(2026, 7, 1))
        assert item.asserted_start is None and item.coverage_start is None
        answer = resolver(store, [item]).resolve(request("strict_history", day=date(2026, 4, 10)))
        assert answer.status == "unknown" and not answer.episode_ids


def test_missing_annotation_is_unknown_and_unconfigured_predicate_is_an_error():
    with AssertionStore() as store:
        add(store, "old", "我现在住北京。")
        service = resolver(store, [])
        assert service.resolve(request()).status == "unknown"
        with pytest.raises(ValueError, match="single-valued"):
            service.resolve(request().model_copy(update={"predicate": "likes_language"}))


def test_derived_interval_uses_two_evidence_units_and_is_not_trimmed_to_fit_budget():
    with AssertionStore() as store:
        constraint = "从2026年2月到现在这段时间里只搬过这一次"
        text = "我在2026-05-13从北京搬到上海，" + constraint + "。"
        annotations = [add(store, "old", "从2026年2月起到今天，我一直住北京。"),
            add(store, "late", text, "上海", received=instant(7), observation=False, modality="historical_fact",
                transition=move(text, constraint=constraint, begin="2026年2月", through="现在"))]
        answer = resolver(store, annotations, evidence_budget=1).resolve(
            request("strict_history", day=date(2026, 5, 22)))
        assert answer.status == "unknown" and answer.gaps == ("evidence_budget_exceeded",)


def test_contradictory_single_transition_constraint_is_not_silently_used_by_latest():
    with AssertionStore() as store:
        constraint = "从2026年2月到现在这段时间里只搬过这一次"
        text = "我在2026-05-13从北京搬到上海，" + constraint + "。"
        annotations = [add(store, "old", "从2026年2月起到今天，我一直住北京。"),
            add(store, "opposing", "我现在住北京。", received=instant(6)),
            add(store, "late", text, "上海", received=instant(7), observation=False, modality="historical_fact",
                transition=move(text, constraint=constraint, begin="2026年2月", through="现在"))]
        service = resolver(store, annotations)
        assert service.resolve(request(cutoff=instant(7))).status == "conflicting"
        assert service.resolve(request("strict_history", day=date(2026, 6, 1))).status == "conflicting"


def test_saved_real_assertions_replay_without_gold_or_changes_to_legacy_files(tmp_path):
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("temporal_replay", root / "scripts/verify_temporal_semantics.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.run(root, tmp_path / "diagnostic")
    assert report["new_model_calls"] == 0 and report["gold_read"] is False
    assert len(report["queries"]) == 9 and len(report["annotations"]) == 7
    assert all(report["checks"].values())
    assert all(q["future_reference_count"] == 0 for q in report["queries"])


@pytest.mark.parametrize("changes", [
    {"known_as_of": datetime(2026, 6, 1)},
    {"valid_on": date(2026, 6, 1)},
    {"reference_at": None},
    {"evaluated_at": instant(1)},
    {"condition": " "},
])
def test_query_errors_are_validation_errors_not_semantic_unknown(changes):
    raw = request().model_dump() | changes
    with pytest.raises(ValidationError):
        TemporalRequest.model_validate(raw)
