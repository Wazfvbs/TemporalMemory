"""Query-boundary regressions; original model responses stay immutable."""
import hashlib
import json
from pathlib import Path
from urllib.error import URLError

import pytest

from temporal_memory.api.contracts import DraftInput, now
from temporal_memory.extraction.structured import OutputRejected
from temporal_memory.providers.base import ModelCallError
from temporal_memory.providers.http import HTTPSettings, _JSONClient
from temporal_memory.query.catalog import visible_records
from temporal_memory.query.compiler import check_binding, normalize_binding, compile_query, QueryScope, resolve_scope
from temporal_memory.query.contracts import QueryIntent, QueryBinding, QuerySpec
from temporal_memory.query.service import QueryService
from temporal_memory.retrieval.query import QueryCandidateRetriever
from temporal_memory.storage.state import StateStore
from test_natural_query import Model, POLICY, add
from test_query_intent import Replies


def saved(case):
    item = next(r for r in json.loads(Path('tests/fixtures/query_binding_20261030.json').read_text(encoding='utf-8'))
                if r['case'] == case)
    assert hashlib.sha256(item['response'].encode()).hexdigest() == item['trace']['response_sha256']
    return item['response']


def test_saved_deadline_name_resolves_without_changing_raw_response():
    raw = saved('Q1')
    binding = QueryBinding.model_validate_json(raw)
    intent = QueryIntent(operation='recall', subject='星河-01', relations=[{'text': '截止', 'meaning': 'deadline'}])
    options = {'entities': ['user', '星河-01'], 'predicates': {'project_official_deadline': ''},
               'object_types': ['date', 'literal'],
               'candidates': [{'assertion_id': aid} for aid in binding.relevant_assertion_ids]}
    model = Replies(raw)
    events = []
    resolved, _ = QueryService(POLICY, chat=model, observer=lambda *e: events.append(e))._bind_model(
        '星河-01什么时候截止', intent, options)
    assert resolved.subject == '星河-01'
    assert events[0][1] == raw
    assert events[0][2]['binding_resolution']['subject'] == {'raw': '星河 -01', 'resolved': '星河-01'}


@pytest.mark.parametrize('proposed,entities', [('星河-02', ['星河-01']), ('星 河 -01', ['星河-01', '星河 -01'])])
def test_name_resolution_never_guesses_another_or_ambiguous_identity(proposed, entities):
    options = {'entities': ['user', *entities], 'predicates': {}, 'object_types': []}
    binding = normalize_binding(QueryBinding(subject=proposed), options)
    with pytest.raises(OutputRejected):
        check_binding(binding, QueryIntent(operation='recall', subject='星河-01'), options)


def test_saved_empty_movie_selection_is_a_normal_empty_answer():
    plan = QueryIntent(operation='recall', category={'text': '电影', 'meaning': 'movie'})
    model = Replies(plan.model_dump(mode='json'), saved('Q8'))
    with StateStore() as store:
        add(store, 'u', 'py', 'Python')
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, 'u', DraftInput(question='我最喜欢的电影是什么'), model_allowed=True)
        spec = QuerySpec.model_validate(draft['query'])
        assert spec.predicates == [] and spec.object_types == []
        result = service.execute(store, 'u', spec, 'q', retrieval=draft['retrieval'])
        assert result['answer_detail']['citations'] == []
        assert result['status'] == 'insufficient_evidence'


def test_purpose_is_quoted_semantic_context_not_a_graph_endpoint():
    plan = QueryIntent(operation='recall', context='个人笔记', relations=[{'text': '用', 'meaning': 'uses'}])
    original = QueryBinding.model_validate_json(saved('Q3'))
    # Corrected fixture is explicit, not reported as a real model improvement.
    corrected = original.model_copy(update={'target': None, 'relevant_assertion_ids': ['a_notes']})
    model = Replies(plan.model_dump(mode='json'), corrected.model_dump(mode='json'))
    with StateStore() as store:
        add(store, 'u', 'notes', 'Obsidian', predicate='uses', entity_type='tool')
        add(store, 'u', 'other', 'VSCode', predicate='uses', entity_type='tool')
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, 'u', DraftInput(question='我用什么工具记个人笔记'), model_allowed=True)
        spec = QuerySpec.model_validate(draft['query'])
        assert spec.target is None
        result = service.execute(store, 'u', spec, 'q', retrieval=draft['retrieval'])
        assert result['evidence_bundle']['assertion_ids'] == ['a_notes']


