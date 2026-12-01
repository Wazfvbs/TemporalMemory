# 安装与运行独立后端

本指南对应 `temporal_memory_next 0.2.0a1`、契约包 `1.1.0`。所有命令在仓库根目录执行，以下以 Windows PowerShell 为例。当前入口默认使用 Mock，数据独立保存；旧在线链继续保留。

## 1. 准备环境

需要 Python 3.11 或更新版本，以及能安装仓库锁定前端依赖的 Node.js/npm。首次创建环境和安装依赖：

```powershell
# 仅在尚无 .venv 时创建；已有项目环境可以直接使用
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,api]"
npm --prefix frontend ci
```

这里安装开发与 API 依赖，不要求 GPU、本地模型权重、Gradio 或图数据库。Node/npm 的可用版本约束以 `frontend/package-lock.json` 和依赖安装提示为准。本指南整理未新增干净环境安装验收；现有环境的构建与联通记录见[契约版本说明](../contracts/v1.0.0/RELEASE_NOTES.md)。

## 2. 启动与停止

启动独立后端，并构建当前前端：

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Next.ps1 -BuildFrontend
```

若前端未改变且已经构建，可以省略 `-BuildFrontend`。该启动器在当前终端运行 Uvicorn，由同一后端提供前端静态文件，不需要再开 Vite 开发服务器。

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

## 3. 先走一遍 Mock 闭环

1. 在写入框输入：`我喜欢 Python、Go、Rust`。
2. 查看运行阶段和写入结果；成功后应能看到三条偏好记忆。
3. 提问：`我喜欢什么编程语言`。
4. 查看回答、版本引用，以及卡片中的“时间、版本与来源”。
5. 点击来源和历史版本，核对原文与版本链；刷新运行页面应恢复已保存结果。

这个场景已在实际 HTTP、独立 SQLite 和浏览器中用 Mock 验证。若使用已有空间，结果还会受到空间中已有记忆影响。

Mock 是有限规则的测试替身，不是通用自然语言模型。未匹配文本可能产生 `mock_adapter_no_pattern` 等提示；不能以此评价真实模型抽取质量。也可以用“当时喜欢什么编程语言”观察缺少历史日期时的澄清：系统应要求补充信息，不调用回答阶段。

本启动命令没有真实模型切换参数，也不会因填写 `.env` 就自动转为 Qwen。真实服务适配与已保存的诊断记录见[独立后端验收目录](../validation/README.md)；真实回归需单独明确运行范围及预算。

## 4. 数据与接口

独立工作台默认数据库是 `runs/temporal-memory-next/memory.sqlite3`，运行记录保存到同目录的独立运行库。浏览、查询和历史读取通过 `/api/rebuild` 接口访问；不会自动迁移旧会话。

前端区分运行终态和业务结果：执行完成仍可能需要澄清；写入失败仍可能已经保存来源或部分记忆。图谱刷新是独立读取，其失败不撤销已提交的记忆。详细字段、时间参数、SSE 恢复和错误格式以[接口契约](../INTERFACE_CONTRACTS.md)为准。

`known_as_of` 限定系统获知截止，`valid_on` 指定事实日期。二者含义不同，缺少日期也不表示普通记忆无法保存。需要查时间规则时，阅读[项目需求](../PROJECT.md)及接口契约中的时间章节。

## 5. 离线检查

检查契约快照、生成的前端类型和构建：

```powershell
.\.venv\Scripts\python.exe .\scripts\export_next_contracts.py --check
npm --prefix frontend run contracts:check
npm --prefix frontend run build
```

运行独立后端测试，命令中的 `rg` 是 ripgrep：

```powershell
$contractTests = @(rg --files tests -g 'test_next*.py' -g 'test_temporal_memory_next.py')
& .\.venv\Scripts\python.exe -m pytest @contractTests -q
```

2026-11-23 的接口验收为 **242 项通过**；浏览器另有 **14 项**隔离场景及 **6 项**实际 HTTP/SQLite Mock 联通检查。这里只引用该次记录，不代表每次本地运行都已自动通过，也不代表真实模型或整个旧包已完成验收。浏览器复跑命令与工具前提见[版本说明](../contracts/v1.0.0/RELEASE_NOTES.md)。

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
