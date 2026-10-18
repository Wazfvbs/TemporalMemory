import copy
from datetime import datetime, date, timezone
import json
from pathlib import Path

import pytest

from temporal_memory.contracts import MemoryFact
from temporal_memory.evaluation.data import ArchiveDataset
from temporal_memory.evaluation.experiment import EvidenceRecord, VARIANTS, compose, run_scenario
from temporal_memory.evaluation.inputs import ModelQuery, requests_from_scenario
from temporal_memory.evaluation.pilot import PilotConfig, run_pilot
from temporal_memory.evaluation.protocol import parse_query
from temporal_memory.evaluation.state_scoring import audit_retrieval, native_actions, protected_states
from temporal_memory.evaluation.telemetry import CallLedger, CachedChat, CachedEmbedding, FixtureEmbedding
from temporal_memory.providers.base import ModelCallError
from temporal_memory.providers.config import load_settings
from temporal_memory.providers.http import HTTPChatBackend, HTTPEmbeddingBackend, HTTPSettings
from temporal_memory.providers.mock import MockChatBackend
from temporal_memory.storage import SQLiteStore

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'data/TemporalMemory-Eval-v0.1.0.zip'


@pytest.fixture
def configuration():
    return load_settings(ROOT / 'configs/phase5.runtime.json')


@pytest.fixture
def manual():
    return json.loads((ROOT / 'experiments/annotations/dev_inputs_v1.json').read_text(encoding='utf-8'))['events']


@pytest.fixture
def rows():
    return {r['scenario_id']: r for r in ArchiveDataset(ARCHIVE).rows('blind', 'dev')}


def query(question='参与的“项目甲”办公室在哪座城市？', query_type='GRAPH_MULTI_HOP', valid_at=None):
    return ModelQuery(question=question, query_type=query_type, valid_at=valid_at,
                      known_as_of=datetime(2026,10,1,tzinfo=timezone.utc), available_evidence=())


def fact(identifier, subject, predicate, value, start, end, condition=None):
    return MemoryFact(fact_id=identifier, subject=subject, predicate=predicate, object=value,
        modality='current_fact', condition=condition, valid_from=start, valid_to=end,
        recorded_at=datetime(2026,1,1,tzinfo=timezone.utc), status='current', source_episode_id='ev-one')


def test_query_parser_is_bounded_and_never_repairs_placeholder_from_context():
    assert parse_query(query()).intermediate == '项目甲'
    assert parse_query(query('“{pr}”的截止日期？')).operation == 'unsupported'
    assert parse_query(query('变更日期在哪段时间？', 'TIME_INTERVAL')).operation == 'unsupported'
    assert parse_query(query('当前主要办公城市？','CURRENT_STATE')).predicate == 'primary_office_city'


def test_ablation_changes_only_path_date_checks_and_keeps_conditions():
    q = query()
    spec = parse_query(q)
    a = fact('a','user','participates_in','项目甲',date(2026,1,1),date(2026,1,31))
    b = fact('b','项目甲','office_city','上海',date(2026,2,1),date(2026,2,28))
    records = (EvidenceRecord(a,('ev-one',),1),EvidenceRecord(b,('ev-one',),1))
    assert compose(q,spec,records,'Ours')[0] == 'UNKNOWN'
    ablated = compose(q,spec,records,'Ours_no_path_time')
    assert ablated[:2] == ('SCALAR','上海') and ablated[3][0]['temporal_state'] == 'invalid'
    gated = records[:1] + (EvidenceRecord(b.model_copy(update={'condition':'审批通过'}),('ev-one',),1),)
    assert compose(q,spec,gated,'Ours_no_path_time')[0] == 'UNKNOWN'
    disconnected = records[:1] + (EvidenceRecord(b.model_copy(update={'subject':'别的项目'}),('ev-one',),1),)
    assert compose(q,spec,disconnected,'Ours_no_path_time')[0] == 'UNKNOWN'


