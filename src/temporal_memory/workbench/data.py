"""Presentation adapters for frozen records, never a second inference engine."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

LIVE = 'runs/phase5-layered-live-v1/'
MOCK = 'experiments/reports/phase5_temporal_state_stage2_mock_v1.json'
GRAPH = 'runs/temporal-graph-stage3-release/'


def before(value, cutoff):
    return datetime.fromisoformat(value.replace('Z', '+00:00')) <= datetime.fromisoformat(cutoff.replace('Z', '+00:00'))


def stage(key, label, items, *, status=None, note='', elapsed=None):
    return dict(id=key, label=label, items=items, status=status or ('recorded' if items else 'unrecorded'),
                note=note, elapsed_ms=elapsed)


class WorkbenchArchive:
    def __init__(self, root):
        self.root = Path(root)
        folder = self.root / 'experiments/fixtures/workbench/v1'
        self.manifest = json.loads((folder / 'manifest.json').read_bytes())
        raw = (folder / 'archive.json').read_bytes()
        if sha256(raw).hexdigest() != self.manifest['archive_sha256']:
            raise ValueError('workbench archive hash mismatch')
        self.archive = json.loads(raw)
        self.artifacts = self.archive['artifacts']

    def get(self, name):
        return self.artifacts[name]['data']

    def catalog(self):
        return dict(version='workbench-v1', archive_sha256=self.manifest['archive_sha256'], new_model_calls=0,
                    runs=[dict(id=s['scenario_id'], title={'S1': '喜好共存与关联', 'S2': '办公城市演化', 'S6': '迟到证据与历史'}[s['category']],
                               mode='真实模型 · 已保存回放', version='assertion-memory-v3', count=len(s['events']))
                          for s in self.get(LIVE + 'blind-inputs.json')] + [dict(id='state-demo', title='状态裁定与存储分离', mode='Mock · 已保存回放', version='state-decision-v1', count=2)],
                    graphs=[dict(id=name[len(GRAPH):-5], query=value['data']['snapshot']['query'])
                            for name, value in self.artifacts.items() if name.startswith(GRAPH)],
                    approved_count=len(self.archive['approval']['adjudication']['approved_query_ids']))

    def scene(self, identity):
        if identity == 'state-demo':
            report = self.get(MOCK)
            sample = self.get('data/samples/state_v1.json')
            events = []
            for source, event in zip(sample['episodes'], report['events'], strict=True):
                eid = source['episode_id']
                assertions = [a for a in report['assertions'] if a['episode_id'] == eid]
                aids = {a['assertion_id'] for a in assertions}
                decisions = [d for d in report['decisions'] if eid in d['resolution']['episode_ids']]
                events.append(dict(id=eid, text=source['source_text'], recorded_at=source['recorded_at'], episode_id=eid,
                    elapsed_ms=None, status=event['status'], stages=[
                    stage('source', '原文留存', [source]),
                    stage('extract', '抽取与校验', [], note='该摘要未记录调用阶段；预设 Mock 回复不冒充执行轨迹'),
                    stage('assert', '断言与时间注释', assertions + [a for a in report['annotations'] if a['assertion_id'] in aids]),
                    stage('retrieve', '候选检索', []), stage('relations', '关系分析', []),
                    stage('commit', '存储策略与结果', event['storage_operations']),
                    stage('state', '独立状态裁定', decisions, note='存储 CONFIRM 与状态选择分别留存；不补写旧观察结束日'),
                    stage('graph', '图谱投影视图', [], status='skipped', note='此运行未执行图查询；请在知识图谱选择独立冻结快照')]))
            return dict(id=identity, artifact=MOCK, sha256=self.artifacts[MOCK]['sha256'], events=events,
                        assertions=report['assertions'], queries=report['queries'], model='fixture-chat', mode='Mock · 已保存回放')
        scene = next(s for s in self.get(LIVE + 'blind-inputs.json') if s['scenario_id'] == identity)
        path = LIVE + identity + '/trace.json'
        trace = self.get(path)
        events = []
        for source in scene['events']:
            eid = source['event_id']
            episode_id = next(k for k, v in trace['source_map'].items() if v == eid)
            attempts = [a for a in trace['model_attempts'] if a['episode_id'] == episode_id]
            writes = [w for w in trace['writes'] if w['event_id'] == eid]
            requests = [w['request'] for w in writes if 'request' in w]
            entry = next(e for e in trace['events'] if e['event_id'] == eid)
            extraction = [a for a in attempts if a['trace']['task'] == 'extraction']
            analysis = [a for a in attempts if a['trace']['task'] == 'relations']
            assertions = [a for a in trace['assertions'] if a['episode_id'] == episode_id]
            phases = [p for p in trace['processing_events'] if p['episode_id'] == episode_id]
            extract_status = 'recorded' if any(a['trace']['status'] == 'valid' for a in extraction) else 'failed' if extraction else 'unrecorded'
            events.append(dict(id=eid, text=source['text'], recorded_at=source['recorded_at'], episode_id=episode_id,
                status=entry['status'], elapsed_ms=entry.get('elapsed_ms'), processing_events=phases,
                stages=[
                    stage('source', '原文留存', [source, {k: v for k, v in entry.items() if k.startswith('source_retained')}]),
                    stage('extract', '抽取与结构校验', extraction, status=extract_status, elapsed=sum(a['trace']['elapsed_ms'] for a in extraction) if extraction else None, note='展开查看各次响应与校验；重试按保存顺序展示'),
                    stage('assert', '断言留存', assertions, note='旧运行尚无 temporal-annotation-v1；不从时间字段伪造注释'),
                    stage('retrieve', '候选记忆检索', [{'candidate': r['candidate'], 'retrieval_evidence': r['retrieval_evidence'], 'analysis_snapshot': r['analysis_snapshot']} for r in requests], note='检索排名与完整属性候选分别留存'),
                    stage('relations', '关系分析', analysis + [{'candidate': r['candidate'], 'analysis': r['analysis']} for r in requests]),
                    stage('commit', '写入策略与事务结果', writes, status=('partial' if requests else 'failed') if any('error_code' in w for w in writes) else None, note='业务 CONFIRM 是待确认，不是执行失败；多候选分别查看'),
                    stage('state', '共享状态裁定', [], status='skipped', note='该旧运行未接入 state-decision-v1；新版裁定请切换状态 Mock 或冻结图谱'),
                    stage('graph', '图谱投影视图', [], status='skipped', note='无本次写入后的图刷新记录；查询图为独立读取视图')]))
        query_events = []
        for query in [q for c in scene['checkpoints'] for q in c['queries']]:
            qid = query['query_id']
            retrieval = next((r for r in trace['retrieval'].get('Ours', []) if r['query_id'] == qid), None)
            prediction = next((p for p in self.get(LIVE + 'Ours.jsonl') if p['query_id'] == qid), None)
            sources = [e for e in scene['events'] if before(e['recorded_at'], query['known_as_of'])]
            query_events.append(dict(id=qid, episode_id='', text=query['question'], recorded_at=query['known_as_of'],
                status=(prediction or {}).get('status', 'unrecorded'), elapsed_ms=(prediction or {}).get('elapsed_ms'), visible_sources=sources,
                stages=[stage('source', '结构化查询输入', [query], note='原始问题用于展示；此运行没有自然语言查询解析模型'),
                        stage('extract', '查询协议适配', [retrieval['spec']] if retrieval else [], note='保存的结构化 spec；不读取参考答案'),
                        stage('assert', '候选事实检索', (retrieval or {}).get('selected', []), status='recorded' if retrieval and 'selected' in retrieval else None),
                        stage('retrieve', '图路径检索', (retrieval or {}).get('paths', []), status='recorded' if retrieval and 'paths' in retrieval else None, note='原 P4 / Ours 路径；与新 state-graph-v1 独立'),
                        stage('relations', '时间与条件校验', [], note='该运行未单独记录此阶段明细，不根据最终答案反推校验'),
                        stage('commit', '证据预算', [retrieval['budget']] if retrieval and 'budget' in retrieval else []),
                        stage('state', '保存的查询结果', [prediction] if prediction else [], note='Ours 原始输出；UNKNOWN 与解析失败分别保留'),
                        stage('graph', '引用原文', [s for s in sources if s['event_id'] in (prediction or {}).get('evidence_event_ids', [])], note='只展示获知截止前可见的引用；完整消息在独立审查区域')]))
        return dict(id=identity, artifact=path, sha256=self.artifacts[path]['sha256'], events=events, query_events=query_events,
                    assertions=trace['assertions'], queries=[q for c in scene['checkpoints'] for q in c['queries']],
                    model='Qwen/Qwen3.5-35B-A3B · revision 未核验', mode='真实模型 · 已保存回放')

    def graph(self, identity):
        # Dictionary lookup only; never accept a filesystem path from the URL.
        name = GRAPH + identity + '.json'
        artifact = self.get(name)
        cutoff = artifact['snapshot']['query']['known_as_of']
        for item in artifact['snapshot']['inputs']:
            if not before(item['record']['known_at'], cutoff) or not before(item['source']['recorded_at'], cutoff):
                raise ValueError('future evidence in graph fixture')
        return dict(artifact=name, sha256=self.artifacts[name]['sha256'], **artifact)

    def review(self, identity):
        reference = self.archive['reference_only'][identity]
        decisions = self.archive['approval']['adjudication']
        rows = []
        for checkpoint in reference['checkpoints']:
            for query in checkpoint['queries']:
                predictions = {variant: next((q for q in self.get(LIVE + variant + '.jsonl') if q['query_id'] == query['query_id']), None)
                               for variant in ('B0', 'B2', 'Ours', 'Ours_no_path_time')}
                visible = [e for e in reference['events'] if before(e['recorded_at'], query['known_as_of'])]
                visible_ids = {e['event_id'] for e in visible}
                rows.append(dict(query=query, predictions=predictions, visible_sources=visible,
                                 evidence_violations={v: [e for e in (p or {}).get('evidence_event_ids', []) if e not in visible_ids] for v, p in predictions.items()},
                                 adjudication=next((d for d in decisions['decisions'] if d['unit_id'] == query['query_id']), None)))
        return dict(rows=rows, run='phase5-layered-live-v1', protocol='V3 · 原协议与批准范围保留',
                    approval=decisions, archive_sha256=self.manifest['archive_sha256'])
