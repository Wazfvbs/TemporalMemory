"""Actual response failures and relevance-before-budget regression."""
import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from temporal_memory.api.contracts import DraftInput, now
from temporal_memory.extraction.structured import OutputRejected
from temporal_memory.query.compiler import check_binding, compile_query, QueryScope
from temporal_memory.query.contracts import QueryIntent, QueryBinding, QuerySpec, AnswerOutput, complete_output
from temporal_memory.query.service import QueryService
from temporal_memory.storage.state import StateStore
from test_natural_query import Model, POLICY, add
from test_query_intent import Replies


def test_saved_sparse_outputs_fail_without_rewriting_original_responses():
    saved = json.loads(Path('tests/fixtures/query_live_v2_responses.json').read_text(encoding='utf-8'))
    models = {'query_interpretation': QueryIntent, 'query_binding': QueryBinding, 'query_answer': AnswerOutput}
    rejected = []
    for r in saved['responses']:
        assert hashlib.sha256(r['response'].encode()).hexdigest() == r['trace']['response_sha256']
        try:
            complete_output(models[r['trace']['task']]).model_validate_json(r['response'])
        except ValidationError:
            rejected.append((r['question_id'], r['trace']['task']))
    assert ('Q2', 'query_interpretation') in rejected
    assert ('Q3', 'query_answer') in rejected
    assert ('Q6', 'query_answer') in rejected


def test_complete_wire_contracts_and_local_defaults_are_separate():
    for model in (QueryIntent, QueryBinding, AnswerOutput):
        schema = complete_output(model).model_json_schema()
        assert set(schema['required']) == set(schema['properties'])
    assert QueryIntent(operation='recall').relations == []


def test_relevance_filters_topics_before_budget_without_hiding_counterevidence():
    with StateStore() as store:
        add(store, 'u', 'notes', 'Obsidian', predicate='uses')
        add(store, 'u', 'against', 'Obsidian', predicate='uses', polarity='negated')
        for i in range(6):
            add(store, 'u', str(i), 'other_' + str(i), predicate='uses')
        result = QueryService(POLICY).execute(store, 'u', QuerySpec(kind='recall', predicates=['uses'],
            known_as_of=now()), 'q', retrieval={'items': [], 'incomplete': False,
                'semantic': {'status': 'disabled'}, 'relevant_assertion_ids': ['a_notes']})
        assert result['answer_detail']['status'] == 'conflicting'
        assert set(result['evidence_bundle']['assertion_ids']) == {'a_notes', 'a_against'}
        assert not result['evidence_bundle']['incomplete']


def test_same_relation_different_purpose_has_no_artificial_budget_gap():
    with StateStore() as store:
        for i in range(6):
            add(store, 'u', str(i), 'tool_' + str(i), predicate='uses')
        add(store, 'u', 'notes', 'Obsidian', predicate='uses')
        result = QueryService(POLICY).execute(store, 'u', QuerySpec(kind='recall', predicates=['uses'],
            known_as_of=now()), 'q', retrieval={'items': [], 'incomplete': False,
                'semantic': {'status': 'disabled'}, 'relevant_assertion_ids': ['a_notes']})
        assert result['answer_detail']['status'] == 'supported'
        assert result['evidence_bundle']['assertion_ids'] == ['a_notes']
        assert 'answer_evidence_budget_exceeded' not in result['answer_detail']['gaps']


def test_no_matching_category_yields_no_evidence_without_an_invalid_query():
    plan = QueryIntent(operation='recall', relations=[{'text': '喜欢', 'meaning': 'likes'}],
                       category={'text': '音乐', 'meaning': 'music'})
    model = Replies(plan.model_dump(mode='json'), {'subject': 'user', 'predicates': [],
                    'object_types': [], 'relevant_assertion_ids': []})
    with StateStore() as store:
        add(store, 'u', 'py', 'Python', entity_type='programming_language')
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, 'u', DraftInput(question='我喜欢什么音乐'), model_allowed=True)
        result = service.execute(store, 'u', QuerySpec.model_validate(draft['query']), 'q', retrieval=draft['retrieval'])
        assert result['answer_detail']['status'] == 'insufficient_evidence'
        assert result['answer_detail']['citations'] == []


def test_selection_cannot_invent_or_reach_future_ids():
    intent = QueryIntent(operation='recall')
    options = {'entities': ['user'], 'predicates': {}, 'object_types': [], 'candidates': []}
    with pytest.raises(OutputRejected, match='binding_invalid_evidence_selection'):
        check_binding(QueryBinding(subject='user', relevant_assertion_ids=['future']), intent, options)


def test_answer_receives_final_qualification_and_sources_not_raw_engine_audit():
    with StateStore() as store:
        add(store, 'u', 'py', 'Python')
        model = Model()
        result = QueryService(POLICY, chat=model).execute(store, 'u', QuerySpec(kind='recall',
            known_as_of=now()), 'q', question='我的偏好', answer_mode='model')
        context = model.calls[-1]['evidence']
        assert context['status'] == 'supported'
        assert context['evidence'][0]['source']['source_text']
        assert 'temporal_status' not in json.dumps(context)
        assert 'temporal_status' in json.dumps(result['evidence_bundle'])


