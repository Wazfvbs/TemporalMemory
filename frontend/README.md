# TemporalMemory 前端

## Light Narrative Canvas：三种模式

顶部模式选择器提供三个入口，沿用已确认的画布样式：

| 模式 | 入口 | 数据与处理 |
|---|---|---|
| 模拟数据 | `/` 或 `?app=demo` | 原前端初始数据、补充场景和六类动作，不调用后端模型 |
| S1–S7 对话 | `?app=scenarios` | 开发集盲输入原文，点击填入后由用户逐条提交真实模型 |
| 真实模型 | `?app=live` | 用户自由输入对话，共用在线模型链路 |

后两种模式的会话、原文、断言、状态和图谱从接口读取，进度来自持久化事件与 SSE。它们区别在输入来源，均不使用预置模型结果。联调 Mock 默认为隐藏的开发工具，不是第四个用户模式。

根目录启动脚本：`powershell -ExecutionPolicy Bypass -File .\Start-TemporalMemory.ps1 -Mode scenarios`（或 `demo` / `live`）。后两种模式启用 8768 真实服务，使用 `.env` 和 `runs/online-live/`；没有自动消息或批量调用。代码更新后加 `-Rebuild`。

```powershell
# 根目录，首次安装
uv pip install --python .venv/Scripts/python.exe -e ".[api,graph,services,dev]"
npm --prefix frontend ci
# 终端一：默认 Mock，不读取 .env
.\.venv\Scripts\python.exe -X utf8 scripts/run_api.py
# 终端二
npm --prefix frontend run dev
```

打开 http://127.0.0.1:5173/ 默认进入原模拟数据。在线开发模式通过顶部切换，真实调用需将代理目标的后端显式以 `--allow-live` 启动；普通用户建议使用根目录的模式启动脚本。构建后也可直接用 Python 服务提供页面。

