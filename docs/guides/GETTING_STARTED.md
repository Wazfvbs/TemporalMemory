# 安装与运行独立后端

本指南对应 `temporal_memory_next 0.2.0a1`、契约包 `1.5.0`。所有命令在仓库根目录执行，以下以 Windows PowerShell 为例。当前入口默认使用 Mock，数据独立保存；旧在线链继续保留。

## 1. 准备环境

需要 Python 3.11 或更新版本，以及能安装仓库锁定前端依赖的 Node.js/npm。首次创建环境和安装依赖：

```powershell
# 仅首次创建 .venv 时使用系统的 Python Launcher
if (-not (Test-Path .\.venv\Scripts\python.exe)) { py -3 -X utf8 -m venv .venv }
.\.venv\Scripts\python.exe -X utf8 -m pip install -e ".[dev,api,eval,observability]"
npm.cmd --prefix frontend ci
```

上述命令安装开发、API、评估与可选追踪依赖。Mock 可在 CPU 上运行。Node.js 版本需满足锁文件中 Vite 的要求。源码工作区的安装与构建属于 Wave 0，独立 wheel 的干净环境安装由 Wave 7 单独验收。[Wave 0 记录](../validation/next/WAVE0_BASELINE.md)

## 2. 启动与停止

启动独立后端，并构建当前前端：

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Next.ps1 -BuildFrontend
```

已经构建前端时可省略 `-BuildFrontend`。缺少构建产物时，启动器会提示使用该参数并退出。Uvicorn 在当前终端运行，同一后端提供前端静态文件。

| 用途 | 默认地址 |
| --- | --- |
| 独立工作台 | <http://127.0.0.1:8010/?backend=next> |
| 健康与实现版本 | <http://127.0.0.1:8010/api/rebuild/health> |
| API 交互文档 | <http://127.0.0.1:8010/docs> |
| OpenAPI | <http://127.0.0.1:8010/openapi.json> |

浏览器需要保留 `?backend=next`，以选择独立工作台。停止时，在运行服务的终端按 `Ctrl+C`；只关闭网页不会停止后端。

如默认端口已被其他服务使用，先确认服务归属，或换端口启动：

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Next.ps1 -Port 8011
```

随后访问 `http://127.0.0.1:8011/?backend=next`。启动器不会自动停止占用端口的进程。

### 使用真实模型

