#!/usr/bin/env python3
"""Strict structural and temporal-leakage checks for TemporalMemory-Eval.
This cannot replace human semantic review of the authored gold labels.
"""
import argparse
import hashlib
import json
import sys
from collections import Counter,defaultdict
from datetime import datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SPLITS=['dev','validation','test']
CATS=[f'S{i}' for i in range(1,8)]
EXPECTED={'dev':8,'validation':4,'test':8}

def dt(s): return datetime.fromisoformat(s)

def main():
    parser=argparse.ArgumentParser(description='Validate TemporalMemory-Eval dataset structure, integrity, temporal leakage.')
    parser.add_argument('--root',type=Path,default=ROOT)
    args=parser.parse_args(); root=args.root
    try:
        import jsonschema
    except ImportError:
        print('ERROR: requires jsonschema (pip install jsonschema)',file=sys.stderr); return 2
    schema=json.loads((root/'schema.json').read_text(encoding='utf-8'))
    validate=jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker())
    counts=Counter(); ids=set(); families=defaultdict(set)
    totals=Counter(); errs=[]
    manifest=json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    for spl in SPLITS:
        path=root/'data'/f'{spl}.jsonl'
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        if digest!=manifest['files'][path.name]['sha256']: errs.append(f'sha256 mismatch {path.name}')
        for row_no,line in enumerate(path.read_text(encoding='utf-8').splitlines(),start=1):
            try: s=json.loads(line)
            except Exception as e: errs.append(f'{path}:{row_no} invalid JSON: {e}'); continue
            ctx=f'{path.name}:{row_no}:{s.get("scenario_id")}'
            for e in validate.iter_errors(s): errs.append(f'{ctx}: schema: {e.message}')
            sid=s.get('scenario_id','MISSING')
            if sid in ids: errs.append(f'{ctx}: duplicate scenario ID')
            ids.add(sid)
            if s['split']!=spl: errs.append(f'{ctx}: split mismatch')
            counts[(spl,s['category'])]+=1
            families[s['template_family']].add(spl)
            events=s['events']; event_map={e['event_id']:e for e in events}; ids_order=[e['event_id'] for e in events]
            if len(event_map)!=len(events): errs.append(f'{ctx}: duplicate event ID')
            dates=[dt(e['recorded_at']) for e in events]
            if dates!=sorted(dates): errs.append(f'{ctx}: unsorted event arrival timestamps')
            all_claim_ids=set()
            for ev in events:
                for claim in ev['claim_annotations']:
                    if claim['claim_id'] in all_claim_ids: errs.append(f'{ctx}: duplicate claim')
                    all_claim_ids.add(claim['claim_id'])
                    if claim['source_event_ids']!=[ev['event_id']]: errs.append(f'{ctx}: claim provenance mismatch')
                    valid=claim['valid_time']; kind=valid['kind']
                    if kind=='DATE_RANGE' and valid['earliest']>valid['latest']: errs.append(f'{ctx}: invalid date range')
            if [d['event_id'] for d in s['gold_decisions']]!=ids_order: errs.append(f'{ctx}: decision sequence mismatch')
            allowed_targets=all_claim_ids|{a['derived_claim_id'] for a in s['gold_assumptions'] if 'derived_claim_id' in a}
            for dec in s['gold_decisions']:
                if any(c not in allowed_targets for c in dec['affected_claim_ids']): errs.append(f'{ctx}: invalid affected_claim_ids')
            for cp in s['checkpoints']:
                if cp['after_event_id'] not in event_map: errs.append(f'{ctx}: unknown checkpoint event');continue
                ix=ids_order.index(cp['after_event_id']); allowed=ids_order[:ix+1];cut=dates[ix]
                if cp['available_event_ids']!=allowed: errs.append(f'{ctx}: checkpoint prefixes mismatch')
                if dt(cp['knowledge_cutoff'])!=cut: errs.append(f'{ctx}: checkpoint date mismatch')
                if cp['expected_state']['evidence_retained_ids']!=allowed: errs.append(f'{ctx}: evidence not preserved')
                for q in cp['queries']:
                    asof=dt(q['known_as_of']); ans=q['expected']; evs=ans['evidence_event_ids']
                    if asof>cut: errs.append(f'{ctx}:{q["query_id"]}: future knowledge cutoff')
                    if any(eid not in allowed for eid in evs): errs.append(f'{ctx}:{q["query_id"]}: future evidence leaked')
                    if any(dt(event_map[eid]['recorded_at'])>asof for eid in evs if eid in event_map):
                        errs.append(f'{ctx}:{q["query_id"]}: evidence after query knowledge time')
                    if ans['answer_kind']=='UNKNOWN' and ans['value'] is not None:
                        errs.append(f'{ctx}:{q["query_id"]}: UNKNOWN must be null')
                    if ans['answer_kind']=='SET' and not isinstance(ans['value'],list):
                        errs.append(f'{ctx}:{q["query_id"]}: SET not list')
                    if ans['answer_kind']=='INTERVAL':
                        val=ans['value']
                        if not isinstance(val,dict) or val.get('earliest','')>val.get('latest',''):
                            errs.append(f'{ctx}:{q["query_id"]}: invalid interval')
                    totals['queries']+=1
                totals['checkpoints']+=1
            totals['scenarios']+=1;totals['events']+=len(events)
    for spl in SPLITS:
        for cat in CATS:
            if counts[(spl,cat)]!=EXPECTED[spl]: errs.append(f'{spl} {cat}: expected {EXPECTED[spl]}, found {counts[(spl,cat)]}')
    for fam,places in families.items():
        if len(places)>1: errs.append(f'template family leaked across splits: {fam} -> {sorted(places)}')
    if dict(totals)!=manifest['totals']: errs.append(f'manifest totals mismatch {dict(totals)} != {manifest["totals"]}')
    if errs:
        for item in errs[:80]: print('FAIL:',item)
        print(f'Validation FAILED: {len(errs)} errors')
        return 1
    print('VALIDATION PASSED (structural + time-leakage checks; not semantic human review)')
    print('Totals:',dict(totals))
    print('Per split:',{spl:sum(counts[(spl,c)] for c in CATS) for spl in SPLITS})
    print('Template families are split-disjoint:',len(families))
    print('NOTE: dataset labels still require independent human review before research claims.')
    return 0
if __name__=='__main__': sys.exit(main())
