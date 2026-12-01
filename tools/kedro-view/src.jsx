import React, {useEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import KedroViz from '@quantumblack/kedro-viz';
import '@quantumblack/kedro-viz/lib/styles/styles.min.css';

function Architecture() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {fetch('/api/rebuild/diagnostics/kedro').then(r => {
    if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json();
  }).then(setData).catch(e => setError(String(e)));}, []);
  return <><header style={{padding: '14px 24px', fontFamily:'system-ui', background:'#f8fafc', borderBottom:'1px solid #ddd'}}>
    <a href="/?backend=next">返回工作台</a> · Kedro-Viz 架构对照 · 声明的模块依赖，不代表某次执行
  </header>{error ? <p role="alert">{error}</p> : data ? <div style={{height:'calc(100vh - 52px)'}}>
    <KedroViz data={data} options={{theme:'light', display:{globalNavigation:false, exportBtn:true}}}/>
  </div> : <p>正在载入模块描述…</p>}</>;
}
createRoot(document.getElementById('root')).render(<Architecture/>);
