# Wave 0 独立后端开发基线验收

2026-12-02，Windows / PowerShell。起点为 `bc4ede5cb2cab06920e6700d4f16ef14bcd30f2a` 和一份未跟踪的 v0.2 原件。独立后端为 0.2.0a1，契约为 1.1.0。验证使用本机源码、临时 SQLite 与 Mock。本轮真实模型和 Embedding 请求均为 0。

## 任务与文件清单

本波任务为 `#next-wave0-baseline`，关联 `#next-docs-organization`、`#next-preservation-checks`、`#next-launchers`。复选框位于[任务定义](../../plan/NEXT_TASKS.md#next-wave0-baseline)，记录按 ID 关联到[证据索引](../../plan/NEXT_EVIDENCE.md)。

| 文件 | 交付 |
| --- | --- |
| `TASKS.md`、`docs/DECISIONS.md`、`docs/DEVLOG.md`、`docs/PHASE5.md` | 按[第一批](NEXT_BATCH1_ACCEPTANCE.md)和[第二批](NEXT_BATCH2_ACCEPTANCE.md)记录恢复 52 行损坏文本。核对 84 条原决策、97 条原开发记录及 217 个历史复选框的状态。日志按日期稳定降序，同日保留原顺序。 |
| `docs/validation/next/REBUILD_DIAGNOSTIC_20261105.md`、`SEMANTIC_TASKS_V1.md` | 6 处和 9 处本机运行工件改为代码路径，保留原工件名。 |
| `README.md`、`PLAN.md`、`docs/PROJECT.md`、`docs/guides/GETTING_STARTED.md`、`frontend/README.md` | 同步 S、M1/M2 真实诊断及 M3 离线验收；给出契约生成、检查、启动和回看方式。 |
| `docs/plan/ARCHITECTURE.md`、`DESIGN.md`、`NEXT_TASKS.md`、`NEXT_EVIDENCE.md` | 对齐实现归属、运行 v2、提示 v3、受阻状态与本轮证据；保留原任务 ID。 |
| `.gitattributes`、`docs/archive/README.md`、`docs/archive/design/PROJECT_V0_2_20261013.md` | 归档原件、增加一行索引，并固定原件 LF 换行。 |
| `pyproject.toml`、`src/temporal_memory_next/api/__init__.py`、`Start-TemporalMemory-Next.ps1` | 注册 next、legacy、live 标记，完整性工具的 Markdown 解析器归入开发依赖；按需导出原工厂。启动时检查回环端口、解释器、前端入口和进程退出码。 |
| `scripts/check_next_integrity.py`、`tests/test_next_integrity.py`、`tests/test_next_api_imports.py`、`tests/test_next_runs.py` | 检查本地文档和结构化计划引用、新包导入，以及无 FastAPI 时的离线响应读取。真实回环 SSE 测试直接访问自己启动的服务器。 |
| `docs/validation/next/WAVE0_BASELINE.md` | 本次验收及复现方式。 |

## 实际运行

初始测试收集得到 233 项，8 个模块导入错误。安装开发、API、评估及可选追踪依赖后，首次运行原有 401 项得到 400 通过、1 失败。HTTPX 在处理宿主代理的 IPv6 回环排除项时抛出 `InvalidURL`。为该测试客户端指定 `trust_env=False` 后，原有运行中 SSE 到达、断线续读序号和单次执行断言全部通过。

| 检查 | 结果 |
| --- | --- |
| 原有独立后端 24 个测试模块 | **401 通过、0 失败、0 跳过**；14.59 秒。 |
| 原有与新增测试合计 | **407 通过、0 失败、0 跳过**；15.31 秒。新增 5 项完整性护栏、1 项无 FastAPI 导入。Starlette TestClient 发出 1 条 HTTPX 弃用警告。 |
| Python 依赖与契约 | `pip check` 返回 0。源代码导出的 1.1.0 与已提交定义一致。1.0.0、1.1.0 各 8 个定义的字节 SHA-256 匹配各自 manifest，NX 草案 8 个清单条目也全部匹配。 |
| 前端 | npm ci 安装 74 个包；契约生成物漂移检查、TypeScript 类型检查与 Vite 构建通过。Vite 转换 195 个模块，依赖 @xyflow/react 有 1 条关于 use client 指令的打包警告。 |
| PowerShell 启动器 | 3/3 通过。端口占用及前端入口缺失均退出 1，分别给出换端口和构建提示。正常启动返回 Mock health、首页和 JS，三者均为 HTTP 200；HTML 与 JS 字节匹配构建产物。在隔离目录实际建立会话并读取日志库，服务停止后监听关闭。 |
| Wave 0 收口时的文档与计划检查 | 69 份 Markdown、976 个本地链接、214 个锚点引用、7 个计划来源、20 个模块、289 个任务、676 个结构化引用均通过。59 个新包 Python 文件的静态导入检查发现 0 处旧包导入。2 行冻结快照原状单列，活动乱码、断链、失效锚点、悬空引用均为 0。`git diff --check` 返回 0。 |

复核环境为 Python 3.12.13、pytest 9.1.1、Pydantic 2.14.1、FastAPI 0.165.0、Starlette 1.10.0、HTTPX 0.29.0、Uvicorn 0.55.0、OpenTelemetry SDK 1.45.3、markdown-it-py 4.3.0、Node 24.21.0、npm 11.19.0。OpenAPI SHA-256 为 `7601ec51ada4fe3531794e4ef44b1e0d837d257f540da72807209ff711c0b65d`，1.1.0 manifest SHA-256 为 `de44f4eb7d5ceec4e86dbd61599565353af940587750fd08ba74e48809180a98`。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pip install -e ".[dev,api,eval,observability]"
.\.venv\Scripts\python.exe -X utf8 -m pip check
npm.cmd --prefix frontend ci --no-audit --no-fund
$nextTests = @(Get-ChildItem .\tests -File -Filter '*.py' | Where-Object { $_.Name -like 'test_next*.py' -or $_.Name -eq 'test_temporal_memory_next.py' } | Select-Object -ExpandProperty FullName)
.\.venv\Scripts\python.exe -X utf8 -m pytest -q --tb=short @nextTests
.\.venv\Scripts\python.exe -X utf8 scripts/export_next_contracts.py --check
npm.cmd --prefix frontend run contracts:check
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_integrity.py
git diff --check
```

本机工件目录为 `runs/wave0-baseline-20261201T165716Z/`（UTC 目录名）。保留首次及修复后 JUnit XML、启动器 JSON 与输出、保护清单。运行同目录的 `check_launcher.py` 可重复三项启动验证，脚本从仓库根接收参数 `.` 并新建独立临时工作区。

## 冻结核验与范围

改动前逐文件计算 295 份 SHA-256，涵盖旧源码 125、数据 53、实验 63、既有契约目录 21、既有归档 13、配置 10、既有本机运行文件 9、待归档原件 1。293 个文件保持原位置和字节；v0.2 的字节相同、位置改变；归档 README 有一行批准的索引增量。意外差异 0。v0.2 SHA-256 为 `f2d4fc8e5a28849e61c5d69d461ed99f989c5b26d73eda0e7c39fccd97713f79`。

完整性检查覆盖 Git 已跟踪与未忽略的新 Markdown、仓库内链接与锚点、结构化计划和新包 Python 源。冻结 v0.3 快照第 504、508 行的既存损坏按文件指纹逐行登记。外部 HTTP 网站及个人运行目录不属于可在干净检出复核的文档链接。

浏览器自动化和旧包全仓测试本轮未运行。2026-11-25 的 14 项隔离浏览器与 6 项 HTTP/SQLite 联通结果，以及当时的旧链失败，保留在[M3 历史报告](SOURCE_REVISIONS_V1.md)。研究标注、真实服务回归、独立 wheel 和默认入口切换按后续波次验收。
