#!/usr/bin/env python3
"""Export runner inputs without oracle decisions, fact annotations, or gold responses."""
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
( ROOT/'blind').mkdir(exist_ok=True)
for split in ('dev','validation','test'):
    target=ROOT/'blind'/f'{split}.jsonl'
    with (ROOT/'data'/f'{split}.jsonl').open(encoding='utf-8') as fin,target.open('w',encoding='utf-8') as out:
        for line in fin:
            sc=json.loads(line)
            blind={'scenario_id':sc['scenario_id'],'category':sc['category'],'split':sc['split'],
                   'timezone':sc['timezone'], 'events':[
                        {'event_id':e['event_id'],'recorded_at':e['recorded_at'],'speaker':e['speaker'],'text':e['text']}
                        for e in sc['events']],
                   'checkpoints':[{'checkpoint_id':cp['checkpoint_id'],'after_event_id':cp['after_event_id'],
                      'knowledge_cutoff':cp['knowledge_cutoff'],'queries':[
                       {'query_id':q['query_id'],'query_type':q['query_type'],'question':q['question'],
                        'valid_at':q['valid_at'],'known_as_of':q['known_as_of']} for q in cp['queries']]}
                         for cp in sc['checkpoints']]}
            out.write(json.dumps(blind,ensure_ascii=False,separators=(',',':'))+'\n')
    print(split, '->',target)
