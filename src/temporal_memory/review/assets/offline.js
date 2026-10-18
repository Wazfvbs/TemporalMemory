"use strict";

const $ = (selector, root=document) => root.querySelector(selector);
const h = value => String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const json = value => JSON.stringify(value,null,2);
const date = value => value?String(value).replace("T"," "):"未知";
const chip = (value,color="") => `<span class="chip ${color}">${h(value)}</span>`;
const empty = (title,note="") => `<div class="empty"><strong>${h(title)}</strong>${h(note)}</div>`;
const raw = (value,label) => `<details class="details"><summary>${h(label)}</summary><pre>${h(json(value))}</pre></details>`;
const metric = (label,value,note,color="blue") => `<div class="metric"><div class="metric-label">${h(label)}<i class="metric-dot ${color}"></i></div><div class="metric-value">${h(value)}</div><div class="metric-note">${h(note)}</div></div>`;
const Counter = values => values.reduce((counts,key)=>(counts[key]=(counts[key]||0)+1,counts),{});
const S = {view:"approval",offline:true};
function toast(value){$("#toast").textContent=value;$("#toast").classList.add("visible");setTimeout(()=>$("#toast").classList.remove("visible"),3500);}
function showError(error){$("#error").textContent=error.message||String(error);$("#error").hidden=false;}
function download(value,filename){
  const url=URL.createObjectURL(new Blob([json(value)],{type:"application/json;charset=utf-8"}));
  const a=document.createElement("a");a.href=url;a.download=filename;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function render(){
  $("#content").innerHTML=Approval.view();Approval.wire();
  history.replaceState(null,"","#"+new URLSearchParams({item:Approval.item()}));
}
document.addEventListener("click",async event=>{const button=event.target.closest("button");if(!button)return;try{await Approval.handleClick(button)}catch(error){showError(error)}});
window.addEventListener("hashchange",()=>{Approval.setItem(new URLSearchParams(location.hash.slice(1)).get("item"));render();});

async function boot(){
  try{
    const embedded=JSON.parse($("#embedded-review").textContent);
    const bytes=Uint8Array.from(atob(embedded.report_base64),c=>c.charCodeAt(0));
    let verified=false;
    if(globalThis.crypto?.subtle){
      const digest=await crypto.subtle.digest("SHA-256",bytes);
      const actual=[...new Uint8Array(digest)].map(n=>n.toString(16).padStart(2,"0")).join("");
      if(actual!==embedded.report_sha256)throw Error("随包报告校验不一致，请向提供者索取原包。");verified=true;
    }
    const report=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
    if(report.archive_sha256!==embedded.archive_sha256||report.formal_approval!==false||report.changes_track_a!==false||report.split!=="dev")throw Error("报告来源或审批范围不符。");
    await Approval.load({...embedded,report,distribution_mode:"offline"});
    Approval.setItem(new URLSearchParams(location.hash.slice(1)).get("item"));render();
    $("#offline-status p").textContent=`完全离线 · ${report.items.length} 个审核单位 · ${verified?"随包报告 SHA256 已校验":"报告校验值随包提供，本浏览器未执行 SHA256 校验"}。代码与源包哈希仅反映打包时核对结果，不读取工程最新文件。`;
  }catch(error){showError(error);$("#offline-status p").textContent="无法读取随包报告；页面没有调用任何外部服务。";}
}
boot();
