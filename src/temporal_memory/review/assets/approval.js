"use strict";

// AI recommendations are immutable. User edits live in a separate browser draft.
const Approval = (() => {
  const D = {pass:"通过",revise:"需修订",defer:"暂缓",pending:"未决定"};
  const K = {query:"查询协议",native:"候选动作",state:"状态单位"};
  const C = {pass:"teal",revise:"amber",defer:"purple",pending:""};
  const A = {data:null,item:"",kind:"all",decision:"all",progress:"all",search:"",entries:{},storageFailed:false,reviewer:""};
  const selected = () => A.data?.report.items.find(i=>i.id===A.item);
  const storageKey = () => "temporalmemory.approval."+A.data.report_sha256;
  const reviewed = () => Object.values(A.entries).filter(e=>e.confirmed).length;
  const envelope = () => ({format:"temporalmemory-review-decisions-v1",report_id:A.data.report.report_id,
    report_sha256:A.data.report_sha256,archive_sha256:A.data.report.archive_sha256,
    exported_at:new Date().toISOString(),review_only:true,formal_approval:false,changes_track_a:false,
    identity_note:"用户在本机填写，未验证身份；不是独立人工审核证明。",entries:Object.values(A.entries)});

  function validateDraft(value) {
    if(!value || value.format!=="temporalmemory-review-decisions-v1" || value.report_id!==A.data.report.report_id ||
      value.report_sha256!==A.data.report_sha256 || value.archive_sha256!==A.data.report.archive_sha256 ||
      value.review_only!==true || value.formal_approval!==false || value.changes_track_a!==false || !Array.isArray(value.entries) || value.entries.length>A.data.report.items.length)
      throw Error("审批草稿与当前报告版本/源包不匹配，或不是仅供审阅的导出文件。");
    const result={},known=new Map(A.data.report.items.map(i=>[i.id,i]));
    for(const entry of value.entries){
      const item=known.get(entry?.item_id);
      if(!item || result[entry.item_id] || !Object.hasOwn(D,entry.decision) || !["yes","no","undecided"].includes(entry.eligibility) ||
        typeof entry.confirmed!=="boolean" || typeof entry.updated_at!=="string" || !Number.isFinite(Date.parse(entry.updated_at)) ||
        ["reason","correction","reviewer"].some(k=>typeof entry[k]!=="string"||entry[k].length>(k==="reviewer"?120:10000)) ||
        (item.kind!=="query" && entry.eligibility!=="undecided") ||
        (entry.confirmed && (entry.decision==="pending" || !entry.reason.trim() || !entry.reviewer.trim())))
        throw Error("草稿存在未知、重复或不完整的审批条目；未导入任何内容。");
      result[entry.item_id]={item_id:entry.item_id,decision:entry.decision,eligibility:entry.eligibility,
        reason:entry.reason,correction:entry.correction,reviewer:entry.reviewer,confirmed:entry.confirmed,updated_at:entry.updated_at};
    }
    return result;
  }
  function persist(){
    try{localStorage.setItem(storageKey(),JSON.stringify(envelope()));A.storageFailed=false;}
    catch{A.storageFailed=true;toast("浏览器未能保存审批草稿，请立即导出，避免关闭页面丢失。");}
  }
  async function load(embedded){
    A.data=embedded || await api("/api/approval");
    try{const local=localStorage.getItem(storageKey());A.entries=local?validateDraft(JSON.parse(local)):{};}
    catch(error){A.entries={};if(error.name==="SecurityError"){A.storageFailed=true;toast("浏览器不允许本地保存，请在审阅后导出 JSON 备份。");}else toast("本机草稿未通过版本或格式检查，未自动载入；原存储未覆盖。");}
    A.reviewer=Object.values(A.entries).sort((a,b)=>b.updated_at.localeCompare(a.updated_at)).find(e=>e.reviewer)?.reviewer||"";
    if(!selected())A.item=A.data.report.items[0]?.id||"";
  }
  function setItem(value){if(A.data?.report.items.some(i=>i.id===value))A.item=value;}
  function filtered(){return A.data.report.items.filter(i=>(A.kind==="all"||i.kind===A.kind)&&
    (A.decision==="all"||i.ai_decision===A.decision)&&
    (A.progress==="all"||(A.progress==="done")===!!A.entries[i.id]?.confirmed)&&
    (!A.search||[i.unit_id,i.title,i.ai_reason,i.category].join(" ").toLowerCase().includes(A.search.toLowerCase())));}
  function refreshProgress(){
    const counter=document.querySelector("#approval-reviewed-count");if(counter)counter.textContent=reviewed();
    const current=document.querySelector("#approval-draft-status");if(current)current.textContent=A.storageFailed?"仅保存在内存，请立即导出":A.entries[A.item]?.confirmed?"已标记本项审阅；正式批准状态未变":"修改已存本机草稿，尚未标记审阅";
  }
  function saveEntry(confirm=false){
    const form=document.querySelector("#approval-form");if(!form||!selected())return false;
    const f=new FormData(form),entry={item_id:A.item,decision:String(f.get("decision")),eligibility:String(f.get("eligibility")||"undecided"),
      reason:String(f.get("reason")||"").trim(),correction:String(f.get("correction")||"").trim(),reviewer:String(f.get("reviewer")||"").trim(),confirmed:confirm,updated_at:new Date().toISOString()};
    if(confirm&&(entry.decision==="pending"||!entry.reason||!entry.reviewer)){toast("请选择结论，并填写你的理由和审阅者名称。");return false;}
    A.entries[entry.item_id]=entry;A.reviewer=entry.reviewer;persist();refreshProgress();return true;
  }
  function evidenceView(item){
    return `<details class="approval-evidence" open><summary>可见原始证据 · ${item.source_events.length} 条</summary>${item.source_events.map(e=>`<article><div class="finding-meta">${h(e.event_id)} · ${h(date(e.recorded_at))}</div><p>${h(e.text)}</p></article>`).join("")}</details>`;
  }
  function detailView(item){
    if(!item)return empty("没有匹配的审核单位","调整筛选条件后继续。");
    const e=A.entries[item.id]||{},decision=e.decision||"pending";
    return `<div class="approval-detail-head"><div class="tag-row">${chip(K[item.kind],"blue")}${chip(item.category,"outline")}${chip("AI 建议 · "+D[item.ai_decision],C[item.ai_decision])}</div><p class="finding-meta">${h(item.unit_id)}</p><h2>${h(item.title)}</h2><div class="tag-row"><button class="button small" data-approval-trace>${A.data.distribution_mode==="offline"?"展开随包结果 ↓":"查看原执行链路 ↗"}</button><span class="subtle">${item.kind==="query"?"拟适用建议："+(item.recommend_track_a?"可评价限定范围":"暂不纳入主实验"):"逐项意见不解除总体评分门槛"}</span></div>${referenceSummary(item)}</div>
      <div class="approval-detail-body">${A.data.user_ratification?`<div class="inline-note blue">用户已通过会话采纳本项 AI 建议：<b>${h(D[item.ai_decision])}</b>。下方表单可提出后续修改，不会覆盖已记录裁定。</div>`:""}<div class="approval-ai"><div class="tag-row"><strong>我的审核意见</strong>${chip("AI 辅助 · 非独立盲审","outline")}</div><p>${h(item.ai_reason)}</p><div class="inline-note blue"><b>建议处理：</b>${h(item.suggested_change)}</div></div>
      <form id="approval-form" class="approval-form"><div class="tag-row"><h3>你的审批与修改</h3><span id="approval-draft-status" class="subtle">${e.confirmed?"已标记本项审阅；正式批准状态未变":e.updated_at?"已保存本机草稿":"尚未填写"}</span></div>
      <div class="form-row"><label>你的结论<select name="decision">${Object.entries(D).reverse().map(([v,l])=>`<option value="${v}" ${decision===v?"selected":""}>${l}</option>`).join("")}</select></label><label>审阅者（本机填写）<input name="reviewer" maxlength="120" value="${h(e.reviewer||A.reviewer||"用户")}" required></label></div>
      ${item.kind==="query"?`<label>你建议的主实验适用范围<select name="eligibility"><option value="undecided">尚未决定</option><option value="yes" ${e.eligibility==="yes"?"selected":""}>建议纳入限定范围</option><option value="no" ${e.eligibility==="no"?"selected":""}>建议不纳入，保留诊断</option></select></label>`:""}
      <label>你的判断理由<textarea name="reason" maxlength="10000" rows="3" placeholder="可以同意我的依据，也可写明不同判断及证据。">${h(e.reason||"")}</textarea></label>
      <label>建议修改内容<textarea name="correction" maxlength="10000" rows="3" placeholder="例如：修改旁路标注、明确时间边界、补充可接受证据；不会直接改写源数据。">${h(e.correction||"")}</textarea></label>
      <div class="toolbar"><button type="button" class="button" data-approval-adopt>采用 AI 建议作为草稿</button><button type="submit" class="button primary">标记本项已审阅</button><button type="button" class="button" data-approval-save-next>保存并下一项 →</button></div>
      <p class="subtle" style="margin-top:10px">输入自动保存为草稿；标记已审阅需要结论和理由。以上均不修改 Track A、gold 或旧评分，请导出后交接。</p></form>
      ${evidenceView(item)}${raw(item.original,"原始待审标注 / 查询参考（只读）")}<div id="approval-observed">${raw(item.observed,"已保存执行结果（事后开发审查，非盲审）")}</div></div>`;
  }
  function referenceSummary(item){
    if(item.kind!=="query")return "";
    const original=item.original,expected=original.expected,value=expected.value===null?"UNKNOWN":Array.isArray(expected.value)?expected.value.join("、"):typeof expected.value==="object"?JSON.stringify(expected.value):String(expected.value);
    return `<div class="inline-note blue"><b>待审核参考答案：</b>${h(value)} <span class="mono">${h(expected.answer_kind)}</span><br><b>获知截止：</b>${h(date(original.known_as_of))}<br><b>事实日期：</b>${h(original.valid_at||"未指定，评价当时最新认知")}<br><b>只考虑这些原文：</b>${item.source_events.map(e=>h(e.event_id)).join("、")}<br>通过表示题目和参考成立，不表示 Ours 回答正确；后续原文不能用于此题。</div>`;
  }
  function view(){
    if(!A.data)return empty("尚无 AI 审批报告","报告不会由页面调用模型自动生成。");
    const r=A.data.report,items=filtered(),counts=Counter(r.items.map(i=>i.ai_decision));
    if(!items.some(i=>i.id===A.item))A.item=items[0]?.id||"";
    const item=selected();
    const metrics=`<div class="metrics">${metric("已逐项 AI 审核",r.items.length,"38 查询 · 29 候选动作 · 14 状态单位","blue")}${metric("建议通过",counts.pass||0,"表示限定参考成立，不表示运行正确","teal")}${metric("建议修订",counts.revise||0,"先改协议或标注，不直接改算法","amber")}${metric("建议暂缓",counts.defer||0,"保留研究场景，缺口不删样本","purple")}</div>`;
    const intro=`<section class="panel approval-summary"><div class="panel-head"><div><h2>AI 审批报告 · 待你修改</h2><p>${h(r.summary)}</p></div><span class="chip blue">已标记审阅 <b id="approval-reviewed-count">${reviewed()}</b> / ${r.items.length}</span></div><div class="panel-body"><div class="toolbar"><button class="button small" data-approval-export>↓ 导出我的审批</button><button class="button small" data-approval-import>↑ 导入审批草稿</button><button class="button small" data-approval-original>↓ 原始 AI 报告</button><input id="approval-import-file" type="file" accept=".json,application/json" hidden></div><div class="inline-note ${A.data.source_matches?"blue":"red"}">${A.data.source_matches?(A.data.distribution_mode==="offline"?"打包时原包和审核依据核对通过；本包不读取工程最新文件。":"原包和审核依据已核对。"):"审核依据已发生变化，需要重新核对，当前报告可能过时。"} 共有 ${r.recommended_track_a_queries.length} 个查询获得限定范围适用建议；${A.data.user_ratification?"限定答案范围已获用户采纳，正式实验仍未批准":"正式批准仍为 0"}。报告固定基于 ${h(r.scope.observed_run)}，不随运行下拉框重算。</div><div class="tag-row">${r.gates.map(g=>chip(g.name+" · "+D[g.decision],C[g.decision])).join("")}</div><details class="approval-findings"><summary>查看 ${r.findings.length} 项总体问题与建议</summary>${r.findings.map(f=>`<article><div class="tag-row">${chip(f.id,f.severity==="high"?"red":"amber")}<strong>${h(f.title)}</strong></div><p>${h(f.evidence)}</p><p><b>建议：</b>${h(f.proposal)}</p><div class="tag-row">${f.related_units.map(uid=>{const target=r.items.find(i=>i.unit_id===uid||i.unit_id.startsWith(uid+":"));return target?`<button class="link-button" data-approval-jump="${h(target.id)}">${h(uid)} →</button>`:`<span class="mono subtle">${h(uid)}</span>`}).join("")}</div></article>`).join("")}</details><details class="details"><summary>审核范围与完整性</summary><p>${r.limitations.map(h).join("<br>")}</p><p class="mono">报告 SHA256：${h(A.data.report_sha256)}</p>${A.data.source_integrity.map(f=>`<div class="finding-meta">${f.matches?"✓":"!"} ${h(f.file)}</div>`).join("")}</details></div></section>`;
    const toolbar=`<div class="panel-body toolbar approval-filters"><input id="approval-search" aria-label="搜索审批条目" placeholder="搜索编号、问题或审核理由…" value="${h(A.search)}"><select id="approval-kind" aria-label="审核对象"><option value="all">全部审核对象</option>${Object.entries(K).map(([v,l])=>`<option value="${v}" ${A.kind===v?"selected":""}>${l}</option>`).join("")}</select><select id="approval-decision" aria-label="AI 建议"><option value="all">全部 AI 建议</option>${["pass","revise","defer"].map(v=>`<option value="${v}" ${A.decision===v?"selected":""}>${D[v]}</option>`).join("")}</select><select id="approval-progress" aria-label="你的审阅进度">${[["all","全部进度"],["todo","待你审阅"],["done","已标记审阅"]].map(([v,l])=>`<option value="${v}" ${A.progress===v?"selected":""}>${l}</option>`).join("")}</select><span class="subtle">${items.length} 项</span></div>`;
    const list=`<aside class="approval-list" aria-label="逐项审核列表">${items.map(i=>`<button class="approval-row ${i.id===A.item?"active":""}" data-approval-item="${h(i.id)}"><div class="tag-row">${chip(K[i.kind],"outline")}${chip(D[i.ai_decision],C[i.ai_decision])}<small>${A.entries[i.id]?.confirmed?"✓ 已审阅":"待审阅"}</small></div><div class="finding-meta">${h(i.unit_id)}</div><strong>${h(i.title)}</strong></button>`).join("")||empty("没有匹配条目")}</aside>`;
    return ratificationView()+metrics+intro+`<section class="panel approval-workspace" id="approval-workspace">${toolbar}<div class="approval-columns">${list}<article class="approval-detail">${detailView(item)}</article></div></section>`;
  }
  function ratificationView(){
    const adopted=A.data?.user_ratification;if(!adopted)return "";
    const results=adopted.retrospective_results;
    const rows=results?Object.entries(results.runs).map(([run,data])=>`<tr><td><strong>${h(run)}</strong><br><small>${data.execution_mode==="live"?"真实服务已保存输出":"人工结构化 / Mock"}</small></td>${["B0","B2","Ours","Ours_no_path_time"].map(v=>{const a=data.variants[v].approved_answer_metrics?.accuracy;return `<td>${a?`${a.numerator}/${a.denominator}`:"尚无预测"}</td>`}).join("")}</tr>`).join(""):"";
    return `<section class="panel approval-summary" id="ratification-summary"><div class="panel-head"><div><h2>用户裁定已记录 · ${adopted.adopted_unit_count} 项建议已采纳</h2><p>保留通过 / 需修订 / 暂缓；不是把全部单位改为通过。${adopted.approved_query_count} 个查询只批准限定答案与拒答评价，原生动作 F1、完整状态指标和付费正式实验仍未批准。</p></div>${chip("会话明确采纳 · 非独立盲审","teal")}</div><div class="panel-body"><p class="subtle">${h(adopted.adjudication.review_date)} · ${h(adopted.adjudication.authorization_text)}</p><div class="toolbar" style="margin-top:10px"><button class="button small" data-export-ratification>↓ 用户裁定 JSON</button></div></div>${results?`<div class="table-scroll"><table class="stat-table"><thead><tr><th>旧输出离线复评 · ${adopted.approved_query_count} 题</th><th>B0</th><th>B2</th><th>Ours</th><th>时间消融</th></tr></thead><tbody>${rows}</tbody></table></div><div class="panel-foot">事后审核的 dev 复评，不是正式实验；新增模型调用 0。未按分数删题，原 38 题诊断和全 dev 304 单位继续保留。证据 P/R/F1 待替代充分集审核，未计入批准指标。</div>`:`<div class="panel-foot">限定范围已冻结，离线复评报告尚未生成。</div>`}</section>`;
  }
  function wire(){
    if(S.view!=="approval"||!A.data)return;
    const list=document.querySelector(".approval-list"),row=list?.querySelector(".active");
    if(row&&(row.getBoundingClientRect().top<list.getBoundingClientRect().top||row.getBoundingClientRect().bottom>list.getBoundingClientRect().bottom))list.scrollTop+=row.getBoundingClientRect().top-list.getBoundingClientRect().top-list.clientHeight/2+row.clientHeight/2;
    for(const [id,key]of [["approval-kind","kind"],["approval-decision","decision"],["approval-progress","progress"]])document.getElementById(id)?.addEventListener("change",e=>{A[key]=e.target.value;render()});
    document.getElementById("approval-search")?.addEventListener("input",e=>{const p=e.target.selectionStart;A.search=e.target.value;render();const el=document.getElementById("approval-search");el.focus();el.setSelectionRange(p,p)});
    const form=document.getElementById("approval-form");
    form?.addEventListener("input",()=>saveEntry(false));
    form?.addEventListener("change",()=>saveEntry(false));
    form?.addEventListener("submit",e=>{e.preventDefault();if(saveEntry(true)){render();toast("已标记本项审阅；正式批准状态没有变化。")}});
    document.getElementById("approval-import-file")?.addEventListener("change",async e=>{
      try{const file=e.target.files[0];if(!file)return;if(file.size>2_000_000)throw Error("审批草稿超过 2 MB。");
        const incoming=validateDraft(JSON.parse(await file.text()));A.entries={...A.entries,...incoming};persist();render();toast("已合并导入的审批草稿，原始 AI 报告和批准状态未变。");
      }catch(error){showError(error)}
    });
  }
  async function handleClick(b){
    if(!A.data)return false;
    if(b.hasAttribute("data-export-ratification")){download(A.data.user_ratification,"temporalmemory-user-ratification.json");return true;}
    if(b.dataset.approvalItem||b.dataset.approvalJump){if(b.dataset.approvalJump){A.kind="all";A.decision="all";A.progress="all";A.search="";}setItem(b.dataset.approvalItem||b.dataset.approvalJump);render();return true;}
    if(b.hasAttribute("data-approval-export")||(b.id==="export-notes"&&S.view==="approval")){download(envelope(),"temporalmemory-approval-draft.json");return true;}
    if(b.hasAttribute("data-approval-original")){download(A.data.report,"temporalmemory-ai-review-v1.json");return true;}
    if(b.hasAttribute("data-approval-import")){document.getElementById("approval-import-file").click();return true;}
    if(b.hasAttribute("data-approval-adopt")){
      const i=selected(),f=document.getElementById("approval-form");f.elements.decision.value=i.ai_decision;
      if(f.elements.eligibility)f.elements.eligibility.value=i.recommend_track_a?"yes":"no";
      f.elements.reason.value=i.ai_reason;f.elements.correction.value=i.suggested_change;saveEntry(false);toast("已填入草稿，可继续修改；尚未标记审阅。");return true;
    }
    if(b.hasAttribute("data-approval-save-next")){if(saveEntry(true)){const list=filtered(),at=list.findIndex(i=>i.id===A.item);A.item=list[(at+1)%Math.max(1,list.length)]?.id||A.item;render();toast("已保存本项审阅意见。")}return true;}
    if(b.hasAttribute("data-approval-trace")){
      if(A.data.distribution_mode==="offline"){const container=document.getElementById("approval-observed");container.querySelector("details").open=true;container.scrollIntoView({block:"center",behavior:"smooth"});return true;}
      const item=selected(),t=item.target;if(!S.manifest.runs.some(r=>r.id===t.run)){toast("本机缺少该冻结运行；原始证据仍可在报告中查看。");return true;}
      S.view="scene";S.scene=t.scene;S.event=t.event||"";S.query=t.query||"";S.tab=t.tab;S.checkpoint="";
      if(S.run!==t.run)await loadRun(t.run);else await loadScene(t.scene);return true;
    }
    return false;
  }
  return {load,view,wire,handleClick,setItem,item:()=>A.item,ratification:()=>A.data?.user_ratification,validateDraft};
})();