- 写入完成后读取记忆和图谱投影；原六类动作、独立状态裁定和原文分别展示。未记录字段不补造。
- 提问先生成可编辑草稿，确认后才执行状态/图路径查询；未支持问法需要手工补足参数。
- 事件可展开、暂停展示或单步；暂停不取消后端工作。断流自动恢复，事件按序号去重；读取运行作为兜底。提交响应不明确时显式重试原请求，沿用幂等键和内容。
- 设置集中控制获知截止、严格历史日期、条件、图起点及减少动画。历史视图由后端过滤；完整运行审计单独标识，不自动成为截止内查询证据。
- 普通后端数据默认在 `runs/online/`；模式启动脚本的真实服务独立使用 `runs/online-live/`。刷新不丢失已保存记录。联调 Mock 仅在设置中显式打开，不替代原前端模拟数据。
- 真实模型必须先以 `--allow-live` 启动后端，再创建 live 会话。费用无单价显示未知；本次三模式调整仅构建，不代用户测试或调用模型。
- 开发集面板只读 `blind/dev.jsonl` 的场景 ID、类别、事件 ID、原文和消息时间，不读取 gold/validation/test。每个场景建议新建会话，按事件顺序发送；消息时间与本次真实系统获知时间分开，不冒充数据集历史快照或正式评分。
- 在线卡片使用可读断言描述并显示原文引用；条件、模态和否定保留。数据流默认显示真实事件的可读产物，JSON 可折叠查看；写入完成显示断言/动作统计并可定位记忆。状态查询的确定结果以完整句子展示，UNKNOWN/冲突不改。细节与本轮仅构建的验证范围见 [PHASE5 §30](../docs/PHASE5.md#readable-online-flow)。

主要入口为 `OnlineApp.tsx`，DTO/API 在 `api.ts`，事件恢复在 `useRun.ts`，细节面板在 `OnlinePanels.tsx`。共享 `MemoryCanvas.tsx` 只负责展示，在线图使用后端实际返回的节点与边。语义及验收见 [PHASE5 §28](../docs/PHASE5.md#online-canvas)。

## 独立模拟入口（保留）

按 `前端设计.md` 的视觉与交互要求实现，延续现有 React + TypeScript + React Flow + Vite，未迁移 Vue、未新增动画或状态管理框架。纯浏览器原型已移至 `/?demo=1`，不需要启动 Python。

```powershell
npm --prefix frontend ci
npm --prefix frontend run dev
```

打开 http://127.0.0.1:5173/?demo=1 。生产静态构建：`npm --prefix frontend run build`；本地预览构建：`npm --prefix frontend run preview`（在线功能仍需 Python 后端，建议直接使用 8767）。模拟页没有外部字体/CDN依赖，不发送 API 请求。

- 三个共享会话数据的视图：Memory Space、Timeline、Knowledge Graph；节点拖动、缩放、筛选、搜索、聚焦和来源浮层。
- 「试试示例」提供六类更新动作与四个查询。阶段可展开、暂停、单步；只有模拟提交阶段改变会话。动画节奏明确不代表真实服务耗时。
- 自由输入不伪造抽取：仅保留原文作为未解析待确认内容。未预置问题返回证据不足与能力说明。
- `CONFIRM` 断言和独立最新状态可同时展示。`SUPERSEDE` 示例仅用于界面状态替代，不代表后端会返回该动作；旧观察的有效结束日期仍未知。
- 双时间控件独立设置获知截止和事实日期，按实际模拟字段过滤；迟到证据不会进入更早的认知视图。有效时间展示明确区间、观察点和未知边界；仅观察不推断连续性。
- 设置提供减少动画、模拟 JSON 导出和重置。数据仅在内存，刷新恢复初始状态。演示时钟固定为 2026-10-23。
- `Ctrl/Cmd+K` 聚焦输入，Enter 提交、Shift+Enter 换行，Esc 关闭浮层；支持中文输入法组合输入。窄屏可平移和缩放画布。

实现边界：`src/canvas/model.ts` 管理模拟数据与预置动作，并提供共用的显示类型；`Panels.tsx` 管理模拟详情，`DemoApp.tsx` 组合模拟交互。模拟算法不用于在线时间与状态裁定。`main.tsx` 根据入口选择页面。

浏览器验收：专用 Chrome 启用 CDP 9230 后运行 `node scripts/check_canvas.mjs`；结果与截图在 `runs/canvas-qa/`。验收访问前端，不调用 Python/API。

## 原归档研究工作台（保留）

React + TypeScript + Vite + React Flow，本机单用户、浅色只读回放。此页面数据只来自冻结归档，实际新模型调用为 0；在线会话使用首页，归档接口不参与在线写入。

## 启动

需要 Node.js 22.12+（或 Vite 支持的 20.19+）和根目录已安装工程的 Python 环境。

```powershell
# 根目录，首次或依赖改变时
npm --prefix frontend ci
npm --prefix frontend run build
.\.venv\Scripts\python.exe -X utf8 scripts/run_workbench.py --open
```

打开 http://127.0.0.1:8766/replay.html 。构建后启动仅需最后一条命令；所有归档静态文件和接口由同一本地服务提供，无 CDN、外部字体和模型请求。`--open` 默认打开根路径，归档请手工使用上述独立路径；8766 不提供在线写入接口。

归档界面开发：运行 `scripts/run_api.py`，在另一个终端执行 `npm --prefix frontend run dev` 并访问 `/replay.html`。Vite 统一将 API 和旧审查页面代理至 8767；8766 独立归档服务仍可直接访问。

接口契约可在 8767 的 `/docs` 与 `/openapi.json` 查看。在线首页已使用后端断言、存储动作、状态裁定、时间支持等独立字段；不使用模拟模型的日期判定。契约见 [PHASE5 §27](../docs/PHASE5.md#online-backend)。

## 四个入口

- **工作台**：选择 S1/S2/S6 或状态 Mock，切换写入/查询回放；节点 `+` 展开保存产物，点击节点看摘要和完整记录。播放、暂停、单步、倍速、底部时间线和画布缩放可用。
- **记忆与时间线**：按消息的获知截止查看可见断言；有效时间、观察和未知边界分别显示。点击来源返回消息。
- **知识图谱**：选择独立的 state-graph-v1 冻结查询/探针；查看事实边、独立状态裁定、来源、排除理由和三项证据预算。图不从旧运行重新猜测生成。
- **实验审查**：逐题比较 B0/B2/Ours/消融的原始输出，与原包参考及已有审批分别显示。笔记在本浏览器保存/导出，包含归档哈希，不能直接改变批准范围。`/legacy` 保留原审批导入、导出等功能；根目录原 HTML/ZIP 不变。

`Ctrl+K` 快捷入口，`Esc` 关闭对话框；支持 Tab/Enter 和系统减少动画偏好。减少动画关闭边动画，播放仍可单步或自动换页。

## 证据与限制

`experiments/fixtures/workbench/v1/` 是追加的可移植归档，含 29 个既有文件的 JSON 内容、原字节 SHA256 和整体哈希。启动会验证整体哈希。原始字典顺序保留，原模型输出和参考答案未改写。新克隆即使没有忽略的 `runs/` 也能浏览这四个入口；完整旧审查功能仍按原要求读取原 ZIP 和旧运行目录。

节点是保存记录按阶段的可读归类，不是完整的逐调用调度 DAG。候选交错和重试看原始记录；没有记录的耗时、分支及阶段不补造。旧写入未接入共享状态或图刷新时标“未执行”。回放节奏不是实际耗时。

查询回放当前展示 Ours 的旧查询轨迹；四方案最终输出在审查页对照。图快照使用另一个独立版本，获知时间与规则解释时间都保留。完整来源审计可能多于答案引用预算；它不自动成为模型上下文。

## 验证

在线浏览器验收：用专用 Chrome 用户目录启用 CDP 9231，然后运行 `node scripts/check_online_canvas.mjs http://127.0.0.1:5173 9231`。该测试要求默认 Mock 后端，会创建独立 QA 会话，并在浏览器内注入一次提交响应丢失和一次 SSE 断流；不调用真实模型。23 项检查、截图及结果位于 `runs/online-ui-qa/`。原模拟页测试 `scripts/check_canvas.mjs` 自动使用 `?demo=1`，30 项通过。

```powershell
npm --prefix frontend run build
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_workbench.py -q
```

浏览器验收脚本 `scripts/check_workbench.mjs` 使用 Node 内置 WebSocket 连接**专用 Chrome QA 实例**的 CDP；无需浏览器测试依赖。用单独用户目录启动 Chrome，指定 `--headless=new --remote-debugging-port=9228 --user-data-dir=<工作区>/runs/workbench-qa/browser-profile`，再运行 `node scripts/check_workbench.mjs`。截图和结果放在 `runs/workbench-qa/`，不提交浏览器个人目录。

Vite 构建可能提示 React Flow 的 `use client` 模块指令；本项目是纯客户端 SPA，该提示不影响构建。没有服务端组件或 SSR。

2026-10-25：在线画布使用 memory-space-v1 的聚合记忆及 `graph?view=browse`，保留原断言定位与全部来源。图中实线表示来源关联，不代表在任意日期成立；正式答案仍使用原状态/路径查询。卡片保留模态、否定和条件提示，完整不确定性在详情查看。后端版本过旧时提示重启。本轮构建及离线 API 检查通过，浏览器效果与真实模型效果仍待查收，详见 PHASE5 §31。
