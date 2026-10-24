"""Freeze a portable, additive workbench fixture from existing records only."""
from hashlib import sha256
import json
from pathlib import Path
import argparse

from temporal_memory.review.data import ReviewRepository

ROOT = Path(__file__).resolve().parents[1]


def export(root, target):
    repository = ReviewRepository(root)
    artifacts = {}

    def capture(relative):
        raw = (root / relative).read_bytes()
        # Preserve dict insertion order: raw assertion hashes depend on it.
        value = [json.loads(line) for line in raw.decode('utf-8').splitlines() if line] if relative.endswith('.jsonl') else json.loads(raw)
        artifacts[relative] = {"sha256": sha256(raw).hexdigest(), "data": value}
        return value

    live = 'runs/phase5-layered-live-v1/'
    scenes = capture(live + 'blind-inputs.json')
    for scene in scenes:
        capture(live + scene['scenario_id'] + '/trace.json')
    for variant in ('B0', 'B2', 'Ours', 'Ours_no_path_time'):
        capture(live + variant + '.jsonl')
    report = capture('experiments/reports/phase5_temporal_graph_stage3_v2.json')
    for name, digest in report['artifact_sha256'].items():
        path = 'runs/temporal-graph-stage3-release/' + name
        capture(path)
        if artifacts[path]['sha256'] != digest:
            raise ValueError('graph archive hash mismatch: ' + name)
    capture('experiments/reports/phase5_temporal_state_stage2_mock_v1.json')
    capture('data/samples/state_v1.json')
    capture('experiments/annotations/dev_adjudication_v1.json')
    capture('experiments/data/source_lock.json')
    payload = {
        'version': 'workbench-archive-v1', 'new_model_calls': 0,
        'artifacts': artifacts,
        'reference_only': {s['scenario_id']: repository.rows[s['scenario_id']] for s in scenes},
        'approval': repository.ratification(),
        'notice': 'Saved dev diagnostics. References are review-only and never query inputs.',
    }
    target.mkdir(parents=True, exist_ok=False)
    raw = (json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    (target / 'archive.json').write_bytes(raw)
    (target / 'manifest.json').write_text(json.dumps({
        'version': 'workbench-manifest-v1', 'archive_sha256': sha256(raw).hexdigest(),
        'source_files': {k: v['sha256'] for k, v in artifacts.items()},
        'archive_bytes': len(raw), 'new_model_calls': 0,
    }, indent=2) + '\n', encoding='utf-8')
    print(f'Frozen {len(artifacts)} artifacts, {len(raw)} bytes, no model calls.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', default='experiments/fixtures/workbench/v1')
    args = parser.parse_args()
    export(ROOT, ROOT / args.output)
