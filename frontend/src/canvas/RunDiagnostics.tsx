import {useEffect, useMemo, useState} from 'react';
import {ReactFlow, Background, Controls, type Node, type Edge} from '@xyflow/react';
import {apiNext, NextApiError} from './nextApi';
import type {ObservationsResponse as Trace, ArchitectureResponse as Architecture} from './next-contracts';
import './diagnostics.css';

const stateText:Record<string,string> = {running:'运行中', completed:'执行完成', failed:'执行失败', incomplete:'结束信息未记录'};

export default function RunDiagnostics({runId}:{runId:string}) {
  const [trace, setTrace] = useState<Trace|null>(null);
  const [architecture, setArchitecture] = useState<Architecture|null>(null);
  const [selectedSpanId, setSelectedSpanId] = useState<string|null>(null);
  const [module, setModule] = useState<string|null>(null);
  const [input, setInput] = useState<unknown>(null);
  const [output, setOutput] = useState<unknown>(null);
  const [error, setError] = useState('');
  const [view, setView] = useState<'run'|'architecture'>('run');
  const spans=trace?.spans ?? [];
  const selected=spans.find(span=>span.span_id===selectedSpanId) ?? null;
  useEffect(() => {void apiNext<Architecture>('/diagnostics/architecture').then(setArchitecture).catch(e=>setError(String(e)));}, []);
  useEffect(() => {
    setTrace(null); setSelectedSpanId(null); setModule(null); setError('');
    if (!runId) return;
    let active=true; let timer:ReturnType<typeof setTimeout>; let terminalPolls=0;
    async function poll() {
      try {
        const value=await apiNext<Trace>(`/runs/${encodeURIComponent(runId)}/observations`);
        if (!active) return;
        setTrace(value); setError('');
        const terminal=!['queued','running'].includes(value.run_state);
        if (terminal) terminalPolls++;
        if (!terminal || (terminalPolls<3 && (!value.spans.length || value.spans.some(s=>!s.ended_at)))) timer=setTimeout(poll,750);
      } catch(e) {
        if (active) {
          setError(String(e));
          if (!(e instanceof NextApiError) || e.status >= 500) timer=setTimeout(poll,1500);
        }
      }
    }
    void poll(); return ()=>{active=false;clearTimeout(timer);};
  },[runId]);
  useEffect(()=>{
    let active=true; setInput(null);setOutput(null);
    async function read(ref:string|null|undefined) {return ref ? apiNext<unknown>(`/runs/${encodeURIComponent(runId)}/artifacts/${ref}`):null;}
    if(selected) void Promise.all([read(selected.input_ref), read(selected.output_ref)]).then(([a,b])=>{if(active){setInput(a);setOutput(b);}}).catch(e=>{if(active)setError(String(e));});
    return ()=>{active=false;};
  },[selectedSpanId,selected?.input_ref,selected?.output_ref,runId]);
  const graph=useMemo(()=>{
    const items=architecture?.modules ?? [];
    const nodes:Node[]=items.map((item,index)=>{
      const rows=spans.filter(s=>s.name.startsWith(item.id+'.'));
      const status=rows.some(s=>s.status==='failed')?'failed':rows.some(s=>s.status==='incomplete')?'incomplete':rows.some(s=>s.status==='running')?'running':rows.length?'completed':'unrecorded';
      return {id:item.id,width:215,height:95,position:{x:(index%4)*245,y:Math.floor(index/4)*135},data:{label:<div><strong>{item.id} · {item.name}</strong><p>{view==='architecture'?item.description:rows.length?`${rows.length} 次调用 · ${stateText[status]}`:'没有独立调用记录'}</p></div>},style:{width:215,height:95,borderColor:status==='failed'?'#b45309':status==='running'?'#2563eb':'#cbd5e1',background:module===item.id?'#eff6ff':'white'}};
    });
    const pairs=view==='architecture' ? architecture?.connections ?? [] : spans.flatMap(s=>{
      const parent=spans.find(p=>p.span_id===s.parent_span_id);
      return parent && parent.name[0]!==s.name[0]?[{source:parent.name[0],target:s.name[0]}]:[];
    });
    const edges:Edge[]=[...new Map(pairs.map(e=>[`${e.source}-${e.target}`,{id:`${e.source}-${e.target}`,...e,animated:false,label:view==='architecture'?'依赖':'实际调用',style:{stroke:'#94a3b8'}}])).values()];
    return {nodes,edges};
  },[architecture,spans,module,view]);
  const phoenixUrl=trace?.phoenix_url && /^https?:\/\//.test(trace.phoenix_url)?trace.phoenix_url:null;
  return <section className="run-diagnostics glass">
    <div className="diagnostic-toolbar"><h2>开发诊断</h2><button onClick={()=>setView(view==='run'?'architecture':'run')}>{view==='run'?'查看模块依赖':'查看本次调用'}</button><a href="/diagnostics/kedro/" target="_blank" rel="noreferrer">Kedro-Viz 对照 ↗</a>{phoenixUrl&&<a href={phoenixUrl} target="_blank" rel="noreferrer">Phoenix ↗</a>}</div>
    <p>{view==='run'?'真实调用记录；点击模块展开。连线表示调用关系，不推测数据依赖。':'声明的架构关系；不能作为某次执行的证据。'}</p>
    {runId&&<div className="diagnostic-identifiers">运行：{runId}<br/>Trace：{spans[0]?.trace_id || '未记录'} · {trace?.export_enabled?'已启用 OTLP 导出（接收状态需在 Phoenix 核对）':'本地记录'}{spans[0]&&<button onClick={()=>void navigator.clipboard.writeText(spans[0].trace_id).catch(e=>setError(String(e)))}>复制 Trace ID</button>}</div>}
    {error&&<p role="alert">{error}</p>}
    <div className="diagnostic-map"><ReactFlow nodes={graph.nodes} edges={graph.edges} fitView nodesDraggable={false} nodesConnectable={false} onNodeClick={(_,node)=>setModule(module===node.id?null:node.id)}><Background/><Controls/></ReactFlow></div>
    <div className="diagnostic-body"><div className="diagnostic-calls"><h3>{module?`${module} 模块调用`:'全部调用'} <button onClick={()=>setModule(null)}>全部</button></h3>
      {!spans.length&&<p>{runId?'此运行未记录追踪，或仍在排队。旧运行不会自动补造记录。':'执行一次写入或查询后查看。'}</p>}
      {spans.filter(s=>!module||s.name.startsWith(module+'.')).map(s=><button className={'diagnostic-call '+(selectedSpanId===s.span_id?'selected':'')} key={s.span_id} onClick={()=>setSelectedSpanId(s.span_id)}><strong>{s.name}</strong><span>{stateText[s.status]||s.status} · {s.duration_ms==null?'耗时未记录':`${s.duration_ms.toFixed(1)} ms`}</span><small>{s.started_at}</small></button>)}
    </div><div className="diagnostic-detail">{selected?<><h3>{selected.name}</h3><p>调用：{selected.span_id}<br/>父调用：{selected.parent_span_id||'根调用'}</p>{selected.error&&<p role="alert">{selected.error}</p>}{selected.model_call&&<details><summary>实际模型调用指标</summary><pre>{JSON.stringify(selected.model_call,null,2)}</pre></details>}<details open><summary>输入 · {selected.input_ref?.slice(0,12)||'未记录'}</summary><pre>{input===null?'未记录 / 正在读取':JSON.stringify(input,null,2)}</pre></details><details open><summary>输出 · {selected.output_ref?.slice(0,12)||'未记录'}</summary><pre>{output===null?'未记录 / 正在读取':JSON.stringify(output,null,2)}</pre></details></>:<p>选择一次调用，核对输入、输出与错误。执行完成不代表业务答案正确。</p>}</div></div>
  </section>;
}
