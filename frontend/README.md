# TemporalMemory 前端工作台

独立后端页面使用 React、TypeScript 和 Vite，通过同源的 `/api/rebuild` 访问会话、记忆、来源与运行记录。打开独立工作台时请保留 `?backend=next`。当前契约包为 **1.5.0**。排队中的运行可以通过“取消排队”结束。后端返回 `cancelled` 后，刷新或重发原提交会读取同一取消回执。[当前接口与字段](../docs/INTERFACE_CONTRACTS.md) · [1.5.0 版本说明](../docs/contracts/v1.5.0/RELEASE_NOTES.md)

## 启动独立工作台

先按安装指南准备仓库中的 Python 虚拟环境，然后在仓库根目录的 PowerShell 执行以下命令。[环境准备](../docs/guides/GETTING_STARTED.md)

```powershell
npm.cmd --prefix frontend ci
powershell -NoExit -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Next.ps1 -BuildFrontend
```

访问 <http://127.0.0.1:8010/?backend=next>。启动器从 `frontend/dist` 提供静态文件，默认使用 Mock，写入独立的 `runs/temporal-memory-next/`。已有构建时可省略 `-BuildFrontend`。端口冲突时用 `-Port 8011` 指定其他端口；停止服务用 `Ctrl+C`。开发服务器当前将 `/api` 代理到旧服务 8767，联调 Next 时请使用上述同源入口。

## 写入、查询与运行回看

在写入框输入“我喜欢 Python、Go、Rust”，然后查询“我喜欢什么编程语言”。页面显示服务返回的语义模式。展开一条记忆的“时间、版本与来源”，可核对当前采用值的直接原文片段和累计修订来源。回答结果另列证据资格、覆盖与版本引用。[NextBackendApp](src/canvas/NextBackendApp.tsx)

写入和查询异步提交。页面保存原请求键、内容及收到的运行 ID。提交后丢失回执时可显式重发原请求；已经取得 ID 时，刷新页面会读取原运行并恢复有序事件。SSE 断流后按事件序号续读。运行终态、业务部分完成、等待澄清和回答模型失败各有各的记录。[请求客户端](src/canvas/nextApi.ts) · [运行恢复](src/canvas/useNextRun.ts)

启用可选观察后，数据流内的 **RunDiagnostics** 可展开某次模块调用的已记录输入、输出与错误，并在有追踪地址时打开 Phoenix。架构页展示声明依赖；运行页按已记录的父子调用显示连线。缺少观察记录时，页面会提示该模块没有独立调用记录。[RunDiagnostics](src/canvas/RunDiagnostics.tsx) · [观察工具指南](../docs/guides/OBSERVABILITY.md)

1.2.0 的写入结果按提案列出已提交、执行失败、待处理等状态。v3 归档只给出尚未提交的提案时，页面保留原有记录粒度。查询超出单页预算时，点“查看下一页证据”可读取同一快照的版本和来源。澄清列表与决议运行可通过后端 API 调用。[1.2.0 版本说明](../docs/contracts/v1.2.0/RELEASE_NOTES.md) · [Wave 1 验收](../docs/validation/next/WAVE1_ACCEPTANCE.md)

目前 Next 页面展示记忆卡、引用、运行详情和后端图边计数。Memory Space、Timeline、Knowledge Graph 的三画布迁移及澄清操作跟踪于独立后端任务表。[开发计划](../docs/plan/NEXT_TASKS.md)

## 类型生成与验证

`next-contracts.generated.ts` 来自版本化 OpenAPI。契约演进时，在新快照导出后重新生成客户端类型，再执行漂移检查和前端构建。构建命令会依次运行 `tsc --noEmit` 与 Vite。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\scripts\export_next_contracts.py --check
npm.cmd --prefix frontend run contracts:generate
npm.cmd --prefix frontend run contracts:check
npm.cmd --prefix frontend run build
```

浏览器验收分为隔离接口夹具与实际 HTTP/SQLite Mock 联通两组。脚本要求已构建前端、Playwright 和可用的 Edge。2026-11-25 的 M3 报告记录了 14 项隔离场景和 6 项联通检查通过，新增真实模型调用为 0。[隔离检查](../scripts/check_next_contract_browser.py) · [联通检查](../scripts/check_next_mock_e2e.py) · [M3 验收](../docs/validation/next/SOURCE_REVISIONS_V1.md)

## 历史入口

| 入口 | 页面与运行方式 |
| --- | --- |
| `/`、`?app=demo`、`?demo=1` | 浏览器内的 DemoApp，使用模拟数据展示原三画布。 |
| `?app=scenarios`、`?app=live` | 原 OnlineApp，分别使用开发场景输入或自由输入。配套服务由旧 `Start-TemporalMemory.ps1` 启动。 |
| `/replay.html` | 原只读研究工作台，使用归档服务提供的 `/api/workbench`。在仓库根目录运行 `.\.venv\Scripts\python.exe -X utf8 scripts/run_workbench.py`，然后访问 `http://127.0.0.1:8766/replay.html`。 |

原在线服务的资料、历史画布和研究归档可从对应入口查阅。默认入口切换需完成独立验收与单独审批。[历史文档](../docs/archive/README.md) · [旧在线画布](../docs/PHASE5.md#online-canvas)