在项目根目录的 `.env` 中配置 `TEMPORAL_MEMORY_QWEN_BASE_URL`、`TEMPORAL_MEMORY_QWEN_MODEL` 和服务需要的 `TEMPORAL_MEMORY_QWEN_API_KEY`。变量名沿用项目约定，模型标识填服务实际提供的名称。进程环境变量优先于文件。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Next-Live.ps1
```

访问 <http://127.0.0.1:8010/?backend=next>。`/api/rebuild/health` 中的 `semantic_mode` 应为 `RemoteSemanticAdapter`。启动器优先使用已有前端，首次缺少构建产物时自动构建，修改前端后可加 `-BuildFrontend`。前端和 API 共用同一端口，可用 `-Port` 修改。在启动终端按 `Ctrl+C` 停止。

默认数据目录为 `runs/next-live`，重启后可继续使用原会话。传入 `-DataDir` 可另选目录。模型调用按每次启动分别保存在数据目录下的 `calls/<启动标识>/`。提交写入或查询时才按需请求聊天服务，每次启动默认最多 100 次模型请求，可用 `-MaxRequests` 调整。检索采用 Next 默认的词面召回。

## 3. 先走一遍 Mock 闭环

1. 在写入框输入：`我喜欢 Python、Go、Rust`。
2. 查看运行阶段和写入结果；成功后应能看到三条偏好记忆。
3. 提问：`我喜欢什么编程语言`。
4. 查看回答、版本引用，以及卡片中的“时间、版本与来源”。
5. 点击来源和历史版本，核对原文与版本链；刷新运行页面应恢复已保存结果。

这个场景已在实际 HTTP、独立 SQLite 和浏览器中用 Mock 验证。若使用已有空间，结果还会受到空间中已有记忆影响。

Mock 是有限规则的测试替身，不是通用自然语言模型。未匹配文本可能产生 `mock_adapter_no_pattern` 等提示；不能以此评价真实模型抽取质量。也可以用“当时喜欢什么编程语言”观察缺少历史日期时的澄清：系统应要求补充信息，不调用回答阶段。

真实模型工作台的命令见上节。已保存的诊断记录与正式回归范围见[独立后端验收目录](../validation/README.md)。

## 4. 数据与接口

独立工作台默认数据库是 `runs/temporal-memory-next/memory.sqlite3`，运行记录保存到同目录的独立运行库。浏览、查询和历史读取通过 `/api/rebuild` 接口访问；不会自动迁移旧会话。

前端区分运行终态和业务结果：执行完成仍可能需要澄清；写入失败仍可能已经保存来源或部分记忆。图谱刷新是独立读取，其失败不撤销已提交的记忆。详细字段、时间参数、SSE 恢复和错误格式以[接口契约](../INTERFACE_CONTRACTS.md)为准。

`known_as_of` 限定系统获知截止，`valid_on` 指定事实日期。二者含义不同，缺少日期也不表示普通记忆无法保存。需要查时间规则时，阅读[项目需求](../PROJECT.md)及接口契约中的时间章节。

在工作台中，`queued` 的运行有“取消排队”按钮。命令行客户端可 POST 到 `/api/rebuild/runs/{run_id}/cancel`。相同运行已取消时可再次取回回执，运行已开始则返回 409。取消决议可经 GET 或 SSE 读取。[运行治理验收](../validation/next/WAVE3_STABILITY.md)

本地运行默认持续保留。需要回收无请求键的终态日志时，先运行预览。指定单个独立空间、会话和已经过去的带时区截止时刻。

```powershell
.\.venv\Scripts\python.exe -X utf8 .\scripts\prune_next_runs.py --data-dir .\runs\temporal-memory-next --session demo --before "2026-01-01T00:00:00Z"
```

显式增加 `--apply` 会在取得该日志独占权后清理所列类型的运行及事件。带请求键的回执、旧版未纳入清理的记录、活动运行、来源事实与版本会保留。清理范围限于运行日志表，独立观察工件另行保管。

## 5. 离线检查

### 批量来源文件

以下命令创建独立临时目录，用 Mock 写入一条来源，再导出一个会话截至指定时刻的可见视图。导入与在线写入共享同一目录的单写者约束。选择单独的目录即可在工作台运行期间复现。

```powershell
$batchDir = Join-Path ([IO.Path]::GetTempPath()) ("tm-batch-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $batchDir | Out-Null
$inputFile = Join-Path $batchDir "sources.jsonl"
$viewFile = Join-Path $batchDir "view.jsonl"
$source = '{"source_id":"s1","session_id":"demo","text":"我喜欢茶。","message_at":"2026-01-01T09:00:00+08:00","known_at":"2026-01-02T11:00:00+08:00"}'
[IO.File]::WriteAllText($inputFile, $source, [Text.UTF8Encoding]::new($false))
.\.venv\Scripts\python.exe -X utf8 .\scripts\next_batch.py --data-dir $batchDir import --input $inputFile
.\.venv\Scripts\python.exe -X utf8 .\scripts\next_batch.py --data-dir $batchDir export --session demo --known-as-of "2026-01-03T00:00:00+08:00" --output $viewFile
Get-Content -LiteralPath $viewFile -Encoding UTF8
```

`import` 可以从标准输入读取 UTF-8 JSONL。第一次导入后核对 `rows[].write.status`，重复同一来源记录为 `source_already_present`。导入时刻、消息时刻、来源获知时刻各自保留。导出也可给 `--valid-on 2026-01-01`，输出文件须为新路径。首行是浏览视图，后续是该视图引用的来源。

### Python 检索装配与向量审计

`build_backend` 和 `build_runtime` 默认使用词面检索。点查和写入分别通过 `candidate_limit`、`write_limit` 配置候选数，默认均为 50。传入独立的 `retriever` 时，由该检索器管理排序策略和上限。以下装配示例可离线运行。

```python
from pathlib import Path
from temporal_memory_next.adapters.embedding import DeterministicEmbeddingAdapter
from temporal_memory_next.bootstrap import build_backend

backend = build_backend(Path("runs/next-vector-demo/memory.sqlite3"),
                        embedding=DeterministicEmbeddingAdapter(dimensions=64),
                        candidate_limit=50, write_limit=50)
```

真实向量服务须先批准请求清单、上限和超时规则，再在 Python 装配中传入 `HttpEmbeddingAdapter`。必填参数为 `base_url`（服务根或 `/v1`）、`model`、`audit_dir` 和 `max_requests`，可指定 `api_key`、`timeout`（默认 30 秒）、`max_batch_size`（默认 64）和预期 `dimensions`。每次 HTTP 尝试消耗一个名额，适配器直连配置的地址，每个请求仅发送一次。服务返回的 index 用于恢复输入顺序。首次成功响应可以确定维数。

在新审计目录查看 `embedding-calls.jsonl`，其中含条数、字符数、状态、耗时、服务报告的 Token 和 `cost`。未提供用量和单价时相应字段为空。审计文件省略正文和鉴权信息。Wave 2 的 HTTP 替换证明使用本机模拟服务，确定性向量也只用于离线对照。[Wave 2 验收](../validation/next/WAVE2_SCALE.md)

### 复现规模基线与工具链检查

规模脚本为每类输入比较完整候选和有界召回，输出的 JSON 记录覆盖、候选数和 p50/p95 延迟。选择新输出路径，默认每组采样 7 次。

```powershell
$scaleJson = Join-Path ([IO.Path]::GetTempPath()) ("tm-scale-" + [guid]::NewGuid().ToString("N") + ".json")
.\.venv\Scripts\python.exe -X utf8 .\scripts\benchmark_next_recall.py --samples 7 --output $scaleJson
```

检查契约快照、生成的前端类型和构建：

```powershell
.\.venv\Scripts\python.exe -X utf8 .\scripts\export_next_contracts.py --check
npm.cmd --prefix frontend run contracts:check
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -X utf8 .\scripts\check_next_integrity.py
```

通过 PowerShell 自带的文件查找运行独立后端测试。

```powershell
$nextTests = @(Get-ChildItem .\tests -Recurse -File -Include 'test_next*.py','test_temporal_memory_next.py' |
    Select-Object -ExpandProperty FullName)
if ($nextTests.Count -eq 0) { throw 'No independent backend tests found.' }
& .\.venv\Scripts\python.exe -X utf8 -m pytest @nextTests -q
```

运行详情中的 `proposal_progress` 可核对每项写入。待澄清写入可通过同一会话的 `GET /api/rebuild/sessions/{id}/clarifications` 读取。确认时从返回候选复制目标记忆 ID、版本 ID 和预期版本 ID，并为该次操作提供稳定的 `Idempotency-Key`。查询返回 `page.next_cursor` 时，使用同会话的 `evidence-pages/{cursor}` 继续读取。[接口与示例](../INTERFACE_CONTRACTS.md) · [Wave 1 离线验收](../validation/next/WAVE1_ACCEPTANCE.md)

2026-11-25 的 1.1.0 验收通过 **401 项独立后端测试**、14 项隔离浏览器场景及 6 项实际 HTTP/SQLite Mock 联通检查。浏览器脚本另需 Playwright 和 Microsoft Edge。Wave 0 的复验数量与命令单独记录。[1.1.0 版本说明](../contracts/v1.1.0/RELEASE_NOTES.md) · [M3 验收](../validation/next/SOURCE_REVISIONS_V1.md) · [Wave 0 验收](../validation/next/WAVE0_BASELINE.md)

## 6. 可选诊断工具

需要观察模块调用时，可使用 Phoenix、React Flow 诊断面板和 Kedro-Viz 架构对照。它们使用另一套独立 Mock 数据与运行记录；默认端口同样为 8010，因此应先停止上面的独立工作台，或为诊断入口指定其他端口。

已有诊断环境时：

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Diagnostics.ps1
```

诊断启动器在后台运行服务，其停止方式与前台启动器不同：

```powershell
.\Start-TemporalMemory-Diagnostics.ps1 -Action Stop
```

首次安装、端口、日志和追踪定位见[观察工具指南](OBSERVABILITY.md)。普通写入和查询不要求安装这套工具。

## 7. 旧入口与历史复现

`Start-TemporalMemory.ps1` 是旧在线链入口；`Start-TemporalMemory-Next.ps1` 是独立新包入口。不要把旧链已有能力或实验成绩直接计入新链验收。

旧 Phase 2–4、P5 回放和原工作台命令保留于[历史归档](../archive/README.md)，整理前的完整仓库说明见[README 快照](../archive/legacy/README_20261123.md)。当前模块和后续任务从[根 PLAN](../../PLAN.md)进入，所有文档分类见[文档导航](../README.md)。
