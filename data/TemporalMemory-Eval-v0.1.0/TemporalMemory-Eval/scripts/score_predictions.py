#!/usr/bin/env python3
"""Evaluate model output JSONL against TemporalMemory-Eval oracle.

Prediction record shapes:
    {"query_id": "...", "answer_kind": "SCALAR", "value": "...", "evidence_event_ids": ["..."]}
    {"event_id": "...", "primary_action": "ADD"}
Separate query answer and memory action predictions may be in one file.
Use isolated scenarios, feed events chronologically, and never expose oracle metadata to the agent.
"""
import argparse,json,sys
from collections import Counter, defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
CLASSES=('ADD','MERGE','RETAIN','SUPERSEDE','REVISE','DISPUTE')


def records(path):
    with path.open(encoding='utf-8') as f:
        for ln,line in enumerate(f,1):
            if line.strip():
                try: yield json.loads(line)
                except Exception as e: raise ValueError(f'{path}:{ln}: {e}') from e

def normalize(kind,value):
    if kind=='SET' and isinstance(value,list): return tuple(sorted(json.dumps(v,ensure_ascii=False,sort_keys=True) for v in value))
    if kind=='INTERVAL' and isinstance(value,dict): return (value.get('earliest'),value.get('latest'))
    return value

def safe_ratio(a,b): return round(a/b,4) if b else None

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--split',choices=['dev','validation','test'],required=True)
    parser.add_argument('--predictions',type=Path,required=True)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    try:
        sc=list(records(ROOT/'data'/f'{args.split}.jsonl'))
        pred=list(records(args.predictions))
    except Exception as e:
        print(e,file=sys.stderr);return 2
    expq={q['query_id']:(q,s['scenario_id']) for s in sc for cp in s['checkpoints'] for q in cp['queries']}
    expd={d['event_id']:(d,s['scenario_id']) for s in sc for d in s['gold_decisions']}
    pq={};pd={}; errs=[]
    for p in pred:
        if 'query_id' in p:
            k=p['query_id']
            if k in pq: errs.append('duplicate query prediction: '+k)
            pq[k]=p
        elif 'event_id' in p:
            k=p['event_id']
            if k in pd: errs.append('duplicate action prediction: '+k)
            pd[k]=p
        else: errs.append('prediction missing query_id/event_id')
    for k in pq:
        if k not in expq: errs.append('unknown query_id: '+k)
    for k in pd:
        if k not in expd: errs.append('unknown event_id: '+k)
    if errs:
        print('\n'.join(errs[:50]),file=sys.stderr);return 2
    qtot=len(expq); qcovered=len(pq); dtot=len(expd);dcovered=len(pd)
    query_correct=0;by_type=Counter();by_type_correct=Counter(); tp=fp=fn=0
    qanswer_unknown=0;true_unknown=0;pred_unknown=0; correct_unknown=0
    reason_counts=Counter(); precision_violations=0; precision_eligible=0
    hist_total=0; hist_correct=0
    per_scenario=defaultdict(lambda:{'q_total':0,'q_correct':0})
    for k,(q,sid) in expq.items():
        gold=q['expected'];predicted=pq.get(k);kind=gold['answer_kind']; qt=q['query_type']
        by_type[qt]+=1;per_scenario[sid]['q_total']+=1
        true_unknown += kind=='UNKNOWN'
        if predicted is None: continue
        pkind=predicted.get('answer_kind')
        okay=(pkind==kind and normalize(kind,predicted.get('value'))==normalize(kind,gold['value']))
        if okay:
            query_correct+=1;by_type_correct[qt]+=1;per_scenario[sid]['q_correct']+=1
        if pkind=='UNKNOWN':pred_unknown+=1
        if pkind=='UNKNOWN' and kind=='UNKNOWN':correct_unknown+=1
        gs=set(gold['evidence_event_ids']); ps=set(predicted.get('evidence_event_ids',[]))
        tp+=len(gs & ps);fp+=len(ps-gs);fn+=len(gs-ps)
        if qt in ('HISTORICAL_STATE','BITEMPORAL_STATE'):
            hist_total+=1; hist_correct+=int(okay)
        if qt in ('EXACT_EVENT_TIME','TIME_INTERVAL') or kind=='UNKNOWN' and qt in ('HISTORICAL_STATE','BITEMPORAL_STATE'):
            precision_eligible+=1
            if pkind in ('SCALAR','INTEGER') and kind in ('UNKNOWN','INTERVAL'):
                precision_violations+=1
        reason_counts[gold['reason_code']]+=1
    qrec=safe_ratio(query_correct,qtot);query_cov=safe_ratio(qcovered,qtot)
    action_macro_f1=[]; action_per={}; incorrect_overwrite=0; no_overwrite_gold=0; class_support=Counter()
    for a in CLASSES:
        gold_ids={k for k,(d,_) in expd.items() if d['primary_action']==a}
        predicted_ids={k for k,p in pd.items() if p.get('primary_action')==a}
        tpa=len(gold_ids & predicted_ids)
        pa=safe_ratio(tpa,len(predicted_ids)) or 0
        ra=safe_ratio(tpa,len(gold_ids)) or 0
        fa=2*pa*ra/(pa+ra) if pa+ra else 0
        action_per[a]={'precision':round(pa,4),'recall':round(ra,4),'f1':round(fa,4),'gold_support':len(gold_ids)}
        action_macro_f1.append(fa)
    for k,(d,_) in expd.items():
        gold=d['primary_action'];prediction=pd.get(k,{}).get('primary_action')
        if gold not in ('SUPERSEDE','REVISE'):
            no_overwrite_gold+=1
            if prediction in ('SUPERSEDE','REVISE'): incorrect_overwrite+=1
    evidence_pr=safe_ratio(tp,tp+fp);evidence_re=safe_ratio(tp,tp+fn)
    evidence_f1=round(2*evidence_pr*evidence_re/(evidence_pr+evidence_re),4) if evidence_pr is not None and evidence_re is not None and (evidence_pr+evidence_re)>0 else None
    report={'dataset':'TemporalMemory-Eval','split':args.split,
       'evaluation_status':'predictions_scored_not_model_verified',
       'coverage':{'queries':qcovered,'queries_total':qtot,'query_fraction':query_cov,
                   'decisions':dcovered,'decisions_total':dtot,'decision_fraction':safe_ratio(dcovered,dtot)},
       'metrics':{'query_exact_accuracy':qrec,'historical_query_accuracy_on_submitted':safe_ratio(hist_correct,hist_total),
                 'historical_query_submitted_count':hist_total,
                 'decision_macro_f1_missing_counted_as_errors':round(sum(action_macro_f1)/len(action_macro_f1),4),
                 'false_overwrite_rate':safe_ratio(incorrect_overwrite,no_overwrite_gold),
                 'evidence_precision_on_submitted':evidence_pr,'evidence_recall_on_submitted':evidence_re,
                 'evidence_f1_on_submitted':evidence_f1,
                 'unknown_recall_on_all_expected_unknown':safe_ratio(correct_unknown,true_unknown),
                 'unknown_precision_on_submitted':safe_ratio(correct_unknown,pred_unknown),
                 'unsupported_exact_time_rate_on_submitted':safe_ratio(precision_violations,precision_eligible)},
       'query_accuracy_by_type':{t:{'correct':by_type_correct[t],'total':by_type[t],'accuracy':safe_ratio(by_type_correct[t],by_type[t])} for t in sorted(by_type)},
       'decision_f1_by_action':action_per,
       'known_limitations':['History Integrity is not measured from graph snapshots by this scorer.',
          'Predictions must be obtained from blind replay; scorer cannot verify procedural non-leakage.',
          'Evidence F1 uses reference sets and may penalize alternative sufficient evidence.',
          'Dataset labels are programmatically derived and have NOT been independently human reviewed.']}
    payload=json.dumps(report,ensure_ascii=False,indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True,exist_ok=True);args.out.write_text(payload+'\n',encoding='utf-8')
    print(payload)
    return 0
if __name__=='__main__':sys.exit(main())