def test_unknown_end_does_not_become_date_valid_in_answer_composition():
    q=query('2026-05-10的主要办公城市？','HISTORICAL_STATE',date(2026,5,10))
    f=fact('a','user','primary_office_city','上海',date(2026,5,10),None)
    assert compose(q,parse_query(q),(EvidenceRecord(f,('ev-one',),1),),'B2')[0] == 'UNKNOWN'


def test_stateful_versions_and_known_time_do_not_replay_future_evidence(rows,manual,configuration,tmp_path):
    result=run_scenario(rows['TM-S3-001'],configuration,FixtureEmbedding(),output=tmp_path/'s3',ledger=CallLedger(),fixture=manual)
    assert [w['outcome']['event']['action'] for w in result['writes']] == ['ADD','MERGE','CONFIRM','ADD']
    for variant in VARIANTS:
        old = next(p for p in result['predictions'][variant] if p.query_id.endswith('Q4'))
        assert old.value==2023
        assert not any(e.endswith('E3') or e.endswith('E4') for e in old.evidence_event_ids)
    for cp in result['states']:
        assert len(set(cp['write_state_sha256'].values()))==1
    current = result['states'][-1]['versioned']
    assert any(f['object']=='2023' for f in current['facts'])
    assert all(f['object']!='2024' for f in current['facts'])


def test_multihop_intermediate_facts_count_toward_budget(rows,manual,configuration,tmp_path):
    result=run_scenario(rows['TM-S1-001'],configuration,FixtureEmbedding(),output=tmp_path/'s1',ledger=CallLedger(),fixture=manual,fact_budget=1)
    for variant in VARIANTS:
        answer=next(p for p in result['predictions'][variant] if p.query_id.endswith('Q4'))
        assert answer.answer_kind=='UNKNOWN'
        assert all(t.get('budget',{}).get('selected_fact_count',0)<=1 for t in result['retrieval'][variant])


def test_original_append_store_is_not_credited_with_versioned_state_updates(rows,manual,configuration,tmp_path):
    result=run_scenario(rows['TM-S2-001'],configuration,FixtureEmbedding(),output=tmp_path/'s2',ledger=CallLedger(),fixture=manual)
    annotations=json.loads((ROOT/'experiments/annotations/dev_state_units_v1.json').read_text(encoding='utf-8'))
    annotations['units']=[u for u in annotations['units'] if u['scenario_id']=='TM-S2-001']
    baseline=protected_states([result],annotations,'B0')
    versioned=protected_states([result],annotations,'B2')
    assert baseline['actual_wrong_overwrite_provisional']['numerator']==0
    assert baseline['snapshot_correctness_provisional']['value']<1
    assert versioned['snapshot_correctness_provisional']['value']==1
    damaged=copy.deepcopy(result)
    old=next(f for f in damaged['states'][1]['versioned']['facts'] if f['object']=='北京')
    old['valid_to']='2026-03-01'
    assert protected_states([damaged],annotations,'B2')['actual_wrong_overwrite_provisional']['numerator']>=1


def test_native_action_labels_are_not_dataset_event_renames(rows,manual,configuration,tmp_path):
    result=run_scenario(rows['TM-S1-001'],configuration,FixtureEmbedding(),output=tmp_path/'s1',ledger=CallLedger(),fixture=manual)
    annotation=json.loads((ROOT/'experiments/annotations/dev_native_units_v1.json').read_text(encoding='utf-8'))
    annotation['units']=[u for u in annotation['units'] if u['event_id'].startswith('TM-S1-001')]
    scored=native_actions([result],annotation)
    assert scored['annotated_units']==6
    assert scored['extra_unmatched_candidates']==0
    assert all(r['expected']==r['predicted'] for r in scored['details'])
    assert scored['formal_macro_f1'] is None


class FakeTransport:
    def __init__(self, responses):
        self.responses=iter(responses)
    def post(self,path,payload):
        result=next(self.responses)
        if isinstance(result,Exception):
            raise result
        return result


