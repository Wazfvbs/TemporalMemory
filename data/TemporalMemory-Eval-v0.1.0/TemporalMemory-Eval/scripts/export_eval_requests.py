#!/usr/bin/env python3
"""Produce per-question inputs that physically exclude future evidence.
A stateful Agent still needs a correct historical snapshot query to pass bitemporal tasks.
"""
import json
from datetime import datetime
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DST=ROOT/'eval_requests';DST.mkdir(exist_ok=True)
for split in ('dev','validation','test'):
    cnt=0
    with (ROOT/'data'/f'{split}.jsonl').open(encoding='utf-8') as src, (DST/f'{split}.jsonl').open('w',encoding='utf-8') as out:
        for line in src:
            r=json.loads(line)
            for cp in r['checkpoints']:
                for q in cp['queries']:
                    known=datetime.fromisoformat(q['known_as_of'])
                    avail=[{'event_id':e['event_id'],'recorded_at':e['recorded_at'],'text':e['text']}
                           for e in r['events'] if datetime.fromisoformat(e['recorded_at'])<=known]
                    obj={'query_id':q['query_id'],'scenario_id':r['scenario_id'],
                         'category':r['category'],'split':split,'checkpoint_id':cp['checkpoint_id'],
                         'valid_at':q['valid_at'],'known_as_of':q['known_as_of'],
                         'query_type':q['query_type'],'question':q['question'],
                         'available_evidence':avail}
                    out.write(json.dumps(obj,ensure_ascii=False,separators=(',',':'))+'\n')
                    cnt+=1
    print(split,cnt)
