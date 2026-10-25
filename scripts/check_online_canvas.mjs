// Dedicated Chrome CDP + default Mock API; no real model calls.
import fs from "node:fs/promises";
const base = process.argv[2] || "http://127.0.0.1:5173";
const port = process.argv[3] || "9231";
const folder = "runs/online-ui-qa";
await fs.mkdir(folder, {recursive: true});
const target = await fetch("http://127.0.0.1:" + port + "/json/new?about:blank", {method: "PUT"}).then(r => r.json());
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {ws.onopen = resolve; ws.onerror = reject;});
let seq = 0, interruptedPost = false, interruptedStream = false;
const pending = new Map(), checks = [], errors = [], requests = [];
ws.onmessage = e => {
  const data = JSON.parse(e.data);
  if (data.id) {
    const task = pending.get(data.id); pending.delete(data.id);
    data.error ? task.reject(Error(JSON.stringify(data.error))) : task.resolve(data.result);
  }
  if (data.method === "Runtime.exceptionThrown") errors.push(data.params);
  if (data.method === "Network.requestWillBeSent") requests.push(data.params.request);
  if (data.method === "Fetch.requestPaused") {
    const {requestId, request} = data.params;
    if (/\/messages$/.test(request.url) && request.method === "POST" && !interruptedPost) {
      // Server has accepted the message; lose only its HTTP response.
      interruptedPost = true;
      void call("Fetch.failRequest", {requestId, errorReason: "ConnectionClosed"});
    } else if (/\/events$/.test(request.url) && !interruptedStream) {
      interruptedStream = true;
      void call("Fetch.failRequest", {requestId, errorReason: "ConnectionClosed"});
    } else void call("Fetch.continueRequest", {requestId});
  }
};
const call = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++seq; pending.set(id, {resolve, reject}); ws.send(JSON.stringify({id, method, params}));
});
const evaluate = async expression => {
  const r = await call("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails));
  return r.result.value;
};
const delay = ms => new Promise(r => setTimeout(r, ms));
const until = async expression => {
  for (let i = 0; i < 150; i++) {if (await evaluate("Boolean(" + expression + ")")) return; await delay(100);}
  throw Error("Timed out: " + expression);
};
const check = async (name, expression) => {
  if (!await evaluate(expression)) throw Error("Failed: " + name);
  checks.push(name);
};
const clickExpr = async expression => {
  const box = await evaluate("(()=>{const e=" + expression + ";if(!e)throw Error('Missing target');e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()");
  await call("Input.dispatchMouseEvent", {type: "mousePressed", ...box, button: "left", clickCount: 1});
  await call("Input.dispatchMouseEvent", {type: "mouseReleased", ...box, button: "left", clickCount: 1});
};
const click = selector => clickExpr("document.querySelector(" + JSON.stringify(selector) + ")");
const button = text => clickExpr("[...document.querySelectorAll('button')].find(e=>e.textContent.trim()===" + JSON.stringify(text) + ")");
const input = (selector, value) => evaluate("(()=>{const e=document.querySelector(" + JSON.stringify(selector) + ");const p=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(p,'value').set.call(e," + JSON.stringify(value) + ");e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));})()");
const screen = async name => {
  await delay(350);
  const r = await call("Page.captureScreenshot", {format: "png", captureBeyondViewport: false});
  await fs.writeFile(folder + "/" + name + ".png", Buffer.from(r.data, "base64"));
};
const local = value => {
  const d = new Date(value);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 23);
};
const setting = async (selector, value) => {
  await click('[aria-label="打开设置"]');
  await input(selector, value);
  await click('[aria-label="关闭设置"]');
};
const write = async (text, count) => {
  await input('textarea[aria-label="输入新的记忆"]', text);
  await until("!document.querySelector('[aria-label=\"发送到后端\"]').disabled");
  await click('[aria-label="发送到后端"]');
  await until("[...document.querySelectorAll('button')].some(e=>e.textContent==='重试原请求'&&!e.disabled) || document.querySelector('.processing-header strong')?.textContent==='处理完成'");
  if (await evaluate("[...document.querySelectorAll('button')].some(e=>e.textContent==='重试原请求')")) await button("重试原请求");
  await until("document.querySelector('.processing-header strong')?.textContent==='处理完成' && document.querySelectorAll('.memory-node').length===" + count);
};
try {
  await call("Page.enable"); await call("Runtime.enable"); await call("Network.enable");
  await call("Fetch.enable", {patterns: [
    {urlPattern: "*/api/sessions/*/messages", requestStage: "Response"},
    {urlPattern: "*/api/runs/*/events", requestStage: "Request"},
  ]});
  await call("Emulation.setDeviceMetricsOverride", {width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false});
  await call("Page.navigate", {url: base + "/?app=live"});
  await until("document.querySelector('[aria-label=\"新建会话\"]') && !document.querySelector('[aria-label=\"新建会话\"]').disabled");
  await click('[aria-label="打开设置"]');
  await clickExpr("[...document.querySelectorAll('.toggle-row')].find(e=>e.textContent.includes('显示历史联调会话')).querySelector('input')");
  await click('[aria-label="关闭设置"]');
  await click('[aria-label="新建会话"]');
  await input('[aria-label="会话名称"]', "联调验收（Mock） " + Date.now());
  await check("Live mode disabled unless backend explicitly enables it", "document.querySelector('option[value=\"live\"]').disabled");
  await input('[aria-label="执行模式"]', "mock");
  await button("创建会话");
  await until("!document.querySelector('.online-session-dialog') && localStorage.getItem('tm-online-session-v1')");
  const sid = await evaluate("localStorage.getItem('tm-online-session-v1')");
  await setting('[aria-label="消息参照时间"]', local(Date.now() - 2 * 86400000));
  await write("我现在住北京。", 1);
  await check("Backend status is rendered without simulated person", "document.body.textContent.includes('最新已知 · 有支持') && !document.body.textContent.includes('林舟')");
  const cutoff = (await fetch(base + "/api/health").then(r => r.json())).server_time;
  await clickExpr("[...document.querySelectorAll('.react-flow__node')].find(e=>e.textContent.includes('北京'))");
  await check("Original evidence and storage/state separation", "document.body.textContent.includes('来源原文') && document.body.textContent.includes('本次视图的共享裁定') && document.body.textContent.includes('我现在住北京。')");
  await screen("01-evidence");
  await click('[aria-label="关闭详情"]');
  await click('.processing-header .text-link');
  await check("Expandable real event artifacts", "document.querySelector('.online-event')?.textContent.includes('#') && document.querySelectorAll('.online-stage').length>5");
  await button("暂停展示"); await button("上一步");
  await check("Playback pause does not claim backend pause", "document.body.textContent.includes('仅控制浏览，不暂停后端执行')");
  await screen("02-events");
  await click('.processing-header .text-link');
  await setting('[aria-label="消息参照时间"]', local(Date.now() - 86400000));
  await write("我现在住上海。", 2);
  await check("Old observation exits current without invented end date", "document.body.textContent.includes('未选入最新状态') && document.body.textContent.includes('最新已知 · 有支持')");
  await button("⌕ 查询记忆");
  await input('textarea[aria-label="输入查询问题"]', "我现在住哪里");
  const beforeQueries = requests.filter(r => r.method === "POST" && /\/queries$/.test(r.url)).length;
  await click('[aria-label="生成查询草稿"]');
  await until("document.querySelector('.online-query-dialog')");
  if (requests.filter(r => r.method === "POST" && /\/queries$/.test(r.url)).length !== beforeQueries) throw Error("Query ran before confirmation");
  checks.push("Draft requires explicit confirmation");
  await screen("03-query-draft");
  await button("确认并执行查询");
  await until("document.querySelector('[aria-label=\"查询结果\"] h2')?.textContent==='上海'");
  await check("Server answer and evidence", "document.querySelector('[aria-label=\"查询结果\"]').textContent.includes('我现在住上海。')");
  await screen("04-answer");
  await click('[aria-label="关闭答案"]');
  await setting('[aria-label="获知截止"]', local(cutoff));
  await until("document.querySelectorAll('.memory-node').length===1 && document.body.textContent.includes('已同步')");
  await check("Historical knowledge cutoff excludes later Shanghai", "document.querySelector('.canvas-area').textContent.includes('北京') && !document.querySelector('.canvas-area').textContent.includes('上海')");
  await setting('[aria-label="获知截止"]', "");
  await until("document.querySelectorAll('.memory-node').length===2");
  await button("＋ 新增记忆");
  await setting('[aria-label="消息参照时间"]', "");
  await write("在2026-05-13，我参与“晨星”项目。", 3);
  await write("在2026-05-13，“晨星”项目使用 Python。", 4);
  await click('[data-mode="graph"]');
  await until("document.querySelectorAll('.entity-node').length>=3");
  await check("Graph uses actual returned entities", "document.querySelector('.canvas-area').textContent.includes('晨星') && document.querySelector('.canvas-area').textContent.includes('Python')");
  await screen("05-graph");
  await click('[data-mode="space"]');
  await button("⌕ 查询记忆");
  await input('textarea[aria-label="输入查询问题"]', "我与 Python 有什么关联");
  await click('[aria-label="生成查询草稿"]');
  await until("document.querySelector('.online-query-dialog')");
  await evaluate("(()=>{const s=[...document.querySelectorAll('.online-fields select')].find(e=>e.querySelector('option[value=\"strict_history\"]'));s.value='strict_history';s.dispatchEvent(new Event('change',{bubbles:true}));})()");
  await button("确认并执行查询");
  await until("document.querySelector('[aria-label=\"查询结果\"]')?.textContent.includes('路径 1')");
  await check("Two-hop evidence preserves original direction", "document.querySelector('[aria-label=\"查询结果\"]').textContent.includes('participates_in') && document.querySelector('[aria-label=\"查询结果\"]').textContent.includes('uses_language')");
  await screen("06-paths");
  await click('[aria-label="关闭答案"]');
  await button("＋ 新增记忆");
  await input('textarea[aria-label="输入新的记忆"]', "  任意未配置文本保留原文。  ");
  await click('[aria-label="发送到后端"]');
  await until("document.querySelector('.processing-header strong')?.textContent==='执行失败' && document.querySelectorAll('.memory-node').length===4 && document.body.textContent.includes('已同步')");
  await check("Unknown Mock text is failure, not fake CONFIRM", "document.querySelectorAll('.memory-node').length===4 && document.body.textContent.includes('mock_requires_exact_fixture')");
  await click('[aria-label="运行与来源记录"]');
  await check("Failed input is retained in original message audit", "document.querySelector('.online-history').textContent.includes('任意未配置文本保留原文')");
  await click('[aria-label="关闭审查"]');
  await evaluate("window.__qaReloadPending=true");
  await call("Page.reload");
  await until("!window.__qaReloadPending && document.querySelector('[aria-label=\"新建会话\"]') && !document.querySelector('[aria-label=\"新建会话\"]').disabled");
  await click('[aria-label="打开设置"]');
  await clickExpr("[...document.querySelectorAll('.toggle-row')].find(e=>e.textContent.includes('显示历史联调会话')).querySelector('input')");
  await click('[aria-label="关闭设置"]');
  await input('[aria-label="选择在线会话"]', sid);
  await until("document.querySelectorAll('.memory-node').length===4");
  await check("Session survives browser reload", "localStorage.getItem('tm-online-session-v1')===" + JSON.stringify(sid));
  await click('[data-mode="timeline"]');
  await check("Timeline has no obstructing time rail", "!document.querySelector('.time-controls') && !document.body.textContent.includes('拖动浏览时间轨道')");
  await call("Input.dispatchKeyEvent", {type: "keyDown", key: "k", code: "KeyK", modifiers: 2});
  await call("Input.dispatchKeyEvent", {type: "keyUp", key: "k", code: "KeyK", modifiers: 2});
  await check("Keyboard shortcut focuses composer", "document.activeElement===document.querySelector('textarea')");
  await click('[aria-label="打开设置"]');
  await clickExpr("[...document.querySelectorAll('.toggle-row')].find(e=>e.textContent.includes('减少动态效果')).querySelector('input')");
  await click('[aria-label="关闭设置"]');
  await check("Reduced motion mode", "document.querySelector('.memory-app').classList.contains('reduce-motion')");
  await screen("07-timeline");
  await call("Emulation.setDeviceMetricsOverride", {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
  await check("Mobile no horizontal overflow", "document.documentElement.scrollWidth<=innerWidth");
  await delay(700);
  await check("Mobile canvas has visible memory cards after resize", "[...document.querySelectorAll('.memory-node')].some(e=>{const r=e.getBoundingClientRect();return r.right>0&&r.left<innerWidth&&r.bottom>280&&r.top<innerHeight-180})");
  await screen("08-mobile");
  const records = await fetch(base + "/api/sessions/" + sid + "/runs").then(r => r.json());
  if (records.items.length !== 7) throw Error("Duplicate or missing job: " + records.items.length);
  if (records.items.some(r => r.result?.usage?.real_api_calls)) throw Error("Unexpected real model usage");
  if (!interruptedPost || !interruptedStream) throw Error("Fault-injection paths were not exercised");
  checks.push("Exactly 5 messages and 2 queries; no duplicate submissions", "Zero real model requests");
  checks.push("Lost POST response retries same idempotency key without duplicate job", "Broken SSE recovers from saved events without message resubmission");
  if (errors.length) throw Error(JSON.stringify(errors));
  await fs.writeFile(folder + "/result.json", JSON.stringify({passed: checks.length, checks, errors,
    session_id: sid, real_api_calls: 0, requests: requests.map(r => ({url: r.url, method: r.method})), screenshots: folder}, null, 2));
  console.log(JSON.stringify({passed: checks.length, errors: 0, session_id: sid, real_api_calls: 0}));
} catch (error) {
  await screen("failure");
  await fs.writeFile(folder + "/failure.json", JSON.stringify({error: String(error), checks, errors}, null, 2));
  throw error;
} finally { await call("Fetch.disable"); ws.close(); }
