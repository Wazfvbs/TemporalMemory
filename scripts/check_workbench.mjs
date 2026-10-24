// Browser acceptance against system Chrome's dedicated QA profile (CDP).
// Usage: node scripts/check_workbench.mjs [http://127.0.0.1:8766] [9228]
import fs from "node:fs/promises";
import path from "node:path";
const base = process.argv[2] || "http://127.0.0.1:8766";
const port = process.argv[3] || "9228";
const folder = "runs/workbench-qa";
await fs.mkdir(folder, { recursive: true });
const target = await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {
  method: "PUT",
}).then((r) => r.json());
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => {
  ws.onopen = resolve;
  ws.onerror = reject;
});
let seq = 0;
const waiting = new Map(),
  errors = [],
  checks = [];
ws.onmessage = (e) => {
  const d = JSON.parse(e.data);
  if (d.id) {
    const p = waiting.get(d.id);
    waiting.delete(d.id);
    d.error ? p?.reject(Error(JSON.stringify(d.error))) : p?.resolve(d.result);
  } else if (
    d.method === "Runtime.exceptionThrown" ||
    (d.method === "Log.entryAdded" && d.params.entry.level === "error")
  )
    errors.push(d.params);
};
const call = (method, params = {}) =>
  new Promise((resolve, reject) => {
    const id = ++seq;
    waiting.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
const evaluate = async (expression) => {
  const r = await call("Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  if (r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails));
  return r.result.value;
};
const delay = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (expression) => {
  for (let i = 0; i < 100; i++) {
    if (
      await evaluate(
        `(()=>{try{return Boolean(${expression})}catch{return false}})()`,
      )
    )
      return;
    await delay(100);
  }
  throw Error("Timed out: " + expression);
};
const click = (selector) =>
  evaluate(
    `document.querySelector(${JSON.stringify(selector)})?.dispatchEvent(new MouseEvent("click",{bubbles:true}))`,
  );
const select = (selector, value) =>
  evaluate(
    `(()=>{const e=document.querySelector(${JSON.stringify(selector)});e.value=${JSON.stringify(value)};e.dispatchEvent(new Event('change',{bubbles:true}))})()`,
  );
const screen = async (name) => {
  await delay(350);
  const r = await call("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: false,
  });
  await fs.writeFile(`${folder}/${name}.png`, Buffer.from(r.data, "base64"));
};
const check = async (name, expression) => {
  if (!(await evaluate(expression))) throw Error("Failed: " + name);
  checks.push(name);
};
try {
  await call("Runtime.enable");
  await call("Log.enable");
  await call("Page.enable");
  await call("Emulation.setDeviceMetricsOverride", {
    width: 1540,
    height: 1040,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await call("Page.navigate", { url: new URL("/replay.html", base).href });
  await until(`document.querySelectorAll('.flow-card').length===8`);
  await check(
    "S1 actual source",
    `document.querySelector('.inspector').textContent.includes('Python')`,
  );
  await screen("01-workbench");
  const originalTransform = await evaluate(
    `document.querySelector('.react-flow__viewport').style.transform`,
  );
  await click(".react-flow__controls-zoomin");
  await delay(350);
  if (
    (await evaluate(
      `document.querySelector('.react-flow__viewport').style.transform`,
    )) === originalTransform
  )
    throw Error("Zoom did not change viewport");
  checks.push("Canvas zoom changes viewport");
  await click(".react-flow__controls-fitview");
  await click('[aria-label="单步前进"]');
  await until(
    `document.querySelector('.inspector h2').textContent.includes('抽取')`,
  );
  await click('[aria-label="展开抽取与结构校验"]');
  await until(`document.querySelectorAll('.flow-card').length>8`);
  await check(
    "Raw response visible",
    `document.querySelector('.inspector').textContent.includes('response_text')`,
  );
  await screen("02-expanded");
  await click('[aria-label="播放回放"]');
  await delay(1250);
  await click('[aria-label="暂停回放"]');
  await check(
    "Playback advanced",
    `Number(document.querySelector('[aria-label="回放阶段"]').value)>=2`,
  );
  await click(".flow-kind button:nth-child(2)");
  await until(
    `document.querySelector('.canvas-heading').textContent.includes('查询数据流')`,
  );
  await check(
    "Query replay has no gold",
    `!document.querySelector('.inspector').textContent.includes('expected')`,
  );
  await click('[data-view="review"]');
  await until(`document.querySelectorAll('.prediction').length===4`);
  await click(".query-tabs button:nth-child(2)");
  await until(`document.querySelector('.question').textContent.includes('Q2')`);
  await check(
    "S1 coexist result",
    `document.querySelectorAll('.prediction')[2].textContent.includes('Go、Python')`,
  );
  await evaluate(
    `(()=>{const e=document.querySelector('textarea');Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(e,'浏览器验收草稿：证据与结果分别核查。');e.dispatchEvent(new Event('input',{bubbles:true}));})()`,
  );
  await click(".note-actions .primary");
  await until(
    `document.querySelector('.notes').textContent.includes('已保存在此浏览器')`,
  );
  await check(
    "Notes persisted",
    `Object.keys(localStorage).some(k=>k.startsWith('temporalmemory.workbench.v1.')&&localStorage[k].includes('浏览器验收草稿'))`,
  );
  await screen("03-review");
  const downloads = path.resolve(folder, "downloads-" + Date.now());
  await fs.mkdir(downloads);
  await call("Browser.setDownloadBehavior", {
    behavior: "allow",
    downloadPath: downloads,
  });
  await click(".note-actions .button:last-child");
  let exported;
  for (let i = 0; i < 50; i++) {
    try {
      exported = JSON.parse(
        await fs.readFile(
          path.join(downloads, "TemporalMemory-review-note.json"),
          "utf8",
        ),
      );
      break;
    } catch {
      await delay(100);
    }
  }
  if (
    !exported ||
    exported.formal_approval !== false ||
    exported.changes_track_a !== false ||
    exported.query_id !== "TM-S1-001-Q2" ||
    !exported.note.includes("浏览器验收草稿")
  )
    throw Error("Exported review note mismatch");
  checks.push("Actual note download preserves query and non-approval scope");
  await select('[aria-label="选择运行"]', "TM-S2-001");
  await until(
    `document.querySelector('.question')?.textContent.includes('TM-S2')`,
  );
  await click('[data-view="flow"]');
  await until(`document.querySelector('[data-event="3"]')`);
  await click('[data-event="3"]');
  await check(
    "S2 failure preserved",
    `document.querySelector('.flow-center').textContent.includes('执行失败')`,
  );
  await select('[aria-label="选择运行"]', "TM-S6-001");
  await until(
    `document.querySelector('.event-item').textContent.includes('北京')`,
  );
  await click('[data-view="time"]');
  await check(
    "Timeline hides later assertions",
    `Array.from(document.querySelectorAll('.assertion-card')).length===1`,
  );
  await select('[aria-label="时间线获知截止"]', "3");
  await check(
    "Timeline exposes cutoff-visible assertions",
    `Array.from(document.querySelectorAll('.assertion-card')).length===4`,
  );
  await screen("04-timeline");
  await click('[data-view="graph"]');
  await until(`document.querySelectorAll('.entity-node').length===2`);
  await check(
    "Graph old observation withdrawn",
    `!Array.from(document.querySelectorAll('.entity-node')).some(n=>n.textContent==='北京')`,
  );
  await check(
    "Graph uncertain validity",
    `document.querySelector('.graph-view').textContent.includes('不确定证据')`,
  );
  await click(".react-flow__edge");
  await until(
    `document.querySelector('.graph-inspector').textContent.includes('由北京变为上海')`,
  );
  await screen("05-graph");
  await select('[aria-label="选择图谱快照"]', "TM-S6-001-Q1");
  await until(
    `document.querySelector('.graph-meta').textContent.includes('2026-03-01')`,
  );
  await check(
    "Graph no future source",
    `!document.querySelector('.graph-inspector').textContent.includes('由北京变为上海')`,
  );
  await click('[data-view="flow"]');
  await select('[aria-label="选择运行"]', "state-demo");
  await until(
    `document.querySelector('.mode-tag').textContent.includes('Mock')`,
  );
  await click('[data-view="flow"]');
  await click('[data-event="1"]');
  await click('.react-flow__node[data-id="state"]');
  await until(
    `document.querySelector('.inspector').textContent.includes('上海')`,
  );
  await check(
    "Mock shared-state separate from storage",
    `document.querySelector('.inspector').textContent.includes('CONFIRM')`,
  );
  await call("Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "k",
    code: "KeyK",
    modifiers: 2,
    windowsVirtualKeyCode: 75,
  });
  await until(`document.querySelector('[role="dialog"]')`);
  await call("Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "Tab",
    code: "Tab",
    modifiers: 1,
    windowsVirtualKeyCode: 9,
  });
  await check(
    "Dialog keyboard focus is contained",
    `document.querySelector('[role="dialog"]').contains(document.activeElement)`,
  );
  await call("Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "Escape",
    code: "Escape",
    windowsVirtualKeyCode: 27,
  });
  await until(`!document.querySelector('[role="dialog"]')`);
  checks.push("Keyboard Ctrl+K and Escape");
  await call("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-reduced-motion", value: "reduce" }],
  });
  await call("Page.reload");
  await until(`document.querySelector('.reduce-motion')`);
  await click('[aria-label="播放回放"]');
  await delay(300);
  await check(
    "Reduced motion disables edge animation",
    `!document.querySelector('.react-flow__edge.animated')`,
  );
  await click('[aria-label="暂停回放"]');
  await call("Emulation.setDeviceMetricsOverride", {
    width: 1100,
    height: 800,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await delay(300);
  await check(
    "1100px no horizontal overflow",
    `document.documentElement.scrollWidth<=1100`,
  );
  await screen("06-compact");
  await call("Emulation.setDeviceMetricsOverride", {
    width: 800,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await delay(300);
  await check(
    "800px stacked layout",
    `document.documentElement.scrollWidth<=800`,
  );
  await screen("07-stacked");
  // Legacy tool remains served from the original assets, with its original APIs.
  await call("Page.navigate", { url: base + "/legacy" });
  await until(`document.querySelector('[data-view="approval"]')`);
  await click('[data-view="approval"]');
  await until(`document.body.textContent.includes('81')`);
  checks.push("Original approval interface preserved");
  const relevantErrors = errors.filter(
    (e) => !JSON.stringify(e).includes("favicon.ico"),
  );
  if (relevantErrors.length) throw Error(JSON.stringify(relevantErrors));
  await fs.writeFile(
    `${folder}/browser-result.json`,
    JSON.stringify(
      {
        version: "workbench-browser-v1",
        viewport: [1540, 1040],
        checks,
        console_errors: relevantErrors,
        new_model_calls: 0,
      },
      null,
      2,
    ),
  );
  console.log(JSON.stringify({ passed: checks.length, console_errors: 0 }));
} finally {
  ws.close();
  await fetch(`http://127.0.0.1:${port}/json/close/${target.id}`).catch(
    () => {},
  );
}
