# TemporalMemory

《基于时序知识图谱与语义推理的 Agent 动态记忆演化系统》

TemporalMemory 将中文对话整理为带来源、时间和历史版本的记忆，支持自然语言召回、状态查询及有证据的有限图谱关联。项目重点是记忆演化的正确性、可追溯性和可验证的实验结果。

当前开发核心是独立包 `temporal_memory_next`。旧 `temporal_memory`、旧在线入口、数据库和实验继续保留；默认主入口的一次性切换尚未验收。

| 版本 | 当前值 |
| --- | --- |
| 独立后端实现 | **0.2.0a1** |
| 接口契约包 | **1.5.0** |
| 根 Python 项目 / 前端包 | **0.1.0** |

契约 1.5.0 增加独立评分报告，逐题保留执行状态、缺失标注与指标分母。四方案使用同一可见截止与证据预算完成离线对照。11 月 Next 原始调用记录仍有缺件。[Wave 4 验收记录](docs/validation/next/WAVE4_ACCEPTANCE.md) · [1.5.0 版本说明](docs/contracts/v1.5.0/RELEASE_NOTES.md)

契约 1.4.0 支持取消仍在排队的运行，保留同一运行的回执与事件。模型传输记录可观测阶段耗时、错误分类及收到的响应体。[1.4.0 版本说明](docs/contracts/v1.4.0/RELEASE_NOTES.md) · [传输与队列验收](docs/validation/next/WAVE3_STABILITY.md)

契约 1.3.0 增加 UTF-8 JSONL 来源批量导入、导出与回执。独立后端默认使用有界词面召回，也可注入向量重排。Wave 2 以离线场景和本机模拟 HTTP 服务验证候选覆盖与适配器替换，真实 BGE-M3 服务质量尚待验证。[Wave 2 验收](docs/validation/next/WAVE2_SCALE.md) · [1.3.0 版本说明](docs/contracts/v1.3.0/RELEASE_NOTES.md)

契约 1.2.0 支持定点修订历史段、确认或忽略待处理提案，并按可见快照分页返回证据。每项提案的提交进度、条件依据和时间资格分别可查。[1.2.0 版本说明](docs/contracts/v1.2.0/RELEASE_NOTES.md) · [Wave 1 验收](docs/validation/next/WAVE1_ACCEPTANCE.md)

契约 1.1.0 区分当前版本的直接来源与累计修订来源。2026-11-25 的 M3 验收通过 **401 项独立后端测试**、14 项隔离浏览器场景及 6 项实际 HTTP/SQLite 的 Mock 联通检查，新增真实模型调用为 0。真实模型诊断和正式研究实验分别登记。[1.1.0 版本说明](docs/contracts/v1.1.0/RELEASE_NOTES.md) · [M3 验收](docs/validation/next/SOURCE_REVISIONS_V1.md) · [Wave 0 复验](docs/validation/next/WAVE0_BASELINE.md)

## 快速启动独立工作台

在仓库根目录执行。首次使用请先按[安装与运行指南](docs/guides/GETTING_STARTED.md)准备 `.venv` 和前端依赖。

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Next.ps1 -BuildFrontend
```

打开 <http://127.0.0.1:8010/?backend=next>。启动器在当前终端运行后端，并由后端提供已构建的前端；按 `Ctrl+C` 停止。数据写入 `runs/temporal-memory-next/`。

默认使用 **Mock**，不调用真实模型。可先写入“我喜欢 Python、Go、Rust”，再问“我喜欢什么编程语言”。Mock 仅支持有限测试模式，不能代表任意自然语言抽取能力。查看实际接口可打开 <http://127.0.0.1:8010/docs>。

使用项目 `.env` 配置的真实聊天模型启动同一工作台，在仓库根目录运行以下命令，打开 <http://127.0.0.1:8010/?backend=next>。真实会话保存在 `runs/next-live/`。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Next-Live.ps1
```

## 文档入口

从[文档导航](docs/README.md)开始，按需要选择：

| 要做的事 | 文档 |
| --- | --- |
| 了解需求、时间语义和研究范围 | [PROJECT](docs/PROJECT.md) |
| 查看当前模块、任务和后续计划 | [PLAN](PLAN.md) |
| 开发 API、前端或模型适配 | [接口契约](docs/INTERFACE_CONTRACTS.md) · [OpenAPI](docs/contracts/v1.5.0/openapi.json) |
| 安装、启动、停止和离线验证 | [运行指南](docs/guides/GETTING_STARTED.md) |
| 查看模块调用、Phoenix 与架构对照 | [观察工具指南](docs/guides/OBSERVABILITY.md) |
| 核对批次验收与真实失败 | [独立后端验收](docs/validation/README.md) · [P5 协议与历史](docs/PHASE5.md) |
| 查阅决策及开发过程 | [DECISIONS](docs/DECISIONS.md) · [DEVLOG](docs/DEVLOG.md) |
| 复核旧架构、旧命令和实验 | [历史归档](docs/archive/README.md) |

旧 `Start-TemporalMemory.ps1` 继续服务原在线链。不同代实现、协议和实验结果分别阅读；本 README 的当前版本不覆盖旧记录。
