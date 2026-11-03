"""Intent/compiler acceptance using real failure fixtures and offline models."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from temporal_memory.api.contracts import DraftInput, QuestionInput, now
from temporal_memory.extraction.structured import StructuredOutputError, OutputRejected
from temporal_memory.providers.base import ChatReply, ModelCallError
from temporal_memory.query.catalog import binding_options, read_policy, visible_records
from temporal_memory.query.compiler import (QueryClarification, QueryScope, check_binding, compile_query,
                                           local_binding, resolve_scope)
from temporal_memory.query.contracts import QueryBinding, QueryIntent, QuerySpec
from temporal_memory.query.service import QueryService
from temporal_memory.storage.state import StateStore
from test_natural_query import Model, POLICY, add, fixture_response


def intent(relation="喜欢", meaning="likes", **fields):
    return QueryIntent(operation="recall", relations=[{"text": relation, "meaning": meaning}], **fields)


def options(store, cutoff=None):
    records = visible_records(store, "u", cutoff or now())
    policy = read_policy(POLICY, records)
    return binding_options(records, policy)


class Replies(Model):
    def __init__(self, *replies):
        super().__init__()
        self.replies = iter(replies)
        self.messages = []

    def generate(self, messages, schema):
        try:
            value = next(self.replies)
        except StopIteration:
            if schema['title'] == 'QueryBinding':
                return super().generate(messages, schema)
            raise
        self.calls.append(json.loads(messages[1]["content"]))
        self.messages.append(messages)
        if isinstance(value, Exception):
            raise value
        return ChatReply(value if isinstance(value, str) else fixture_response(value, schema, self.calls[-1]))


@pytest.mark.parametrize("index", [0, 1])
def test_real_invalid_plan_is_preserved_and_corrected_once(index):
    saved = json.loads(Path('tests/fixtures/query_plan_v3_failures.json').read_text(encoding='utf-8'))['runs'][index]
    raw = saved['response']
    assert hashlib.sha256(raw.encode()).hexdigest() == saved['trace']['response_sha256']
    # The old response is not silently stripped/coerced into the new contract.
    with pytest.raises(ValidationError):
        QueryIntent.model_validate_json(raw)
    corrected = intent(category={"text": "编程语言", "meaning": "programming_language"})
    model = Replies(raw, corrected.model_dump(mode='json'))
    traces = []
    with StateStore() as store:
        add(store, 'u', 'py', 'Python', entity_type='programming_language')
        draft = QueryService(POLICY, chat=model, observer=lambda *e: traces.append(e)).draft(
            store, 'u', DraftInput(question=saved['question']), model_allowed=True)
    assert draft['query']['valid_on'] is None
    assert draft['query']['target'] is None
    assert draft['binding']['object_types'] == ['programming_language']
    assert draft['retrieval']['relevant_assertion_ids'] == ['a_py']
    assert draft['model_calls'] == 3
    assert traces[0][1] == raw
    assert [a['status'] for a in draft['attempts']] == ['schema_validation_failed', 'valid', 'valid']
    assert model.messages[1][2] == {'role': 'assistant', 'content': raw}


def test_interpreter_sees_only_question_even_with_polluted_memory():
    with StateStore() as store:
        add(store, 'u', 'bad', '编程语言', predicate='likes_language')
        add(store, 'u', 'py', 'Python', predicate='likes_language')
        model = Model()
        draft = QueryService(POLICY, chat=model).draft(store, 'u', DraftInput(
            question='我喜欢哪些编程语言'), model_allowed=True)
        assert model.calls[0] == {'question': '我喜欢哪些编程语言', 'reference_at': draft['reference_at']}
        assert draft['query']['target'] is None
        assert set(draft['query']['predicates']) == {'likes', 'likes_language'}


def test_unquoted_date_is_not_accepted_and_one_correction_is_bounded():
    wrong = intent(fact_time='2026-10-27').model_dump(mode='json')
    with StateStore() as store:
        model = Replies(wrong, wrong)
        draft = QueryService(POLICY, chat=model).draft(store, 'u', DraftInput(
            question='我喜欢什么'), model_allowed=True)
    assert draft['status'] == 'failed' and draft['query'] is None
    assert draft['model_calls'] == 2
    assert all(a['status'] == 'query_constraint_not_in_question' for a in draft['attempts'])
    assert all(a['validation_field'] == 'fact_time' for a in draft['attempts'])


@pytest.mark.parametrize('error', [ModelCallError('http_503', retryable=True),
                                  ModelCallError('incomplete_completion', retryable=True)])
def test_transport_and_truncation_do_not_enter_semantic_correction(error):
    with pytest.raises(StructuredOutputError):
        model = Replies(error)
        QueryService(POLICY, chat=model)._interpret_model('我喜欢什么')
    assert len(model.calls) == 1


@pytest.mark.parametrize('phrase', ['上周', '2025年元旦', '去年五月'])
def test_unresolved_or_interval_date_requires_clarification(phrase):
    with pytest.raises(QueryClarification, match='具体哪一天'):
        resolve_scope(intent(fact_time=phrase), known_as_of=now(), reference_at=now())


def test_relative_fact_time_uses_question_clock_not_knowledge_cutoff():
    reference = datetime(2026, 10, 28, 1, tzinfo=timezone(timedelta(hours=8)))
    cutoff = reference - timedelta(days=10)
    scope = resolve_scope(intent(fact_time='昨天'), known_as_of=cutoff, reference_at=reference)
    assert scope.valid_on.isoformat() == '2026-10-27'
    assert scope.known_as_of == cutoff


def test_knowledge_cutoff_is_applied_before_binding_reads_any_memory():
    with StateStore() as store:
        cutoff = now() - timedelta(days=5)
        add(store, 'u', 'late', 'secret_project', predicate='special_relation')
        question = f'截至{cutoff.isoformat()}，我热衷什么？'
        model = Replies(intent('热衷', 'enjoy', knowledge_time=cutoff.isoformat()).model_dump(mode='json'),
                        {'subject': 'user', 'predicates': ['likes', 'likes_language']})
        draft = QueryService(POLICY, chat=model).draft(store, 'u', DraftInput(question=question), model_allowed=True)
        assert draft['query']['known_as_of'] == cutoff.isoformat().replace('+00:00', 'Z')
        assert model.calls[0] == {'question': question, 'reference_at': draft['reference_at']}
        assert 'secret_project' not in json.dumps(model.calls)
        assert 'special_relation' not in json.dumps(model.calls)


def test_binding_can_resolve_open_relation_without_changing_intent():
    with StateStore() as store:
        add(store, 'u', 'owns', '相机', predicate='owns')
        model = Replies(intent('拥有', 'possession').model_dump(mode='json'),
                        {'subject': 'user', 'predicates': ['owns']})
        draft = QueryService(POLICY, chat=model).draft(store, 'u', DraftInput(
            question='我拥有什么'), model_allowed=True)
        assert draft['query']['kind'] == 'recall'
        assert draft['query']['predicates'] == ['owns']
        assert draft['binding_method'] == 'model_selection'


def test_binding_cannot_turn_category_into_named_entity():
    i = intent(category={'text': '编程语言', 'meaning': 'programming_language'})
    opts = {'entities': ['user', '编程语言'], 'predicates': {'likes': ''},
            'object_types': ['programming_language']}
    with pytest.raises(OutputRejected, match='binding_changed_intent'):
        check_binding(QueryBinding(subject='user', target='编程语言', predicates=['likes']), i, opts)


def test_binding_cannot_substitute_a_different_explicit_entity():
    i = QueryIntent(operation='association', target='Python')
    opts = {'entities': ['user', 'Python', 'Go'], 'predicates': {}, 'object_types': []}
    with pytest.raises(OutputRejected, match='binding_changed_entity'):
        check_binding(QueryBinding(subject='user', target='Go'), i, opts)


def test_invalid_model_binding_is_failure_not_user_ambiguity():
    model = Replies(intent('热衷', 'enjoy').model_dump(mode='json'),
                    {'subject': 'user', 'predicates': ['not_in_catalog'], 'relevant_assertion_ids': ['a_py']})
    with StateStore() as store:
        add(store, 'u', 'py', 'Python')
        result = QueryService(POLICY, chat=model).draft(store, 'u', DraftInput(
            question='我热衷什么'), model_allowed=True)
    assert result['status'] == 'failed'
    assert result['attempts'][-1]['status'] == 'binding_outside_vocabulary'


def test_explicit_named_target_is_distinct_from_category():
    i = QueryIntent(operation='association', target='编程语言')
    opts = {'entities': ['user', '编程语言'], 'predicates': {}, 'object_types': []}
    binding = local_binding(i, opts)
    query = compile_query(i, binding, QueryScope(now()), POLICY)
    assert query.kind == 'graph' and query.target == '编程语言'


@pytest.mark.parametrize('name,kind', [('likes_language', 'recall'), ('primary_residence', 'state'), ('owns', 'recall')])
def test_program_selects_engine_from_policy_not_model(name, kind):
    i = intent('关系', name)
    binding = QueryBinding(subject='user', predicates=[name])
    spec = compile_query(i, binding, QueryScope(now()), POLICY)
    assert spec.kind == kind
    assert spec.fact_budget == spec.assertion_budget == 3


def test_conditional_plan_filters_statement_without_claiming_condition_fulfilled():
    with StateStore() as store:
        add(store, 'u', 'sun', '登山', predicate='weekend_activity', modality='future_plan', condition='晴天')
        add(store, 'u', 'rain', '阅读', predicate='weekend_activity', modality='future_plan', condition='雨天')
        model = Model(intent('周末', 'weekend_activity', condition='晴天', modalities=['future_plan']).model_dump(mode='json'))
        service = QueryService(POLICY, chat=model)
        draft = service.draft(store, 'u', DraftInput(question='晴天我周末有什么计划'), model_allowed=True)
        spec = QuerySpec.model_validate(draft['query'])
        assert spec.satisfied_conditions == []
        result = service.execute(store, 'u', spec, 'q', retrieval=draft['retrieval'])
        assert result['evidence_bundle']['assertion_ids'] == ['a_sun']
        assert result['evidence_bundle']['qualifications'][0]['condition'] == '晴天'


def test_ui_date_mismatch_is_clarification_and_never_silently_discarded():
    model = Model(intent('住', 'primary_residence', fact_time='2025-01-01').model_dump(mode='json'))
    with StateStore() as store:
        draft = QueryService(POLICY, chat=model).draft(store, 'u', QuestionInput(
            question='2025-01-01我住哪里', idempotency_key='q', valid_on='2025-01-02'), model_allowed=True)
    assert draft['status'] == 'needs_input'
    assert draft['gaps'] == ['fact_time_conflicts_with_settings']