def test_metering_records_embedding_usage_cache_and_budget_without_secrets(tmp_path):
    settings=HTTPSettings(base_url='https://fixture.invalid/v1',model_id='fixture-model')
    backend=HTTPEmbeddingBackend(settings)
    backend._client=FakeTransport([{'model':'fixture-model','data':[{'index':0,'embedding':[1.0,0.0]}],
                                   'usage':{'prompt_tokens':7,'total_tokens':7}}])
    ledger=CallLedger(max_calls=1,journal=tmp_path/'calls.jsonl')
    wrapped=CachedEmbedding(backend,ledger)
    assert wrapped.embed(['sample','sample'])==((1.0,0.0),(1.0,0.0))
    assert wrapped.embed(['sample'])==((1.0,0.0),)
    assert len(ledger.calls)==1 and ledger.calls[0].total_tokens==7
    with pytest.raises(ModelCallError,match='pilot_budget_exhausted'):
        wrapped.embed(['different'])
    assert len(ledger.calls)==1
    assert 'sample' not in (tmp_path/'calls.jsonl').read_text()


def test_http_success_with_invalid_envelope_is_parse_error_and_not_confirm(tmp_path):
    backend=HTTPChatBackend(HTTPSettings(base_url='https://fixture.invalid/v1',model_id='fixture'))
    backend._client=FakeTransport([{'model':'other','usage':{'prompt_tokens':10,'completion_tokens':2,'total_tokens':12}}])
    ledger=CallLedger(journal=tmp_path/'calls.jsonl')
    wrapped=CachedChat(backend,ledger)
    with pytest.raises(ModelCallError,match='served_model_mismatch'):
        wrapped.generate([{'role':'user','content':'data'}],{})
    assert ledger.calls[0].status=='parse_error'
    assert ledger.calls[0].prompt_tokens==10


@pytest.mark.parametrize('change',[{'split':'test'},{'scenario_ids':['x']*11},{'max_actual_calls':201},{'max_api_failures':9}])
def test_live_pilot_cannot_expand_to_full_paid_batch(change):
    raw=json.loads((ROOT/'configs/phase5.pilot.json').read_text())|change
    with pytest.raises(ValueError):
        PilotConfig.model_validate_json(json.dumps(raw))


def test_pilot_runner_reads_only_blind_source_members(monkeypatch,tmp_path):
    original=ArchiveDataset.read
    accessed=[]
    def read(self,name):
        accessed.append(name)
        assert name.startswith('blind/'), name
        return original(self,name)
    monkeypatch.setattr(ArchiveDataset,'read',read)
    output=tmp_path/'pilot'
    run_pilot(root=ROOT,archive=ARCHIVE,source_lock=ROOT/'experiments/data/source_lock.json',
        pilot_path=ROOT/'configs/phase5.pilot.json',runtime_path=ROOT/'configs/phase5.runtime.json',
        fixture_path=ROOT/'experiments/annotations/dev_inputs_v1.json',output=output,mode='structured')
    assert accessed==['blind/dev.jsonl']
    assert json.loads((output/'run.json').read_text())['actual_calls']==0
    assert not (output/'calls.jsonl').exists()


def test_scorer_independently_rejects_tampered_path_and_budget(rows,manual,configuration,tmp_path):
    row=rows['TM-S1-001']
    result=run_scenario(row,configuration,FixtureEmbedding(),output=tmp_path/'audit',ledger=CallLedger(),fixture=manual)
    case=next(c for c in requests_from_scenario(row) if c.query_id.endswith('Q4'))
    trace=next(t for t in result['retrieval']['Ours'] if t['query_id']==case.query_id)
    with SQLiteStore(tmp_path/'audit/versioned.sqlite3',read_only=True) as store:
        audited=audit_retrieval(trace,case,store,fact_budget=3,context_chars=8000)
        assert audited[0]['temporal_state']=='uncertain'
        altered=copy.deepcopy(trace)
        altered['paths'][0]['directions']=['reverse','forward']
        with pytest.raises(ValueError,match='direction'):
            audit_retrieval(altered,case,store,fact_budget=3,context_chars=8000)
        altered=copy.deepcopy(trace)
        altered['selected'][0]['fact']['object']='fabricated'
        with pytest.raises(ValueError,match='persisted'):
            audit_retrieval(altered,case,store,fact_budget=3,context_chars=8000)
        with pytest.raises(ValueError,match='budget'):
            audit_retrieval(trace,case,store,fact_budget=1,context_chars=8000)


