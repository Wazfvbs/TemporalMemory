"""Read-only adapters: provenance, cutoff isolation and truthful stage labels."""
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
from threading import Thread

import pytest

from temporal_memory.workbench.data import WorkbenchArchive, LIVE, GRAPH, before
from temporal_memory.workbench.server import make_server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def archive():
    return WorkbenchArchive(ROOT)


def test_portable_archive_checks_hash_and_source_manifest(archive, tmp_path):
    assert archive.catalog()['approved_count'] == 19
    assert len(archive.catalog()['runs']) == 4
    assert len(archive.catalog()['graphs']) == 16
    assert archive.archive['new_model_calls'] == 0
    for name, artifact in archive.artifacts.items():
        assert artifact['sha256'] == archive.manifest['source_files'][name]
        original = ROOT / name
        if original.is_file():
            assert sha256(original.read_bytes()).hexdigest() == artifact['sha256']
    folder = tmp_path / 'experiments/fixtures/workbench/v1'
    folder.mkdir(parents=True)
    for name in ('archive.json', 'manifest.json'):
        (folder / name).write_bytes((ROOT / 'experiments/fixtures/workbench/v1' / name).read_bytes())
    assert len(WorkbenchArchive(tmp_path).scene('TM-S1-001')['events']) == 4
    with (folder / 'archive.json').open('ab') as stream:
        stream.write(b' ')
    with pytest.raises(ValueError, match='hash mismatch'):
        WorkbenchArchive(tmp_path)


@pytest.mark.parametrize('sid', ['TM-S1-001', 'TM-S2-001', 'TM-S6-001'])
def test_write_nodes_equal_original_artifacts_and_missing_stages_are_not_success(archive, sid):
    scene = archive.scene(sid)
    raw = archive.get(LIVE + sid + '/trace.json')
    for event in scene['events']:
        nodes = {s['id']: s for s in event['stages']}
        assert nodes['assert']['items'] == [a for a in raw['assertions'] if a['episode_id'] == event['episode_id']]
        assert nodes['commit']['items'] == [w for w in raw['writes'] if w['event_id'] == event['id']]
        assert nodes['state']['status'] == nodes['graph']['status'] == 'skipped'
        assert nodes['state']['elapsed_ms'] is None
        assert nodes['source']['elapsed_ms'] is None
        assert event['processing_events'] == [e for e in raw['processing_events'] if e['episode_id'] == event['episode_id']]
    assert 'expected' not in json.dumps(scene, ensure_ascii=False)


def test_failure_and_mock_confirm_are_different(archive):
    failure = archive.scene('TM-S2-001')['events'][-1]
    assert failure['stages'][1]['status'] == 'failed'
    assert failure['stages'][5]['status'] == 'failed'
    mock = archive.scene('state-demo')['events'][-1]
    assert mock['stages'][5]['items'][0]['event']['action'] == 'CONFIRM'
    assert mock['stages'][6]['items'][0]['resolution']['value'] == '上海'
    assert mock['stages'][6]['status'] == 'recorded'
    assert mock['stages'][1]['status'] == 'unrecorded'
    assert mock['elapsed_ms'] is None


@pytest.mark.parametrize('sid', ['TM-S1-001', 'TM-S2-001', 'TM-S6-001'])
def test_query_replay_is_blind_and_cutoff_aware(archive, sid):
    scene = archive.scene(sid)
    for query in scene['query_events']:
        assert all(before(e['recorded_at'], query['recorded_at']) for e in query['visible_sources'])
        stages = {s['id']: s for s in query['stages']}
        for selection in stages['assert']['items']:
            assert before(selection['fact']['recorded_at'], query['recorded_at'])
        assert stages['relations']['status'] == 'unrecorded'
        assert 'expected' not in json.dumps(query)
    review = archive.review(sid)
    for row in review['rows']:
        assert 'expected' in row['query']
        assert all(before(e['recorded_at'], row['query']['known_as_of']) for e in row['visible_sources'])
        assert not any(row['evidence_violations'].values())


def test_review_preserves_references_predictions_and_approval_separately(archive):
    row = archive.review('TM-S1-001')['rows'][1]
    assert row['predictions']['Ours']['value'] == ['Go', 'Python']
    assert row['adjudication']['user_decision'] == 'pass'
    assert row['query'] == archive.archive['reference_only']['TM-S1-001']['checkpoints'][1]['queries'][0]
    assert row['predictions']['Ours'] == archive.get(LIVE + 'Ours.jsonl')[1]


@pytest.mark.parametrize('gid', ['TM-S2-001-Q1', 'TM-S2-001-Q2', 'TM-S2-001-Q3', 'TM-S2-001-Q4', 'TM-S6-001-Q1', 'TM-S6-001-Q2', 'TM-S6-001-Q3', 'TM-S6-001-Q4', 'TM-S6-001-Q5'])
def test_frozen_graph_passes_original_contract_and_path_validation(archive, gid):
    from temporal_memory.contracts.state_graph import StateGraphSnapshot, StateGraphAnswer
    from temporal_memory.reasoning.state_paths import validate_answer
    graph = archive.graph(gid)
    snapshot = StateGraphSnapshot.model_validate_json(json.dumps(graph['snapshot'], ensure_ascii=False))
    answer = StateGraphAnswer.model_validate_json(json.dumps(graph['answer'], ensure_ascii=False))
    validate_answer(snapshot, answer)
    assert graph['snapshot'] == archive.get(GRAPH + gid + '.json')['snapshot']


def test_graph_rejects_future_evidence_and_paths_are_dictionary_lookups(archive):
    name = GRAPH + 'TM-S6-001-Q1.json'
    archive.artifacts = deepcopy(archive.artifacts)
    archive.artifacts[name]['data']['snapshot']['inputs'][0]['source']['recorded_at'] = '2099-01-01T00:00:00Z'
    with pytest.raises(ValueError, match='future evidence'):
        archive.graph('TM-S6-001-Q1')
    with pytest.raises(KeyError):
        archive.graph('../../.env')


def test_local_service_is_read_only_and_legacy_preserved(tmp_path):
    # Server can run from the portable fixture alone, with no ignored runs or DBs.
    source = ROOT / 'experiments/fixtures/workbench/v1'
    target = tmp_path / 'experiments/fixtures/workbench/v1'
    target.mkdir(parents=True)
    for p in source.glob('*.json'):
        (target / p.name).write_bytes(p.read_bytes())
    dist = tmp_path / 'frontend/dist'
    dist.mkdir(parents=True)
    (dist / 'index.html').write_text('<title>test</title>')
    server = make_server(tmp_path, 0)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        def get(path, method='GET', headers=None):
            connection = HTTPConnection('127.0.0.1', server.server_port)
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            result = response.status, response.read(), dict(response.getheaders())
            connection.close()
            return result
        assert get('/')[0] == 200
        assert get('/api/workbench/catalog')[0] == 200
        assert get('/api/workbench/scene?id=TM-S6-001')[0] == 200
        assert get('/api/workbench/scene?id=a&id=b')[0] == 400
        assert get('/api/workbench/graph?id=../../.env')[0] == 400
        assert get('/api/workbench/catalog', headers={'Origin': 'https://foreign.invalid'})[0] == 403
        assert get('/api/workbench/catalog', headers={'Host': 'foreign.invalid'})[0] == 403
        assert get('/api/workbench/catalog', method='POST')[0] == 405
        assert get('/%2e%2e/%2e%2e/.env')[0] == 404
        status, raw, headers = get('/legacy')
        assert status == 200 and b'approval.js' in raw
        assert "frame-ancestors 'none'" in headers['Content-Security-Policy']
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()
