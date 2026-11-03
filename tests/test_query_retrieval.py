"""Hybrid candidates stay separate from eligibility and answer evidence."""
import json
from datetime import timedelta

from fastapi.testclient import TestClient

from temporal_memory.api.app import create_app
from temporal_memory.api.contracts import DraftInput, now
from temporal_memory.contracts.inference import ModelInfo
from temporal_memory.providers.base import ChatReply, ModelCallError
from temporal_memory.query.catalog import visible_records
from temporal_memory.query.contracts import QueryIntent, QuerySpec
from temporal_memory.query.service import QueryService
from temporal_memory.retrieval.query import QueryCandidateRetriever
from temporal_memory.storage.state import StateStore
from test_natural_query import Model, POLICY, add, fixture_response
from test_online_api import complete, session


class Embedding:
    info = ModelInfo(provider='fixture', model_id='query-embedding', is_mock=True)

    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def embed(self, texts):
        self.calls.append(list(texts))
        if self.error:
            raise self.error
        return [[1.0, 0.0] if i == 0 or 'enjoys' in text else [0.0, 1.0]
                for i, text in enumerate(texts)]


def intent():
    return QueryIntent(operation='recall', relations=[{'text': '喜欢', 'meaning': 'likes'}])


def test_semantic_candidates_can_add_an_open_relation_without_discarding_exact_hits():
    with StateStore() as store:
        exact = add(store, 'u', 'exact', 'Python')
        semantic = add(store, 'u', 'semantic', 'Go', predicate='enjoys')
        add(store, 'u', 'other', 'camera', subject='another_user', predicate='owns')
        embedding = Embedding()
        r = QueryCandidateRetriever(embedding).retrieve('喜欢什么', intent(), visible_records(store, 'u', now()))
        by_id = {i['assertion_id']: i for i in r['items']}
        assert 'attribute' in by_id[exact.assertion_id]['channels']
        assert 'semantic' in by_id[semantic.assertion_id]['channels']
        assert 'a_other' not in by_id
        assert len(embedding.calls) == 1
        assert r['semantic']['document_count'] == 2


def test_future_sources_never_reach_embeddings(monkeypatch):
    cutoff = now() - timedelta(seconds=10)
    monkeypatch.setattr('test_natural_query.now', lambda: cutoff)
    with StateStore() as store:
        add(store, 'u', 'old', 'Python')
        monkeypatch.setattr('test_natural_query.now', lambda: cutoff + timedelta(seconds=2))
        add(store, 'u', 'late', 'secret_after_cutoff')
        embedding = Embedding()
        QueryCandidateRetriever(embedding).retrieve('喜欢什么', intent(), visible_records(store, 'u', cutoff))
        assert 'secret_after_cutoff' not in json.dumps(embedding.calls)


def test_candidate_and_embedding_caps_are_explicit_and_independent_of_answer_budget():
    with StateStore() as store:
        for i in range(6):
            add(store, 'u', str(i), str(i))
        embedding = Embedding()
        r = QueryCandidateRetriever(embedding, limit=4, dense_limit=2).retrieve(
            '喜欢什么', intent(), visible_records(store, 'u', now()))
        assert len(r['items']) == 4
        assert len(embedding.calls[0]) == 3  # query plus two documents
        assert r['incomplete']
        assert QuerySpec(kind='recall', known_as_of=now()).assertion_budget == 3


def test_embedding_failure_keeps_local_candidates_and_reports_degradation():
    with StateStore() as store:
        add(store, 'u', 'py', 'Python')
        model = Model({'operation': 'recall', 'relations': [{'text': '喜欢', 'meaning': 'likes'}]})
        embedding = Embedding(ModelCallError('http_503', retryable=True))
        service = QueryService(POLICY, chat=model, embedding=embedding)
        draft = service.draft(store, 'u', DraftInput(question='我喜欢什么'), model_allowed=True)
        r = service.execute(store, 'u', QuerySpec.model_validate(draft['query']), 'q',
                            retrieval=draft['retrieval'])
        assert 'Python' in r['answer']
        assert r['answer_detail']['status'] == 'partial'
        assert 'candidate_search_incomplete' in r['answer_detail']['gaps']
        assert 'answer_evidence_budget_exceeded' not in r['answer_detail']['gaps']
        assert r['retrieval']['semantic']['error'] == 'http_503'
        assert len(embedding.calls) == 1


