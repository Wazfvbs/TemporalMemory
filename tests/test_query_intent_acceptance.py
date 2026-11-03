"""An open interpretation boundary with program-owned execution limits.

Corrected responses below are injected fixtures, not claims about model quality.
"""
import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from temporal_memory.api.contracts import DraftInput, now
from temporal_memory.query.compiler import QueryScope, compile_query, local_binding
from temporal_memory.query.contracts import QueryBinding, QueryIntent, QuerySpec
from temporal_memory.query.service import QueryService
from temporal_memory.storage.state import StateStore
from test_natural_query import Model, POLICY, add
from test_query_intent import Replies


@pytest.mark.parametrize('index', [0, 1, 2])
def test_saved_refusal_requires_reinterpretation_not_a_silent_override(index):
    saved = json.loads(Path('tests/fixtures/query_intent_v1_refusals.json').read_text(encoding='utf-8'))['runs'][index]
    raw = saved['response']
    assert hashlib.sha256(raw.encode()).hexdigest() == saved['trace']['response_sha256']
    with pytest.raises(ValidationError):
        QueryIntent.model_validate_json(raw)
    category = ('语言模型', 'language_model') if index == 0 else ('编程语言', 'programming_language')
    corrected = {'operation': 'recall', 'relations': [{'text': '喜欢', 'meaning': 'likes'}],
                 'category': {'text': category[0], 'meaning': category[1]} if index < 2 else None}
    model = Replies(raw, corrected)
    with StateStore() as store:
        add(store, 'u', 'right', 'Qwen' if index == 0 else 'Python', entity_type=category[1])
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, 'u', DraftInput(question=saved['question']), model_allowed=True)
        assert draft['parser'] == 'question-intent-v3.4'
        assert draft['model_calls'] == 3
        assert [a['status'] for a in draft['attempts']] == ['schema_validation_failed', 'valid', 'valid']
        assert model.messages[1][2]['content'] == raw
        result = service.execute(store, 'u', QuerySpec.model_validate(draft['query']), 'q')
        assert result['evidence_bundle']['assertion_ids'] == ['a_right']


@pytest.mark.parametrize('question,phrase,relation,value,category', [
    ('我喜欢什么语言模型', '喜欢', 'likes', 'Qwen', ('语言模型', 'language_model')),
    ('我希望用什么语言模型', '希望用', 'wants_to_use', 'Qwen', ('语言模型', 'language_model')),
    ('我平时爱玩点什么', '爱玩', 'enjoys_playing', '围棋', None),
    ('之前提过用什么工具来着', '用', 'uses', 'Obsidian', ('工具', 'tool')),
    ('有哪些关于我的记忆', None, None, '徒步', None),
])
def test_natural_intents_reach_retrieval_and_grounded_answer(question, phrase, relation, value, category):
    plan = {'operation': 'recall', 'relations': [{'text': phrase, 'meaning': relation}] if relation else [],
            'category': {'text': category[0], 'meaning': category[1]} if category else None}
    model, events = Model(plan), []
    with StateStore() as store:
        add(store, 'u', 'match', value, predicate=relation or 'likes', entity_type=category[1] if category else None)
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, 'u', DraftInput(question=question), model_allowed=True,
                              emit=lambda *event: events.append(event))
        assert draft['query'] and draft['query']['subject'] == 'user'
        assert draft['query']['valid_on'] is None
        assert any(event[:2] == ('retrieval', 'completed') for event in events)
        result = service.execute(store, 'u', QuerySpec.model_validate(draft['query']), 'q',
                                 question=question, answer_mode='model')
        assert result['answer_model_used']
        assert result['answer_detail']['citations'] == ['a_match']
        assert value in result['answer']


def test_empty_recall_is_not_an_unsupported_question():
    model = Model({'operation': 'recall', 'relations': [{'text': '喜欢', 'meaning': 'likes'}]})
    with StateStore() as store:
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, 'u', DraftInput(question='我喜欢什么'), model_allowed=True)
        result = service.execute(store, 'u', QuerySpec.model_validate(draft['query']), 'q',
                                 question='我喜欢什么', answer_mode='model')
        assert result['answer_detail']['status'] == 'insufficient_evidence'
        assert result['answer_model_used']
        assert result['answer_detail']['citations'] == []


def test_repeated_legacy_refusals_are_model_failure_not_user_unsupported():
    raw = {'operation': 'recall', 'unsupported_reason': 'cannot answer'}
    model = Replies(raw, raw)
    with StateStore() as store:
        draft = QueryService(POLICY, chat=model).draft(store, 'u', DraftInput(question='我的偏好'), model_allowed=True)
    assert draft['status'] == 'failed'
    assert len(model.calls) == 2
    assert draft['gaps'] == ['query_interpretation_failed']


@pytest.mark.parametrize('hops', [1, 2])
def test_explicit_supported_path_depth_is_compiled(hops):
    intent = QueryIntent(operation='association', target='Qwen', path_length={'text': f'{hops}跳', 'hops': hops})
    spec = compile_query(intent, QueryBinding(subject='user', target='Qwen'), QueryScope(now()), POLICY)
    assert spec.kind == 'graph' and spec.max_hops == hops


def test_invented_path_limit_cannot_reject_an_ordinary_question():
    wrong = {'operation': 'association', 'path_length': {'text': '三跳', 'hops': 3}}
    model = Replies(wrong, wrong)
    with StateStore() as store:
        draft = QueryService(POLICY, chat=model).draft(store, 'u', DraftInput(question='我的项目有哪些联系'), model_allowed=True)
    assert draft['status'] == 'failed'
    assert all(a['status'] == 'query_constraint_not_in_question' for a in draft['attempts'])


def test_language_model_category_is_not_programming_language():
    options = {'entities': ['user', 'Qwen', 'Python'], 'predicates': {'likes': ''},
               'object_types': ['language_model', 'programming_language']}
    intent = QueryIntent(operation='recall', relations=[{'text': '喜欢', 'meaning': 'likes'}],
                         category={'text': '语言模型', 'meaning': 'language_model'})
    binding = local_binding(intent, options)
    assert binding.object_types == ['language_model']
    assert binding.target is None
