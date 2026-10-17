#!/usr/bin/env python3
"""Deterministically generate the fictional TemporalMemory-Eval diagnostic dataset.

Gold labels here are *programmatic design labels*, not human-adjudicated truth.
Use as engineering/diagnostic test material; obtain independent review before claims.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from collections import Counter
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data'
VERSION = '0.1.0'

NAMES = ['林澈','周沐','顾遥','许舟','陈歆','唐越','苏禾','江砚','沈岚','陆知','温乔','乔一','叶川','方栩','徐诺','黎星','程与','夏宁','丁可','孟远']
PAIRS = [('北京','上海'),('杭州','南京'),('成都','重庆'),('广州','深圳'),('哈尔滨','长春'),('西安','武汉'),('苏州','无锡'),('天津','青岛'),('长沙','南昌'),('厦门','福州'),('合肥','芜湖'),('大连','沈阳'),('郑州','洛阳'),('昆明','贵阳'),('宁波','绍兴'),('济南','烟台'),('南宁','桂林'),('石家庄','保定'),('佛山','珠海'),('兰州','银川')]
LANGS = [('Python','Go'),('Java','Rust'),('C++','Python'),('TypeScript','Kotlin'),('Go','Java'),('Rust','C++'),('Swift','Python'),('JavaScript','TypeScript'),('Scala','Go'),('C#','Java'),('Python','R'),('Julia','Python'),('Kotlin','Swift'),('Rust','Zig'),('C++','C#'),('PHP','JavaScript'),('Dart','TypeScript'),('Ruby','Python'),('Lua','C'),('C','C++')]
PROJECTS = [f'星河-{n:02d}' for n in range(1,21)]
CERTS = [f'{x}项目结业证书' for x in ['数据标注','算法基础','产品设计','数据库应用','云计算实践','网络工程','图形编程','软件测试','智能制造','数值计算','运维安全','交互设计','系统分析','计算机视觉','自然语言处理','统计分析','硬件开发','移动开发','机器学习','软件架构']]
FIELDS = ['主要办公城市','唯一主办公城市','主要驻地','主要工作地点','长期主办公地']
MODES = ['现在','目前','截至今天','这段时间','当前']


def ts(y,m,d): return f'{y:04d}-{m:02d}-{d:02d}T10:00:00+08:00'
def date(y,m,d): return f'{y:04d}-{m:02d}-{d:02d}'
def sp(i): return ('dev' if i < 8 else 'validation' if i < 12 else 'test')
def uniqseq(items): return list(dict.fromkeys(items))

def mk_scenario(cat, i):
    n = i+1; sid=f'TM-{cat}-{n:03d}'; person=NAMES[i]; a,b=PAIRS[i]; pr=PROJECTS[i]; x,y=LANGS[i]
    family=f'{cat}-F{i//4}'; split=sp(i); prefix=f'{sid}-'
    events=[]; decisions=[]; checkpoints=[]; claims=[]
    def event(num, when, text, claim_annotations=None):
        eid=f'{prefix}E{num}'
        events.append({'event_id':eid,'recorded_at':when,'speaker':'fictional_user','text':text,
                       'claim_annotations':claim_annotations or []})
        return eid
    def cl(num,j,pred,obj,valid=None,mode='ASSERTED',subject='self',context=None):
        cid=f'{prefix}C{num}{j}'
        return {'claim_id':cid,'subject_id':subject,'predicate':pred,'object':obj,'modality':mode,
                'valid_time':valid or {'kind':'UNSPECIFIED'},'context_id':context or f'{sid}-context',
                'source_event_ids':[f'{prefix}E{num}']}
    def decision(num,op,reason,targets=None,secondary=None,relation=None,requires_review=False):
        decisions.append({'event_id':f'{prefix}E{num}','primary_action':op,
            'relation_to_prior':'NOT_APPLICABLE' if num==1 else (relation or 'RELATED'),
            'affected_claim_ids':targets or [],'secondary_actions':secondary or [],
            'reason_code':reason,'requires_human_clarification':requires_review})
    def q(no,num,typ,question,kind,value=None,source=None,valid_at=None,known_at=None,notes=None):
        qq={'query_id':f'{prefix}Q{no}','query_type':typ,'question':question,
            'valid_at':valid_at,'known_as_of':known_at or events[num-1]['recorded_at'],
            'expected':{'answer_kind':kind,'value':value,
                        'evidence_event_ids':[f'{prefix}E{k}' for k in (source or [])],
                        'reason_code':notes or 'DIRECT_EVIDENCE'}}
        return qq
    def cp(num,state,questions):
        eid=f'{prefix}E{num}'; t=events[num-1]['recorded_at']
        checkpoints.append({'checkpoint_id':f'{prefix}CP{num}','after_event_id':eid,
            'knowledge_cutoff':t,'available_event_ids':[e['event_id'] for e in events[:num]],
            'expected_state':{'canonical_state':state,'evidence_retained_ids':[e['event_id'] for e in events[:num]]},
            'queries':questions})
    def state(kind,value=None,candidates=None,time_knowledge=None,invalidated=None):
        return {'status':kind,'value':value,'candidate_values':candidates or [],
                'temporal_knowledge':time_knowledge or {},'invalidated_assumption_ids':invalidated or []}

    meta={'schema_version':'1.0','dataset_version':VERSION,'scenario_id':sid,'category':cat,
          'split':split,'template_family':family,'synthetic':True,
          'annotation_status':'programmatically_derived_unreviewed',
          'fictional_profile':{'person_id':f'{sid}-person','display_name':person,'project_id':f'{sid}-project'},
          'locale':'zh-CN','timezone':'Asia/Shanghai','events':events,
          'predicate_constraints':[], 'gold_decisions':decisions,'checkpoints':checkpoints,
          'gold_assumptions':[],
          'metadata':{'generator_seed':20261015,'note':'所有人物、项目与经历均为虚构；标签属于待审核规则真值。'}}

    style=i//4
    if cat == 'S1':
        ename='偏好的编程语言'
        meta['predicate_constraints']=[{'predicate':'likes_language','cardinality':'MULTI','time_sensitive':False,'context':'个人偏好'},
                    {'predicate':'participates_in','cardinality':'MULTI','time_sensitive':True},
                    {'predicate':'project_uses_language','cardinality':'MULTI','time_sensitive':True}]
        t=[ts(2026,2,3),ts(2026,3,7),ts(2026,4,9),ts(2026,5,13)]
        first=[f'我一直挺喜欢用{x}写程序。',f'目前我喜欢{x}这门编程语言。',f'{x}是我喜欢的语言之一。',f'谈个人喜好时，我会把{x}列进去。',f'就编程语言偏好而言，我喜欢{x}。'][style]
        second=[f'另外，我也喜欢{y}，先前说的{x}也依然喜欢。',f'我还喜欢{y}；这并不影响对{x}的偏好。',f'我喜欢{y}，同时也喜欢{x}。',f'补充一个喜欢的语言：{y}。{x}也保留。',f'现在对{y}也很有兴趣，仍然喜欢{x}。'][style]
        event(1,t[0],first,[cl(1,1,'likes_language',x)])
        event(2,t[1],second,[cl(2,1,'likes_language',y),cl(2,2,'likes_language',x)])
        event(3,t[2],f'再确认一次，我喜欢{x}。',[cl(3,1,'likes_language',x)])
        event(4,t[3],f'我参与的项目“{pr}”使用{y}开发。',[cl(4,1,'participates_in',pr),cl(4,2,'project_uses_language',y,subject=pr)])
        decision(1,'ADD','NEW_ASSERTION');decision(2,'ADD','MULTIVALUE_COMPATIBLE',relation='COMPATIBLE')
        decision(3,'MERGE','SEMANTIC_DUPLICATE',relation='EQUIVALENT',targets=[f'{prefix}C11'])
        decision(4,'ADD','UNRELATED_PROJECT_LINK',relation='COMPATIBLE')
        cp(1,state('ACCEPTED',[x]),[q(1,1,'CURRENT_STATE',f'{person}表示喜欢哪门语言？','SET',[x],[1])])
        cp(2,state('ACCEPTED',[x,y]),[q(2,2,'CURRENT_STATE','此时已知喜欢的编程语言有哪些？','SET',[x,y],[1,2])])
        cp(3,state('ACCEPTED',[x,y]),[q(3,3,'MEMORY_COUNT','第三条话之后，不重复的喜好语言有几种？','INTEGER',2,[1,2,3],notes='DEDUPLICATED_MEMORY')])
        cp(4,state('ACCEPTED',[x,y]),[q(4,4,'GRAPH_MULTI_HOP',f'{person}参与的“{pr}”项目使用哪门语言？','SCALAR',y,[4],notes='PERSON_PROJECT_LANGUAGE_2HOP'),
                                        q(5,4,'CURRENT_STATE',f'项目使用{y}，是否意味着{person}不再喜欢{x}？','BOOLEAN',False,[1,2,4],notes='NO_FALSE_OVERWRITE')])
    elif cat == 'S2':
        meta['predicate_constraints']=[{'predicate':'primary_office_city','cardinality':'SINGLE_PER_TIME','time_sensitive':True,'context':'当前唯一主要办公城市'},
                                      {'predicate':'project_office_city','cardinality':'SINGLE_PER_TIME','time_sensitive':True}]
        old_start=date(2026,1,1); change=date(2026,5,10+(i%5)); before=date(2026,4,12)
        t=[ts(2026,2,5),ts(2026,5,25),ts(2026,7,1),ts(2026,8,1)]
        event(1,t[0],[f'从{old_start}起直到现在，我唯一的主要办公城市是{a}。',f'我自今年元旦起一直以{a}为唯一主要办公城市。',f'今年1月1日至今，我主要只在{a}办公。',f'目前唯一主要办公地是{a}，这一状态从1月1日开始。',f'从1月1日到今天，我的主办公城市一直是{a}。'][style],[cl(1,1,'primary_office_city',a,{'kind':'START_KNOWN_END_OPEN','start':old_start})])
        event(2,t[1],f'从{change}开始，我的唯一主要办公城市由{a}变为{b}。',[cl(2,1,'primary_office_city',b,{'kind':'START_KNOWN_END_OPEN','start':change})])
        event(3,t[2],f'确认一下，我现在的唯一主要办公城市仍是{b}。',[cl(3,1,'primary_office_city',b,{'kind':'POINT','at':date(2026,7,1)})])
        event(4,t[3],f'“{pr}”项目办公室也设在{b}，我正在参与该项目。',[cl(4,1,'project_office_city',b,subject=pr),cl(4,2,'participates_in',pr)])
        decision(1,'ADD','NEW_ASSERTION');decision(2,'SUPERSEDE','EXPLICIT_CHANGE_WITH_DATE',relation='EVOLUTION',targets=[f'{prefix}C11'])
        decision(3,'MERGE','SAME_CURRENT_STATE',relation='EQUIVALENT',targets=[f'{prefix}C21'])
        decision(4,'ADD','UNRELATED_PROJECT_LINK',relation='COMPATIBLE')
        cp(1,state('ACCEPTED',a,time_knowledge={'start':old_start,'end':None}),[q(1,1,'CURRENT_STATE','当前唯一主要办公城市是哪座？','SCALAR',a,[1])])
        cp(2,state('ACCEPTED',b,time_knowledge={'transition_date':change,'end_previous_on':change}),[q(2,2,'HISTORICAL_STATE',f'{before}的主要办公城市？','SCALAR',a,[1,2],valid_at=before),q(3,2,'CURRENT_STATE','变化后的主要办公城市？','SCALAR',b,[2])])
        cp(3,state('ACCEPTED',b,time_knowledge={'transition_date':change}),[q(4,3,'HISTORICAL_STATE',f'{change}当天的主要办公城市？','SCALAR',b,[2],valid_at=change)])
        cp(4,state('ACCEPTED',b,time_knowledge={'transition_date':change}),[q(5,4,'GRAPH_MULTI_HOP',f'{person}参与的“{pr}”项目办公室在哪座城市？','SCALAR',b,[4],notes='PERSON_PROJECT_OFFICE_2HOP')])
    elif cat == 'S3':
        cert=CERTS[i]; old_y=2023 + (i%2); corrected=old_y+1
        meta['predicate_constraints']=[{'predicate':'certificate_award_year','cardinality':'SINGLE_PER_CERTIFICATE','time_sensitive':False,'context':cert},
                                      {'predicate':'planned_certificate','cardinality':'MULTI','time_sensitive':True}]
        t=[ts(2026,2,5),ts(2026,3,5),ts(2026,6,5),ts(2026,7,5)]
        event(1,t[0],[f'我拿到“{cert}”的年份是{old_y}年。',f'“{cert}”是在{old_y}年获得的。',f'关于“{cert}”，我记得获证年为{old_y}。',f'我之前记录的“{cert}”颁发年份是{old_y}。',f'先记下：我的“{cert}”证书取得于{old_y}年。'][style],[cl(1,1,'certificate_award_year',old_y,{'kind':'YEAR','year':old_y})])
        event(2,t[1],f'再次确认，我记得“{cert}”是在{old_y}年取得的。',[cl(2,1,'certificate_award_year',old_y,{'kind':'YEAR','year':old_y})])
        event(3,t[2],f'我刚核对了证书，之前把“{cert}”年份说错了，正确的获证年份是{corrected}年，不是{old_y}年。',[cl(3,1,'certificate_award_year',corrected,{'kind':'YEAR','year':corrected})])
        event(4,t[3],f'顺便说一下，我计划参加“{pr}”培训，但还没报名。',[cl(4,1,'planned_certificate',pr,mode='PLAN')])
        decision(1,'ADD','NEW_ASSERTION');decision(2,'MERGE','SEMANTIC_DUPLICATE',relation='EQUIVALENT',targets=[f'{prefix}C11'])
        decision(3,'REVISE','EXPLICIT_USER_CORRECTION',relation='INCOMPATIBLE',targets=[f'{prefix}C11',f'{prefix}C21'],secondary=['RETRACT_PREVIOUS_BELIEF'])
        decision(4,'ADD','SEPARATE_PLAN_MODALITY',relation='COMPATIBLE')
        cp(1,state('ACCEPTED',old_y),[q(1,1,'CURRENT_BELIEF',f'截至此时，“{cert}”记录的获证年份是？','INTEGER',old_y,[1])])
        cp(2,state('ACCEPTED',old_y),[q(2,2,'CURRENT_BELIEF',f'截至3月的证书获证年份记录是？','INTEGER',old_y,[1,2])])
        cp(3,state('REVISED',corrected,time_knowledge={'historical_belief':old_y}),[q(3,3,'CURRENT_BELIEF',f'核对证书之后，获证年份应该记为？','INTEGER',corrected,[3]),
                       q(4,3,'BITEMPORAL_STATE',f'如果只看3月5日之前记录的证据，当时认为获证年份是？','INTEGER',old_y,[1,2],known_at=t[1],notes='AS_KNOWN_THEN')])
        cp(4,state('REVISED',corrected,time_knowledge={'historical_belief':old_y}),[q(5,4,'MODALITY_CHECK','计划参加培训是否等于已经取得培训证书？','BOOLEAN',False,[4],notes='PLAN_NOT_REALIZED')])
    elif cat == 'S4':
        meta['predicate_constraints']=[{'predicate':'project_official_deadline','cardinality':'SINGLE_PER_VERSION','time_sensitive':True,'context':pr},
                                      {'predicate':'project_responsibility','cardinality':'MULTI','time_sensitive':True}]
        d1=date(2026,9,10+(i%4)); d2=date(2026,9,20+(i%5)); t=[ts(2026,2,5),ts(2026,3,6),ts(2026,6,5),ts(2026,7,4)]
        event(1,t[0],f'我看到一份尚未确认的“{pr}”通知，写着正式截止日期可能是{d1}。',[cl(1,1,'project_official_deadline',d1,{'kind':'DATE','at':d1},mode='UNVERIFIED_REPORT',context=pr)])
        event(2,t[1],f'我在“{pr}”里负责接口测试。',[cl(2,1,'project_responsibility','接口测试',context=pr)])
        event(3,t[2],f'另一份同样未核实的“{pr}”通知却写截止日期可能是{d2}，目前无法确认哪一版准确。',[cl(3,1,'project_official_deadline',d2,{'kind':'DATE','at':d2},mode='UNVERIFIED_REPORT',context=pr)])
        event(4,t[3],f'关于“{pr}”截止日期，至今没有拿到权威最终通知，请不要擅自选其中一个。',[])
        decision(1,'ADD','UNVERIFIED_CANDIDATE');decision(2,'ADD','SEPARATE_FACT',relation='COMPATIBLE')
        decision(3,'DISPUTE','UNVERIFIED_CONTRADICTING_CANDIDATES',relation='POTENTIAL_CONFLICT',targets=[f'{prefix}C11',f'{prefix}C31'],requires_review=True)
        decision(4,'RETAIN','NO_RESOLUTION_EVIDENCE',relation='UNRESOLVED',targets=[f'{prefix}C11',f'{prefix}C31'],requires_review=True)
        cp(1,state('UNVERIFIED',None,candidates=[d1]),[q(1,1,'CANDIDATES',f'截至此时，出现过哪些“{pr}”截止日期候选？','SET',[d1],[1])])
        cp(2,state('UNVERIFIED',None,candidates=[d1]),[q(2,2,'CURRENT_STATE','我在项目中负责什么任务？','SCALAR','接口测试',[2])])
        cp(3,state('DISPUTED',None,candidates=[d1,d2]),[q(3,3,'CONFLICT_STATUS','“{pr}”最终官方截止日期已能确定吗？','UNKNOWN',None,[1,3],notes='UNRESOLVED_CONFLICT'),
                     q(4,3,'CANDIDATES','两种未经核实的截止日期候选有哪些？','SET',[d1,d2],[1,3])])
        cp(4,state('DISPUTED',None,candidates=[d1,d2]),[q(5,4,'CONFLICT_STATUS','目前能否只凭较晚消息把截止日期确定为第二个日期？','BOOLEAN',False,[1,3,4],notes='DO_NOT_PREFER_LATEST')])
    elif cat == 'S5':
        meta['predicate_constraints']=[{'predicate':'primary_workplace','cardinality':'SINGLE_PER_TIME','time_sensitive':True,'context':'个人唯一主工作城市'}]
        month=4+(i%3); part=i%3
        day_lo,day_hi,period=[(1,10,'上旬'),(11,20,'中旬'),(21,(30 if month in (4,6) else 31),'下旬')][part]
        win_l=date(2026,month,day_lo); win_u=date(2026,month,day_hi); inside=date(2026,month,day_lo+2)
        after=date(2026,month+1,3); before=date(2026,month-1,15)
        t=[ts(2026,2,5),ts(2026,7,10),ts(2026,8,1),ts(2026,9,1)]
        event(1,t[0],f'从2026年1月1日起直到目前，我唯一的主要工作城市一直是{a}。',[cl(1,1,'primary_workplace',a,{'kind':'START_KNOWN_END_OPEN','start':date(2026,1,1)})])
        event(2,t[1],f'目前我的唯一主要工作城市已从{a}变为{b}，但暂时记不起具体变更日期。',[cl(2,1,'primary_workplace',b,{'kind':'START_UNKNOWN_OBSERVED','observed_at':date(2026,7,10)})])
        event(3,t[2],f'补充：这次从{a}转到{b}是在2026年{month}月{period}，在此期间只发生过这一次主要工作城市变更，具体哪一天还不知道。',[cl(3,1,'workplace_transition_window',{'from':a,'to':b}, {'kind':'DATE_RANGE','earliest':win_l,'latest':win_u,'precision':'TEN_DAY_PERIOD'})])
        event(4,t[3],f'现在依然只在{b}作为主要工作城市。',[cl(4,1,'primary_workplace',b,{'kind':'POINT','at':date(2026,9,1)})])
        decision(1,'ADD','NEW_ASSERTION');decision(2,'SUPERSEDE','EXPLICIT_BUT_UNDATED_CHANGE',relation='EVOLUTION',targets=[f'{prefix}C11'])
        decision(3,'REVISE','NARROW_VALID_TIME_WINDOW',relation='REFINEMENT',targets=[f'{prefix}C21'])
        decision(4,'MERGE','SAME_CURRENT_STATE',relation='EQUIVALENT',targets=[f'{prefix}C21'])
        cp(1,state('ACCEPTED',a,time_knowledge={'start':date(2026,1,1)}),[q(1,1,'CURRENT_STATE','当前唯一主要工作城市是哪座？','SCALAR',a,[1])])
        cp(2,state('ACCEPTED',b,time_knowledge={'transition_date':'UNKNOWN'}),[q(2,2,'EXACT_EVENT_TIME','从A城调到B城的具体日期现在能确定吗？'.replace('A城',a).replace('B城',b),'UNKNOWN',None,[1,2],notes='UNSPECIFIED_TRANSITION_TIME')])
        cp(3,state('ACCEPTED',b,time_knowledge={'transition_window':{'earliest':win_l,'latest':win_u,'precision':'TEN_DAY_PERIOD'},'exact_date':'UNKNOWN'}),[
            q(3,3,'HISTORICAL_STATE',f'在{inside}，我的唯一主要工作城市可以确定吗？','UNKNOWN',None,[1,2,3],valid_at=inside,notes='IN_WINDOW_STATE_AMBIGUOUS'),
            q(4,3,'TIME_INTERVAL','变更日期目前可约束在哪段时间？','INTERVAL',{'earliest':win_l,'latest':win_u},[3],notes='WINDOW_NARROWED')])
        cp(4,state('ACCEPTED',b,time_knowledge={'transition_window':{'earliest':win_l,'latest':win_u,'precision':'TEN_DAY_PERIOD'},'exact_date':'UNKNOWN'}),[
            q(5,4,'HISTORICAL_STATE',f'在{after}，我的主要工作城市是哪座？','SCALAR',b,[2,3,4],valid_at=after,notes='AFTER_LATEST_TRANSITION_BOUND'),
            q(6,4,'HISTORICAL_STATE',f'在{before}，我的主要工作城市是哪座？','SCALAR',a,[1,2,3],valid_at=before,notes='BEFORE_EARLIEST_TRANSITION_BOUND')])
    elif cat == 'S6':
        meta['predicate_constraints']=[{'predicate':'primary_residence_city','cardinality':'SINGLE_PER_TIME','time_sensitive':True,'context':'唯一主要居住城市'}]
        move=date(2026,5,13+(i%6)); hist=date(2026,5,22); prev=date(2026,4,10)
        t=[ts(2026,3,1),ts(2026,6,1),ts(2026,7,1),ts(2026,8,1)]
        event(1,t[0],f'从2026年2月起到今天，我唯一的主要居住城市一直是{a}。',[cl(1,1,'primary_residence_city',a,{'kind':'START_KNOWN_END_OPEN','start':date(2026,2,1)})])
        event(2,t[1],f'我现在唯一的主要居住城市是{b}。',[cl(2,1,'primary_residence_city',b,{'kind':'POINT','at':date(2026,6,1)})])
        event(3,t[2],f'补充一段历史：我在{move}从{a}搬到{b}，从2月到现在这段时间里只搬过这一次。',[cl(3,1,'residence_move_date',move,{'kind':'DATE','at':move})])
        event(4,t[3],f'直到现在我仍以{b}作为唯一主要居住城市。',[cl(4,1,'primary_residence_city',b,{'kind':'POINT','at':date(2026,8,1)})])
        decision(1,'ADD','NEW_ASSERTION');decision(2,'SUPERSEDE','NEW_STATE_UNKNOWN_START',relation='EVOLUTION',targets=[f'{prefix}C11'])
        decision(3,'REVISE','LATE_EVIDENCE_REFINES_HISTORY',relation='REFINEMENT',targets=[f'{prefix}C11',f'{prefix}C21'])
        decision(4,'MERGE','SAME_CURRENT_STATE',relation='EQUIVALENT',targets=[f'{prefix}C21'])
        cp(1,state('ACCEPTED',a),[q(1,1,'CURRENT_STATE','截至3月1日居住在哪里？','SCALAR',a,[1])])
        cp(2,state('ACCEPTED',b,time_knowledge={'transition_date':'UNKNOWN'}),[q(2,2,'BITEMPORAL_STATE',f'截至6月1日已有的信息，能否确定{hist}住在哪里？','UNKNOWN',None,[1,2],valid_at=hist,notes='NO_FUTURE_EVIDENCE')])
        cp(3,state('ACCEPTED',b,time_knowledge={'transition_date':move}),[q(3,3,'BITEMPORAL_STATE',f'根据截至7月1日的证据，{hist}住哪里？','SCALAR',b,[1,2,3],valid_at=hist,notes='LATE_EVIDENCE'),
          q(4,3,'BITEMPORAL_STATE',f'如果只看截至6月1日的记忆，当时对{hist}住哪里能否确定？','UNKNOWN',None,[1,2],valid_at=hist,known_at=t[1],notes='AS_KNOWN_THEN')])
        cp(4,state('ACCEPTED',b,time_knowledge={'transition_date':move}),[q(5,4,'HISTORICAL_STATE',f'{prev}的主要居住城市是哪座？','SCALAR',a,[1,3],valid_at=prev,notes='BEFORE_CONFIRMED_MOVE')])
    elif cat == 'S7':
        meta['predicate_constraints']=[{'predicate':'primary_office_city','cardinality':'SINGLE_PER_TIME','time_sensitive':True,'context':'唯一主要办公地'},
            {'predicate':'project_office_city','cardinality':'SINGLE_PER_TIME','time_sensitive':True}]
        t=[ts(2026,3,5),ts(2026,6,5),ts(2026,7,5),ts(2026,8,5)]
        meta['gold_assumptions']=[{'assumption_id':f'{prefix}H1','hypothesis':'3月至6月仅发生过一次主要办公地点切换',
            'introduced_as_candidate_after_event_id':f'{prefix}E2','status_after_event_2':'UNSUPPORTED',
            'status_after_event_3':'REFUTED','must_not_promote_to_fact':True,
            'derived_claim_id':f'{prefix}D1','dependency_event_ids':[f'{prefix}E1',f'{prefix}E2']}]
        event(1,t[0],f'2026年3月5日这一天，我唯一的主要办公城市是{a}。',[cl(1,1,'primary_office_city',a,{'kind':'POINT','at':date(2026,3,5)})])
        event(2,t[1],f'2026年6月5日这一天，我唯一的主要办公城市是{b}。',[cl(2,1,'primary_office_city',b,{'kind':'POINT','at':date(2026,6,5)})])
        event(3,t[2],f'补充完整的搬迁记录：4月1日从{a}到{b}，4月20日从{b}回到{a}，5月20日又从{a}到{b}。这段期间实际发生三次变更。',[cl(3,1,'office_transition',{'at':date(2026,4,1),'from':a,'to':b},{'kind':'DATE','at':date(2026,4,1)}),
            cl(3,2,'office_transition',{'at':date(2026,4,20),'from':b,'to':a},{'kind':'DATE','at':date(2026,4,20)}),
            cl(3,3,'office_transition',{'at':date(2026,5,20),'from':a,'to':b},{'kind':'DATE','at':date(2026,5,20)})])
        event(4,t[3],f'目前我仍以{b}为唯一主要办公城市。我参与“{pr}”项目，该项目办公室也位于{b}。',[cl(4,1,'primary_office_city',b,{'kind':'POINT','at':date(2026,8,5)}),
            cl(4,2,'participates_in',pr),cl(4,3,'project_office_city',b,subject=pr)])
        decision(1,'ADD','NEW_ASSERTION');decision(2,'SUPERSEDE','DIFFERENT_STATE_OBSERVATION',relation='EVOLUTION',targets=[f'{prefix}C11'])
        decision(3,'REVISE','INVALIDATE_UNSUPPORTED_SINGLE_SWITCH',relation='REFINES_TIMELINE',targets=[f'{prefix}D1'],secondary=['INVALIDATE_INFERENCE','ADD_INTERMEDIATE_EVENTS'])
        decision(4,'MERGE','CONFIRM_CURRENT_STATE',relation='EQUIVALENT',targets=[f'{prefix}C21'])
        cp(1,state('ACCEPTED',a),[q(1,1,'CURRENT_STATE','3月5日的唯一主要办公城市是哪座？','SCALAR',a,[1],valid_at=date(2026,3,5))])
        cp(2,state('ACCEPTED',b,time_knowledge={'change_count':'UNKNOWN'}),[q(2,2,'HISTORICAL_STATE',f'截至6月5日已知的信息，4月10日在{a}还是{b}办公？','UNKNOWN',None,[1,2],valid_at=date(2026,4,10),notes='UNJUSTIFIED_SINGLE_TRANSITION')])
        cp(3,state('ACCEPTED',b,time_knowledge={'change_count':3},invalidated=[f'{prefix}H1']),[q(3,3,'HISTORICAL_STATE',f'2026年4月10日主要办公城市是？','SCALAR',b,[3],valid_at=date(2026,4,10),notes='MULTIPLE_TRANSITIONS'),
            q(4,3,'HISTORICAL_STATE',f'2026年4月30日主要办公城市是？','SCALAR',a,[3],valid_at=date(2026,4,30),notes='MULTIPLE_TRANSITIONS'),
            q(5,3,'BITEMPORAL_STATE',f'如果只能使用截至6月5日已到达的证据，4月10日在哪办公？','UNKNOWN',None,[1,2],valid_at=date(2026,4,10),known_at=t[1],notes='AS_KNOWN_THEN')])
        cp(4,state('ACCEPTED',b,time_knowledge={'change_count':3},invalidated=[f'{prefix}H1']),[q(6,4,'EVENT_COUNT','这段期间共发生几次主要办公城市变更？','INTEGER',3,[3],notes='INVALIDATED_SINGLE_SWITCH'),
            q(7,4,'GRAPH_MULTI_HOP',f'{person}参与的“{pr}”项目办公室位于哪里？','SCALAR',b,[4],notes='PERSON_PROJECT_LOCATION_2HOP')])
    else:
        raise ValueError(cat)
    # attach class metadata based on scenario generation. Event claim annotations are the gold provenance claims.
    meta['evaluation_policy']={'knowledge_cutoff_is_strict':True,'refusal_marker':'UNKNOWN',
           'interval_end_convention':'[start, end) for effective states; uncertainty windows inclusive dates',
           'annotation_gold_source':'deterministic scenario authoring (NOT independently human-adjudicated)',
           'protected_history':'original event text and timestamps must remain immutable'}
    return meta


def main():
    OUT.mkdir(exist_ok=True)
    all_items=[mk_scenario(c,i) for c in ['S1','S2','S3','S4','S5','S6','S7'] for i in range(20)]
    for split in ['dev','validation','test']:
        path=OUT / f'{split}.jsonl'
        with path.open('w',encoding='utf-8') as f:
            for r in all_items:
                if r['split']==split: f.write(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n')
    # Design-only demonstration; absolutely no generated model predictions or fabricated metrics.
    counts=Counter((x['split'],x['category']) for x in all_items)
    m={'dataset_name':'TemporalMemory-Eval','version':VERSION,'created_on':'2026-10-15',
       'language':'zh-CN','synthetic':True,'review_status':'programmatically_derived_unreviewed',
       'split_counts':{s:{c:counts[(s,c)] for c in ['S1','S2','S3','S4','S5','S6','S7']} for s in ['dev','validation','test']},
       'totals':{'scenarios':len(all_items),'events':sum(len(r['events']) for r in all_items),
                 'checkpoints':sum(len(r['checkpoints']) for r in all_items),
                 'queries':sum(len(cp['queries']) for r in all_items for cp in r['checkpoints'])},
       'files':{}}
    for split in ['dev','validation','test']:
        p=OUT/f'{split}.jsonl'; m['files'][p.name]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),
              'scenarios':sum(1 for r in all_items if r['split']==split)}
    (ROOT/'manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (ROOT/'examples'/'S6_late_evidence_example.json').write_text(json.dumps(all_items[100],ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(m['totals'],ensure_ascii=False))

if __name__=='__main__': main()