def test_ranking_cannot_hide_opposing_evidence_or_relax_history():
    with StateStore() as store:
        add(store, 'u', 'positive', 'Python')
        add(store, 'u', 'negative', 'Python', polarity='negated')
        r = QueryService(POLICY).execute(store, 'u', QuerySpec(kind='recall', predicates=['likes'],
            known_as_of=now()), 'q', retrieval={'items': [{'assertion_id': 'a_positive'}],
            'incomplete': False, 'semantic': {'status': 'completed'}})
        assert r['answer_detail']['status'] == 'conflicting'
        assert set(r['evidence_bundle']['assertion_ids']) == {'a_positive', 'a_negative'}
        historical = QueryService(POLICY).execute(store, 'u', QuerySpec(kind='recall', predicates=['likes'],
            mode='strict_history', valid_on=now().date(), known_as_of=now()), 'h')
        assert historical['answer_detail']['status'] != 'supported'


def test_candidate_order_only_reorders_whole_qualified_proofs():
    with StateStore() as store:
        for i in range(5):
            add(store, 'u', str(i), str(i))
        r = QueryService(POLICY).execute(store, 'u', QuerySpec(kind='recall', predicates=['likes'],
            known_as_of=now()), 'q', retrieval={'items': [{'assertion_id': 'a_4'}],
            'incomplete': False, 'semantic': {'status': 'disabled'}})
        assert 'a_4' in r['evidence_bundle']['assertion_ids']
        assert len(r['evidence_bundle']['assertion_ids']) == 3
        assert r['answer_detail']['status'] == 'partial'


class SemanticModel(Model):
    def generate(self, messages, schema):
        if schema['title'] == 'QueryBinding':
            self.calls.append(json.loads(messages[1]['content']))
            return ChatReply(fixture_response({'subject': 'user', 'predicates': ['likes', 'enjoys'],
                                         'object_types': ['programming_language']}, schema, self.calls[-1]))
        return super().generate(messages, schema)


def test_api_meters_retrieval_and_binds_semantic_candidates_before_answering(tmp_path):
    model, embedding = SemanticModel(), Embedding()
    with TestClient(create_app(data_dir=tmp_path, allow_live=True,
                              backend_factory=lambda _: (model, embedding))) as client:
        sid = session(client, 'live')
        with StateStore(tmp_path / (sid + '.sqlite3')) as store:
            add(store, sid, 'exact', 'Python', entity_type='programming_language')
            add(store, sid, 'semantic', 'Go', predicate='enjoys', entity_type='programming_language')
            add(store, sid, 'noise', '相机', predicate='owns', entity_type='tool')
        response = client.post(f'/api/sessions/{sid}/questions', json={
            'idempotency_key': 'hybrid', 'question': '我喜欢哪些编程语言', 'known_as_of': now().isoformat()})
        run = complete(client, response.json()['run_id'])
        assert run['status'] == 'succeeded', run
        result = run['result']
        assert set(result['answer_detail']['citations']) == {'a_exact', 'a_semantic'}
        assert result['usage']['embedding_calls'] == 1
        assert result['usage']['chat_calls'] == 3
        assert result['usage']['real_api_calls'] == 0
        assert result['answer_model_used']
        assert model.calls[0]['question'] == '我喜欢哪些编程语言'
        assert set(model.calls[0]) == {'question', 'reference_at'}
        assert any(e['stage'] == 'retrieval' and 'query_retrieval' in e['artifact'] for e in run['events'])
        assert client.post(f'/api/sessions/{sid}/questions', json=run['request']).json()['run_id'] == run['id']
        assert len(embedding.calls) == 1