def first_event_only(row):
    row=copy.deepcopy(row)
    row['events']=row['events'][:1]
    row['checkpoints']=row['checkpoints'][:1]
    return row


def test_real_pipeline_boundary_receives_opaque_blind_context_only(rows,manual,configuration,tmp_path):
    row=first_event_only(rows['TM-S1-001'])
    memory=manual['TM-S1-001-E1']['memories'][0]['memory']
    chat=MockChatBackend([json.dumps({'memories':[memory]}),json.dumps({'intent':'assert','retain':True,'uncertain':False,
        'target_fact_id':None,'evidence_text':None,'relations':[]})])
    result=run_scenario(row,configuration,FixtureEmbedding(),output=tmp_path/'boundary',ledger=CallLedger(),chat=chat)
    assert result['predictions']['B2'][0].value==['Python']
    serialized=json.dumps(chat.calls)
    assert not any(token in serialized for token in ('TM-S','expected','gold_decisions','claim_annotations','category'))
    assert 'ev_' in serialized and 'actor_' in serialized


@pytest.mark.parametrize('response,expected_status',[(ModelCallError('transport_error'),'api_error'),('{broken-json','parse_error')])
def test_model_failure_is_not_semantic_confirm_or_unknown(rows,configuration,tmp_path,response,expected_status):
    row=first_event_only(rows['TM-S1-001'])
    chat=MockChatBackend([response,response])
    result=run_scenario(row,configuration,FixtureEmbedding(),output=tmp_path/expected_status,ledger=CallLedger(),chat=chat)
    assert all(result['predictions'][v][0].status==expected_status for v in VARIANTS)
    assert result['states'][0]['versioned']['facts']==[]
    assert not any('outcome' in w for w in result['writes'])


def test_future_blind_mutation_cannot_change_earlier_checkpoint_predictions(rows,manual,configuration,tmp_path):
    row=rows['TM-S1-001']
    first=run_scenario(row,configuration,FixtureEmbedding(),output=tmp_path/'first',ledger=CallLedger(),fixture=manual)
    changed=copy.deepcopy(row)
    changed['events'][-1]['text']='Future evidence has been changed and cannot ground the configured extraction.'
    second=run_scenario(changed,configuration,FixtureEmbedding(),output=tmp_path/'second',ledger=CallLedger(),fixture=manual)
    for variant in VARIANTS:
        for a,b in zip(first['predictions'][variant][:3],second['predictions'][variant][:3]):
            assert a.model_dump(exclude={'elapsed_ms'})==b.model_dump(exclude={'elapsed_ms'})


def test_live_mode_does_not_read_manual_fixture_or_oracle(monkeypatch,tmp_path):
    import temporal_memory.evaluation.pilot as pilot_module
    class StopBeforeNetwork(Exception):
        pass
    original=ArchiveDataset.read
    def read(self,name):
        assert name=='blind/dev.jsonl'
        return original(self,name)
    def stop(config):
        raise StopBeforeNetwork
    monkeypatch.setattr(ArchiveDataset,'read',read)
    monkeypatch.setattr(pilot_module,'build_backends',stop)
    env=tmp_path/'fixture.env'
    env.write_text('TEMPORAL_MEMORY_QWEN_MODEL=fixture\nTEMPORAL_MEMORY_BGE_MODEL=fixture\n')
    output=tmp_path/'live-input-check'
    with pytest.raises(StopBeforeNetwork):
        run_pilot(root=ROOT,archive=ARCHIVE,source_lock=ROOT/'experiments/data/source_lock.json',
            pilot_path=ROOT/'configs/phase5.pilot.json',runtime_path=ROOT/'configs/phase5.runtime.json',
            fixture_path=tmp_path/'DOES-NOT-EXIST.json',output=output,mode='live',env_file=env)
    frozen=json.loads((output/'configuration.json').read_text(encoding='utf-8'))
    assert frozen['runtime']['chat']['model_id']=='fixture'
    assert 'manual_input_sha256' not in frozen
    assert not (output/'calls.jsonl').exists()
