"""Sufficient direct confirmations versus joint evidence under fixed budgets."""
from datetime import date, timedelta

import pytest

from temporal_memory.api.contracts import QuerySpec, now
from temporal_memory.query.recall import _representative
from temporal_memory.query.service import QueryService
from temporal_memory.storage.state import StateStore
from test_natural_query import add, Model, POLICY


def query(store, **changes):
    return QueryService(POLICY).execute(store, 'u', QuerySpec(kind='recall', predicates=['likes'],
        known_as_of=now(), **changes), 'q')


def test_three_factual_values_with_two_sources_each_fit_original_budget():
    with StateStore() as store:
        for value in ('tea', 'coffee', 'water'):
            for n in range(2):
                add(store, 'u', value + str(n), value, modality='current_fact')
        before = tuple(store.assertions('u'))
        result = query(store)
        assert result['status'] == 'supported'
        assert {e['assertion']['memory']['object'] for e in result['evidence']} == {'tea', 'coffee', 'water'}
        assert result['budget']['assertion_count'] == 3
        assert result['budget']['omitted_fact_count'] == 0
        assert not result['incomplete']
        assert all(len(g['source_assertion_ids']) == 2 and len(g['selected_assertion_ids']) == 1
                   for g in result['evidence_selection']['groups'])
        assert tuple(store.assertions('u')) == before


def test_real_overflow_reports_number_of_unshown_facts():
    with StateStore() as store:
        for n in range(4):
            add(store, 'u', str(n), 'item' + str(n), modality='current_fact')
        result = query(store)
        assert result['status'] == 'partial'
        assert result['budget']['available_fact_count'] == 4
        assert result['budget']['omitted_fact_count'] == 1
        assert result['budget']['assertion_count'] == 3
        assert '1 项' in result['answer']


@pytest.mark.parametrize('modality,status', [('preference', 'conflicting'), ('current_fact', 'insufficient_evidence')])
def test_conflicting_sources_are_kept_together_and_never_represented_by_positive_only(modality, status):
    with StateStore() as store:
        for key in ('positive1', 'positive2'):
            add(store, 'u', key, 'tea', modality=modality)
        add(store, 'u', 'negative', 'tea', modality=modality, polarity='negated')
        result = query(store)
        assert result['status'] == status
        assert set(result['evidence_bundle']['assertion_ids']) == {'a_positive1', 'a_positive2', 'a_negative'}
        assert result['evidence_selection']['groups'][0]['rule'] == 'complete_evidence_group'
        limited = query(store, assertion_budget=2)
        assert not limited['evidence'] and limited['incomplete']


def test_modality_and_conditions_remain_distinct_facts():
    with StateStore() as store:
        add(store, 'u', 'pref', 'tea')
        add(store, 'u', 'plan', 'tea', modality='future_plan')
        add(store, 'u', 'conditional', 'tea', condition='at work')
        result = query(store)
        assert result['budget']['fact_count'] == 3
        assert set(result['evidence_bundle']['assertion_ids']) == {'a_pref', 'a_plan', 'a_conditional'}


@pytest.mark.parametrize('difference', ['dates', 'unknown_condition', 'observation', 'modality'])
def test_representative_requires_interchangeable_time_and_identity(difference):
    with StateStore() as store:
        a = add(store, 'u', 'a', 'tea', modality='current_fact')
        b = add(store, 'u', 'b', 'tea', modality='current_fact')
        if difference == 'dates':
            b = b.model_copy(update={'memory': b.memory.model_copy(update={'valid_from': date(2026, 1, 1)})})
        elif difference == 'unknown_condition':
            b = b.model_copy(update={'condition_scope': 'unknown'})
        elif difference == 'observation':
            b = b.model_copy(update={'current_observation': True})
        else:
            b = b.model_copy(update={'memory': b.memory.model_copy(update={'modality': 'historical_fact'})})
        records = {r.assertion_id: (r, store.get_episode(r.episode_id)) for r in (a, b)}
        group = dict(assertion_ids=['a_a', 'a_b'], predicate='likes', status='supported', support_kind='direct')
        assert _representative(group, records, POLICY, QuerySpec(kind='recall', known_as_of=now())) == ['a_a', 'a_b']


@pytest.mark.parametrize('kind', ['derived', 'mixed'])
def test_joint_proof_is_never_reduced_even_if_memory_values_match(kind):
    with StateStore() as store:
        a = add(store, 'u', 'a', 'tea', modality='current_fact')
        b = add(store, 'u', 'b', 'tea', modality='current_fact')
        records = {r.assertion_id: (r, store.get_episode(r.episode_id)) for r in (a, b)}
        group = dict(assertion_ids=['a_a', 'a_b'], predicate='likes', status='supported', support_kind=kind)
        assert _representative(group, records, POLICY, QuerySpec(kind='recall', known_as_of=now())) == ['a_a', 'a_b']


def test_history_keeps_complete_groups_and_cutoff_excludes_later_confirmations(monkeypatch):
    with StateStore() as store:
        current = now()
        monkeypatch.setattr('test_natural_query.now', lambda: current - timedelta(days=3))
        add(store, 'u', 'old', 'tea', modality='current_fact')
        cutoff = current - timedelta(days=2)
        monkeypatch.setattr('test_natural_query.now', lambda: current - timedelta(days=1))
        add(store, 'u', 'late', 'tea', modality='current_fact')
        early = QueryService(POLICY).execute(store, 'u', QuerySpec(kind='recall', known_as_of=cutoff), 'early')
        assert early['evidence_bundle']['assertion_ids'] == ['a_old']
        historical = query(store, mode='strict_history', valid_on=cutoff.date())
        assert all(g['source_assertion_ids'] == g['selected_assertion_ids']
                   for g in historical['evidence_selection']['groups'])


def test_model_citations_must_cover_selected_recall_facts():
    with StateStore() as store:
        add(store, 'u', 'tea', 'tea')
        add(store, 'u', 'coffee', 'coffee')
        model = Model(answer={'status': 'supported', 'text': 'tea and coffee',
                              'citations': ['a_tea'], 'gaps': []})
        result = QueryService(POLICY, chat=model).execute(store, 'u', QuerySpec(kind='recall',
            known_as_of=now()), 'q', question='What do I like?', answer_mode='model')
        assert result['answer_detail']['error_code'] == 'answer_missing_fact_citations'
        assert result['answer_detail']['mode'] == 'deterministic_fallback'
        assert set(result['answer_detail']['citations']) == {'a_tea', 'a_coffee'}
