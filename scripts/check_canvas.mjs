// Browser-only prototype acceptance. Requires dedicated Chrome CDP, no Python service.
// node scripts/check_canvas.mjs [http://127.0.0.1:5173] [9230]
import fs from "node:fs/promises";
import path from "node:path";
const base = process.argv[2] || "http://127.0.0.1:5173";
const port = process.argv[3] || "9230";
const folder = "runs/canvas-qa";
await fs.mkdir(folder, { recursive: true });
const target = await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" }).then((r) =>
  r.json(),
);
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  ws.onopen = resolve;
  ws.onerror = reject;
});
let seq = 0;
const pending = new Map(),
  checks = [],
  errors = [],
  requests = [];
ws.onmessage = (e) => {
  const d = JSON.parse(e.data);
  if (d.id) {
    const p = pending.get(d.id);
    pending.delete(d.id);
    d.error ? p.reject(Error(JSON.stringify(d.error))) : p.resolve(d.result);
  }
  if (d.method === "Runtime.exceptionThrown") errors.push(d.params);
  if (d.method === "Network.requestWillBeSent") requests.push(d.params.request.url);
};
const call = (method, params = {}) =>
  new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
const evaluate = async (expression) => {
  const result = await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) throw Error(JSON.stringify(result.exceptionDetails));
  return result.result.value;
};
const delay = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (expression) => {
  for (let i = 0; i < 100; i++) {
    if (await evaluate(expression)) return;
    await delay(100);
  }
  throw Error("Timed out: " + expression);
};
const clickExpression = async (expression) => {
  const box = await evaluate(
    `(()=>{const e=${expression};if(!e)throw Error('Missing click target');e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`,
  );
  await call("Input.dispatchMouseEvent", { type: "mousePressed", ...box, button: "left", clickCount: 1 });
  await call("Input.dispatchMouseEvent", { type: "mouseReleased", ...box, button: "left", clickCount: 1 });
};
const click = (selector) => clickExpression(`document.querySelector(${JSON.stringify(selector)})`);
const button = (text) =>
  clickExpression(
    `[...document.querySelectorAll('button')].find(e=>e.textContent.includes(${JSON.stringify(text)}))`,
  );
const input = async (selector, value) =>
  evaluate(
    `(()=>{const e=document.querySelector(${JSON.stringify(selector)});const proto=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;Object.getOwnPropertyDescriptor(proto,'value').set.call(e,${JSON.stringify(value)});e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));})()`,
  );