def test_selected_unknown_metadata_is_not_rejected_as_a_missing_category():
    i = QueryIntent(operation='recall', relations=[{'text': '用', 'meaning': 'uses'}],
                    category={'text': '笔记', 'meaning': 'note tool'})
    options = {'entities': ['user', 'Obsidian'], 'predicates': {'uses': ''},
               'object_types': [], 'candidates': [{'assertion_id': 'a'}]}
    check_binding(QueryBinding(subject='user', predicates=['uses'], relevant_assertion_ids=['a']), i, options)


def test_semantic_selection_does_not_reapply_raw_modality_or_condition_as_db_filters():
    i = QueryIntent(operation='recall', condition='如果周末有时间', modalities=['future_plan'])
    b = QueryBinding(subject='user', predicates=['training_plan'], relevant_assertion_ids=['a_plan'])
    spec = compile_query(i, b, QueryScope(now()), POLICY)
    assert spec.modalities == [] and spec.condition_filter is None
    with StateStore() as store:
        add(store, 'u', 'plan', '学习', predicate='training_plan', condition='周末有时间', modality='future_plan')
        result = QueryService(POLICY).execute(store, 'u', spec, 'q', retrieval={
            'items': [], 'incomplete': False, 'semantic': {'status': 'disabled'},
            'relevant_assertion_ids': ['a_plan']})
        assert result['answer_detail']['status'] == 'supported'
        assert result['evidence_bundle']['qualifications'][0]['condition'] == '周末有时间'


def test_graph_selection_traverses_full_eligible_edges_without_unrelated_direct_path():
    with StateStore() as store:
        add(store, 'u', 'likes', 'Go', predicate='likes', modality='current_fact')
        add(store, 'u', 'member', '项目', predicate='participates_in', modality='current_fact')
        add(store, 'u', 'uses', 'Go', subject='项目', predicate='uses', modality='current_fact')
        i = QueryIntent(operation='association', target='Go', modalities=['current_fact'])
        b = QueryBinding(subject='user', target='Go', relevant_assertion_ids=['a_member', 'a_uses'])
        spec = compile_query(i, b, QueryScope(now()), POLICY)
        result = QueryService(POLICY).execute(store, 'u', spec, 'q', retrieval={
            'items': [], 'incomplete': False, 'semantic': {'status': 'disabled'},
            'relevant_assertion_ids': b.relevant_assertion_ids})
        assert set(result['evidence_bundle']['assertion_ids']) == {'a_member', 'a_uses'}
        assert len(result['evidence_bundle']['paths'][0]['steps']) == 2


def test_wire_selection_requires_list_even_if_model_says_no_matches():
    with pytest.raises(ValidationError):
        complete_output(QueryBinding, ('relevant_assertion_ids',)).model_validate_json(
            QueryBinding(subject='user', clarification='no matches').model_dump_json())


def test_selecting_duplicate_source_keeps_its_shared_memory_topic():
    with StateStore() as store:
        add(store, 'u', 'first', 'Python')
        add(store, 'u', 'second', 'Python')
        result = QueryService(POLICY).execute(store, 'u', QuerySpec(kind='recall', known_as_of=now()), 'q',
            retrieval={'items': [], 'incomplete': False, 'semantic': {'status': 'disabled'},
                       'relevant_assertion_ids': ['a_second']})
        assert result['answer_detail']['status'] == 'supported'
        assert len(result['answer_detail']['citations']) == 1


def test_scoped_graph_still_validates_full_source_projection(monkeypatch):
    def reject(snapshot):
        raise ValueError('invalid source projection')
    monkeypatch.setattr('temporal_memory.graph.state.validate_snapshot', reject)
    with StateStore() as store:
        add(store, 'u', 'a', 'Python', modality='current_fact')
        with pytest.raises(ValueError, match='invalid source projection'):
            QueryService(POLICY).execute(store, 'u', QuerySpec(kind='graph', target='Python', known_as_of=now()), 'q',
                retrieval={'items': [], 'incomplete': False, 'semantic': {'status': 'disabled'},
                           'relevant_assertion_ids': ['a_a']})


def test_planned_single_value_is_not_routed_to_current_state():
    with StateStore() as store:
        add(store, 'u', 'current', '杭州', predicate='primary_residence', modality='current_fact')
        add(store, 'u', 'plan', '上海', predicate='primary_residence', modality='future_plan')
        intent = QueryIntent(operation='recall', modalities=['future_plan'])
        binding = QueryBinding(subject='user', predicates=['primary_residence'], relevant_assertion_ids=['a_plan'])
        spec = compile_query(intent, binding, QueryScope(now()), POLICY)
        assert spec.kind == 'recall'
        result = QueryService(POLICY).execute(store, 'u', spec, 'q', retrieval={
            'items': [], 'incomplete': False, 'semantic': {'status': 'disabled'},
            'relevant_assertion_ids': ['a_plan']})
        assert result['answer_detail']['citations'] == ['a_plan']
        assert result['evidence_bundle']['qualifications'][0]['modality'] == 'future_plan'
