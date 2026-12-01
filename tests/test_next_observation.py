"""Observer boundaries must expose failures without changing business behavior."""
from datetime import datetime, timezone
import json

from fastapi.testclient import TestClient
import pytest

from temporal_memory_next.adapters.observation import ObservationRecorder
from temporal_memory_next.api import create_app
from temporal_memory_next.semantic.mock import MockSemanticAdapter


def write(client, text="我喜欢 Python", key="first"):
    return client.post('/api/rebuild/sessions/s/messages', json={"text": text}, headers={"Idempotency-Key":key})


def test_trace_has_real_inputs_outputs_nested_commit_and_idempotency(tmp_path):
    recorder=ObservationRecorder(tmp_path/'trace')
    with TestClient(create_app(tmp_path/'db.sqlite3', observer=recorder)) as client:
        result=write(client).json()
        run_id=result['run_id']
        trace=client.get(f'/api/rebuild/runs/{run_id}/observations').json()
        rows=trace['spans']
        assert len({r['trace_id'] for r in rows})==1
        by_name={r['name']:r for r in rows}
        assert by_name['I.commit']['parent_span_id']==by_name['M.apply_change']['span_id']
        assert by_name['S.extract']['status']=='completed'
        value=client.get(f"/api/rebuild/runs/{run_id}/artifacts/{by_name['S.extract']['output_ref']}").json()
        assert value['proposals'][0]['content']['object']=='Python'
        assert write(client).json()['run_id']==run_id
        assert len(recorder.read(run_id)['spans'])==len(rows)
        assert client.get(f'/api/rebuild/runs/{run_id}/artifacts/'+ 'a'*64).status_code==404
        assert client.get('/api/rebuild/runs/missing/observations').status_code==404


def test_failed_extraction_and_successful_source_are_distinct(tmp_path):
    class Broken(MockSemanticAdapter):
        def extract(self, source):
            raise TimeoutError('model_timeout')
    recorder=ObservationRecorder(tmp_path/'trace')
    with TestClient(create_app(tmp_path/'db.sqlite3', observer=recorder, semantic=Broken())) as client:
        response=write(client)
        assert response.status_code==200
        result=response.json()
        assert result['run_state']=='failed' and result['error']['stage']=='semantic'
        rows={r['name']:r for r in recorder.read(result['run_id'])['spans']}
        assert rows['A.write']['status']=='failed'
        assert rows['S.extract']['status']=='failed'
        assert rows['I.save_source']['status']=='completed'
        assert 'I.commit' not in rows
        assert client.get('/api/rebuild/sessions/s/memories').json()['records']==[]


def test_answer_fallback_keeps_inner_failure(tmp_path):
    class BrokenAnswer(MockSemanticAdapter):
        def answer(self, *args, **kwargs):
            raise TimeoutError('model_timeout')
    recorder=ObservationRecorder(tmp_path/'trace')
    with TestClient(create_app(tmp_path/'db.sqlite3', observer=recorder, semantic=BrokenAnswer())) as client:
        write(client)
        response=client.post('/api/rebuild/sessions/s/queries',json={'question':'我喜欢什么编程语言'}).json()
        assert response['result']['answer_mode']=='fallback'
        rows={r['name']:r for r in recorder.read(response['run_id'])['spans']}
        assert rows['A.query']['status']=='completed'
        assert rows['S.answer']['status']=='failed'
        assert rows['A.build_evidence']['status']=='completed'


def test_disabled_observer_has_no_trace_and_same_content(tmp_path):
    results=[]
    for enabled in (False,True):
        with TestClient(create_app(tmp_path/f'{enabled}.sqlite3', observe=enabled)) as client:
            response=write(client).json()
            results.append(response['result']['changes'][0]['proposal']['content'])
            trace=client.get(f"/api/rebuild/runs/{response['run_id']}/observations").json()
            assert bool(trace['spans']) is enabled
    assert results[0]==results[1]


def test_broken_artifact_directory_does_not_break_commit(tmp_path):
    recorder=ObservationRecorder(tmp_path/'trace')
    (recorder.directory/'artifacts').write_text('not a directory')
    with TestClient(create_app(tmp_path/'db.sqlite3', observer=recorder)) as client:
        response=write(client)
        assert response.status_code==200
        assert len(client.get('/api/rebuild/sessions/s/memories').json()['records'])==1


def test_otlp_spans_share_local_ids_and_real_failure(tmp_path):
    pytest.importorskip('opentelemetry.sdk')
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    recorder=ObservationRecorder(tmp_path/'trace')
    exporter=InMemorySpanExporter()
    provider=TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    recorder.provider=provider;recorder.tracer=provider.get_tracer('test')
    with recorder.run('run-test','query',{'question':'何时截止？'}):
        with pytest.raises(ValueError):
            recorder.call('S.interpret',lambda: (_ for _ in ()).throw(ValueError('bad_json')))
    local=recorder.read('run-test')['spans']
    exported=exporter.get_finished_spans()
    assert {s['span_id'] for s in local}=={f'{s.context.span_id:016x}' for s in exported}
    assert len({s['trace_id'] for s in local})==1
    assert next(s for s in exported if s.name=='S.interpret').status.is_ok is False
    recorder.close()


def test_architecture_and_kedro_have_same_module_ids(tmp_path):
    with TestClient(create_app(tmp_path/'db.sqlite3')) as client:
        architecture=client.get('/api/rebuild/diagnostics/architecture').json()
        kedro=client.get('/api/rebuild/diagnostics/kedro').json()
        assert {m['id'] for m in architecture['modules']}=={n['id'] for n in kedro['nodes'] if n['type']=='task'}
        ids={n['id'] for n in kedro['nodes']}
        assert all(e['source'] in ids and e['target'] in ids for e in kedro['edges'])