const check = async (name, expression) => {
  if (!(await evaluate(expression))) throw Error("Failed: " + name);
  checks.push(name);
};
const screen = async (name) => {
  await delay(600);
  const r = await call("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
  await fs.writeFile(`${folder}/${name}.png`, Buffer.from(r.data, "base64"));
};
const preset = async (name) => {
  await button("试试示例");
  await button(name);
};
const finish = () =>
  until(`document.querySelector('.processing-header strong')?.textContent==='模拟处理完成'`);
try {
  await call("Runtime.enable");
  await call("Page.enable");
  await call("Network.enable");
  await call("Emulation.setDeviceMetricsOverride", {
    width: 1440,
    height: 1000,
    deviceScaleFactor: 1,
    mobile: false,
  });
  const demoUrl = new URL(base);
  demoUrl.searchParams.set("demo", "1");
  await call("Page.navigate", { url: demoUrl.href });
  await until(`document.querySelectorAll('.memory-node').length===8`);
  await screen("01-memory-space");
  await check("Explicit simulation boundary", `document.body.textContent.includes('不连接模型或数据库')`);
  await call("Input.dispatchKeyEvent", { type: "keyDown", key: "k", code: "KeyK", modifiers: 2 });
  await call("Input.dispatchKeyEvent", { type: "keyUp", key: "k", code: "KeyK", modifiers: 2 });
  await check(
    "Keyboard shortcut focuses input",
    `document.activeElement===document.querySelector('textarea')`,
  );
  const originalPosition = await evaluate(
    `document.querySelector('.react-flow__node[data-id="python"]').style.transform`,
  );
  const drag = await evaluate(
    `(()=>{const r=document.querySelector('.react-flow__node[data-id="python"]').getBoundingClientRect();return {x:r.x+70,y:r.y+40}})()`,
  );
  await call("Input.dispatchMouseEvent", { type: "mouseMoved", ...drag });
  await call("Input.dispatchMouseEvent", {
    type: "mousePressed",
    ...drag,
    button: "left",
    buttons: 1,
    clickCount: 1,
  });
  await delay(80);
  for (let step = 1; step <= 6; step++) {
    await call("Input.dispatchMouseEvent", {
      type: "mouseMoved",
      x: drag.x + step * 8,
      y: drag.y + step * 4,
      button: "left",
      buttons: 1,
    });
    await delay(30);
  }
  await delay(150);
  await call("Input.dispatchMouseEvent", {
    type: "mouseReleased",
    x: drag.x + 45,
    y: drag.y + 25,
    button: "left",
    clickCount: 1,
  });
  await delay(150);
  await check(
    "Drag preserves a moved node position",
    `document.querySelector('.react-flow__node[data-id="python"]').style.transform!==${JSON.stringify(originalPosition)}`,
  );
  await click('.react-flow__node[data-id="hangzhou"]');
  await until(`!!document.querySelector('.detail-panel')`);
  await check(
    "Observation is not a valid boundary",
    `document.querySelector('.detail-panel').textContent.includes('边界未知')&&document.querySelector('.detail-panel').textContent.includes('CONFIRM')`,
  );
  await screen("02-memory-detail");
  await click('[aria-label="关闭详情"]');
  const beforeZoom = await evaluate(`document.querySelector('.react-flow__viewport').style.transform`);
  await click('[aria-label="放大"]');
  await delay(400);
  await check(
    "Zoom changes viewport",
    `document.querySelector('.react-flow__viewport').style.transform!==${JSON.stringify(beforeZoom)}`,
  );
  await click('[aria-label="适应画布"]');
  await delay(500);
  await preset("新增一条事实");
  await click('[aria-label="添加模拟记忆"]');
  await until(`!!document.querySelector('[aria-label="暂停模拟"]')`);
  await click('[aria-label="暂停模拟"]');
  await check(
    "No mutation before commit",
    `document.querySelectorAll('.memory-node:not(.draft-node)').length===8`,
  );
  await click('[aria-label="单步模拟"]');
  await check("Candidate shown during extraction", `!!document.querySelector('.draft-node')`);
  await screen("03-data-flow");
  await click('[aria-label="继续模拟"]');
  await finish();
  await check(
    "ADD creates one memory on simulated commit",
    `document.querySelectorAll('.memory-node').length===9`,
  );
  for (const [name, count] of [
    ["补充相同证据", 9],
    ["加入共存偏好", 10],
    ["观察状态变化", 11],
    ["保留不确定信息", 12],
    ["过滤非事实输入", 12],
  ]) {
    await preset(name);
    await click('[aria-label="添加模拟记忆"]');
    await finish();
    await check(name, `document.querySelectorAll('.memory-node').length===${count}`);
  }
  await click('.react-flow__node[data-id="hangzhou"]');
  await check(
    "Old observation remains without invented endpoint",
    `document.querySelector('.detail-panel').textContent.includes('历史观察')&&document.querySelector('.detail-panel').textContent.includes('边界未知')`,
  );
  await click('[aria-label="关闭详情"]');
  await click('.react-flow__node[data-id="python"]');
  await check("MERGE appends source", `document.querySelectorAll('.detail-panel .source-item').length===2`);
  await click('[aria-label="关闭详情"]');
  await button("查询记忆");
  await preset("我喜欢哪些编程语言？");
  await click('[aria-label="查询模拟记忆"]');
  await finish();
  await check(
    "Coexisting preferences returned",
    `['Python','Go','Rust'].every(s=>document.querySelector('.answer-panel h2').textContent.includes(s))`,
  );
  await screen("04-query");
  await click('[aria-label="收起查询结果"]');
  await click('[data-mode="timeline"]');
  await until(`!!document.querySelector('.time-controls')`);
  await input('.time-controls input[type="date"]', "2026-10-10");
  await check(
    "known cutoff excludes late evidence",
    `!document.querySelector('.react-flow__node[data-id="project"]')&&!document.querySelector('.react-flow__node[data-id="hangzhou"]')`,
  );
  await click('[data-mode="graph"]');
  await check(
    "Graph entities also respect knowledge cutoff",
    `!document.querySelector('.react-flow__node[data-id="tm"]')&&!document.querySelector('.react-flow__node[data-id="tkg"]')`,
  );
  await click('[data-mode="timeline"]');
  await preset("我现在住在哪里？");
  await click('[aria-label="查询模拟记忆"]');
  await finish();
  await check(
    "Past knowledge selects then-known state",
    `document.querySelector('.answer-panel h2').textContent.includes('苏州')`,
  );
  await click('[aria-label="收起查询结果"]');
  await button("Strict History");
  await until(
    `document.querySelector('.react-flow__node[data-id="suzhou"] .node-state')?.textContent==='时间不确定'`,
  );
  await check(
    "Strict node label matches date uncertainty",
    `document.querySelector('.react-flow__node[data-id="suzhou"] .node-state').textContent==='时间不确定'`,
  );
  await preset("我现在住在哪里？");
  await click('[aria-label="查询模拟记忆"]');
  await finish();
  await check(
    "Strict history returns UNKNOWN with context",
    `document.querySelector('.answer-panel').classList.contains('unknown')&&document.querySelectorAll('.answer-evidence button').length===1`,
  );
  await screen("05-strict-history");
  await click('[aria-label="收起查询结果"]');
  await input('.time-controls input[type="date"]', "2026-10-23");
  await button("Latest Known");
  await click('[data-mode="graph"]');
  await preset("我的研究与什么技术有关？");
  await click('[aria-label="查询模拟记忆"]');
  await finish();
  await check(
    "Two-hop query cites both facts",
    `document.querySelectorAll('.answer-evidence button').length===2&&document.querySelector('.answer-panel').textContent.includes('时序知识图谱')`,
  );
  await screen("06-knowledge-graph");
  await click('[aria-label="收起查询结果"]');
  await preset("我已经提交论文了吗？");
  await click('[aria-label="查询模拟记忆"]');
  await finish();
  await check(
    "Plan does not become completed fact",
    `document.querySelector('.answer-panel').classList.contains('unknown')&&document.querySelector('.answer-panel').textContent.includes('条件计划')`,
  );
  await click('[aria-label="收起查询结果"]');
  await button("新增记忆");
  await input("textarea", "任意未预置的输入：项目 A 与 B 的关系需要进一步核实。");
  await click('[aria-label="添加模拟记忆"]');
  await finish();
  await check(
    "Free text kept as unparsed assertion",
    `document.querySelectorAll('.memory-node.amber').length===3`,
  );
  await click('[aria-label="打开设置"]');
  await click(".toggle-row input");
  await check(
    "Reduced motion removes flowing particles",
    `document.querySelector('.memory-app').classList.contains('reduce-motion')&&document.querySelectorAll('.flow-particle').length===0`,
  );
  const downloadDir = path.resolve(folder, "downloads-" + Date.now());
  await fs.mkdir(downloadDir);
  await call("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: downloadDir });
  await button("导出模拟空间");
  let exported;
  for (let i = 0; i < 40; i++) {
    try {
      exported = JSON.parse(
        await fs.readFile(path.join(downloadDir, "TemporalMemory-mock-space.json"), "utf8"),
      );
      break;
    } catch {
      await delay(100);
    }
  }
  if (!exported?.simulated || exported.snapshot.memories.length !== 13) throw Error("Export failed");
  checks.push("Actual JSON export contains only labelled mock snapshot");
  if (exported.snapshot.memories.find((m) => m.id === "hangzhou").valid)
    throw Error("Invented valid interval");
  checks.push("Export preserves unknown historical bounds");
  await click('[aria-label="关闭设置"]');
  await click('[data-mode="space"]');
  await click('[aria-label="收起处理过程"]');
  await call("Emulation.setDeviceMetricsOverride", {
    width: 800,
    height: 1000,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await delay(700);
  await check("Tablet no horizontal overflow", `document.documentElement.scrollWidth<=innerWidth`);
  await screen("07-tablet");
  await call("Emulation.setDeviceMetricsOverride", {
    width: 390,
    height: 844,
    deviceScaleFactor: 1,
    mobile: true,
  });
  await delay(700);
  await check("Mobile no horizontal overflow", `document.documentElement.scrollWidth<=innerWidth`);
  await screen("08-mobile");
  await check("Zero backend or remote requests", `true`);
  if (requests.some((url) => url.includes("/api/") || (!url.startsWith(base) && !url.startsWith("data:"))))
    throw Error(
      "Unexpected request: " +
        requests
          .filter((url) => url.includes("/api/") || (!url.startsWith(base) && !url.startsWith("data:")))
          .join(","),
    );
  if (errors.length) throw Error(JSON.stringify(errors));
  await fs.writeFile(
    `${folder}/result.json`,
    JSON.stringify({ passed: checks.length, checks, errors, requests, backend_requests: 0 }, null, 2),
  );
  console.log(JSON.stringify({ passed: checks.length, errors: 0, backend_requests: 0, screenshots: folder }));
} catch (error) {
  await screen("failure");
  await fs.writeFile(
    `${folder}/failure.json`,
    JSON.stringify({ error: String(error), checks, errors, requests }, null, 2),
  );
  throw error;
} finally {
  ws.close();
}