def test_current_state_with_factual_modality_excludes_future_plan_before_answering():
    plan = QueryIntent(operation='recall', relations=[{'text': '住', 'meaning': 'primary_residence'}],
                       modalities=['current_fact'])
    model = Model(plan.model_dump(mode='json'))
    with StateStore() as store:
        add(store, 'u', 'current', '杭州', predicate='primary_residence', modality='current_fact')
        add(store, 'u', 'plan', '深圳', predicate='primary_residence', modality='future_plan')
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, 'u', DraftInput(question='我现在住哪里'), model_allowed=True)
        spec = QuerySpec.model_validate(draft['query'])
        assert spec.kind == 'state'
        result = service.execute(store, 'u', spec, 'q', retrieval=draft['retrieval'],
                                 question='我现在住哪里', answer_mode='model')
        assert result['answer_detail']['mode'] == 'model'
        assert result['evidence_bundle']['assertion_ids'] == ['a_current']
        assert '深圳' not in result['answer']
    future = compile_query(plan.model_copy(update={'modalities': ['future_plan']}),
        QueryBinding(subject='user', predicates=['primary_residence'], relevant_assertion_ids=['a_plan']),
        QueryScope(now()), POLICY)
    assert future.kind == 'recall'


def test_modality_proposal_does_not_hide_factual_candidates_before_binding():
    with StateStore() as store:
        for i in range(35):
            add(store, 'u', str(i), str(i), modality='current_fact')
        add(store, 'u', 'plan', '学习', modality='future_plan', condition='有空')
        retrieval = QueryCandidateRetriever().retrieve('有空计划做什么',
            QueryIntent(operation='recall', modalities=['future_plan']), visible_records(store, 'u', now()))
        assert any(i['assertion_id'] != 'a_plan' for i in retrieval['items'])
        assert retrieval['incomplete']


def test_answer_candidate_cannot_become_an_unrequested_endpoint_filter():
    intent = QueryIntent(operation='recall', relations=[{'text': '学', 'meaning': 'training'}])
    options = {'entities': ['user', 'Rust'], 'predicates': {'training_plan': ''}, 'object_types': [],
               'candidates': [{'assertion_id': 'a_plan'}]}
    raw = QueryBinding(subject='user', target='Rust', predicates=['training_plan'], relevant_assertion_ids=['a_plan'])
    resolved = normalize_binding(raw, options, intent)
    check_binding(resolved, intent, options)
    assert resolved.target is None and raw.target == 'Rust'
    assert resolved.relevant_assertion_ids == ['a_plan']


def test_question_interpreter_receives_clock_but_no_memory():
    model = Model({'operation': 'recall'})
    reference = now()
    QueryService(POLICY, chat=model)._interpret_model('我的经历', reference_at=reference)
    assert model.calls[0] == {'question': '我的经历', 'reference_at': reference.isoformat()}


@pytest.mark.parametrize('case,question,day', [
    ('Q6', '2026年5月1日，我主要住在哪个城市？', '2026-05-01'),
    ('Q7', '2026年10月10日，我参与的项目中，哪个使用Go开发后端？', '2026-10-10'),
])
def test_saved_date_whitespace_preserves_historical_scope_without_retry(case, question, day):
    rows = json.loads(Path('tests/fixtures/query_time_whitespace_20261030.json').read_text(encoding='utf-8'))
    saved = next(r for r in rows if r['case'] == case)
    raw = saved['response']
    assert hashlib.sha256(raw.encode()).hexdigest() == saved['trace']['response_sha256']
    model, events = Replies(raw), []
    intent, attempts = QueryService(POLICY, chat=model, observer=lambda *e: events.append(e))._interpret_model(question)
    assert len(attempts) == 1 and events[0][1] == raw
    scope = resolve_scope(intent, known_as_of=now(), reference_at=now())
    assert scope.valid_on.isoformat() == day
    assert intent.condition is None
    assert events[0][2]['source_resolution']['fact_time']['rule'] == 'source-whitespace-v1'


@pytest.mark.parametrize('bad', ['2026年5月2日', '2025年5月1日'])
def test_date_grounding_never_changes_digits(bad):
    value = QueryIntent(operation='recall', fact_time=bad)
    with pytest.raises(OutputRejected, match='query_constraint_not_in_question'):
        QueryService._check_intent(value, '2026年5月1日我住哪')


@pytest.mark.parametrize('error', [TimeoutError(), URLError(TimeoutError())])
def test_http_timeouts_have_a_distinct_error_without_retry(error):
    client = _JSONClient(HTTPSettings(base_url='http://localhost:1/v1', model_id='fixture'))
    class Opener:
        def open(self, *args, **kwargs):
            raise error
    client._opener = Opener()
    with pytest.raises(ModelCallError) as caught:
        client.post('/chat/completions', {})
    assert caught.value.code == 'transport_timeout'


def test_timeout_preserves_stage_and_does_not_repay_for_a_retry():
    model = Replies(ModelCallError('transport_timeout', retryable=True, category='TimeoutError'))
    with StateStore() as store:
        draft = QueryService(POLICY, chat=model).draft(store, 'u', DraftInput(question='我住哪里'), model_allowed=True)
    assert draft['error'] == {'category': 'transport', 'code': 'transport_timeout', 'stage': 'query_interpretation'}
    assert draft['model_calls'] == 1
    assert '超时' in draft['failure_message']
