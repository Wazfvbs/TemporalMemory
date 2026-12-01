# TemporalMemory

《基于时序知识图谱与语义推理的 Agent 动态记忆演化系统》

TemporalMemory 将中文对话整理为带来源、时间和历史版本的记忆，支持自然语言召回、状态查询及有证据的有限图谱关联。项目重点是记忆演化的正确性、可追溯性和可验证的实验结果。

当前开发核心是独立包 `temporal_memory_next`。旧 `temporal_memory`、旧在线入口、数据库和实验继续保留；默认主入口的一次性切换尚未验收。

| 版本 | 当前值 |
| --- | --- |
| 独立后端实现 | **0.2.0a1** |
| 接口契约包 | **1.1.0** |
| 根 Python 项目 / 前端包 | **0.1.0** |

当前版本用于开发验收。M3 的来源引用与版本变化见 [1.1.0 验收](docs/validation/next/SOURCE_REVISIONS_V1.md)。此前的[接口契约验收](docs/contracts/v1.0.0/RELEASE_NOTES.md)记录了 242 项 Python 测试、14 项浏览器场景和 6 项实际 HTTP/SQLite 的 Mock 联通检查通过；这不代表真实模型准确率或正式基准评测已经通过。

## 快速启动独立工作台

在仓库根目录执行。首次使用请先按[安装与运行指南](docs/guides/GETTING_STARTED.md)准备 `.venv` 和前端依赖。

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Next.ps1 -BuildFrontend
```

打开 <http://127.0.0.1:8010/?backend=next>。启动器在当前终端运行后端，并由后端提供已构建的前端；按 `Ctrl+C` 停止。数据写入 `runs/temporal-memory-next/`。

默认使用 **Mock**，不调用真实模型。可先写入“我喜欢 Python、Go、Rust”，再问“我喜欢什么编程语言”。Mock 仅支持有限测试模式，不能代表任意自然语言抽取能力。查看实际接口可打开 <http://127.0.0.1:8010/docs>。

## 文档入口

从[文档导航](docs/README.md)开始，按需要选择：

| 要做的事 | 文档 |
| --- | --- |
| 了解需求、时间语义和研究范围 | [PROJECT](docs/PROJECT.md) |
| 查看当前模块、任务和后续计划 | [PLAN](PLAN.md) |
| 开发 API、前端或模型适配 | [接口契约](docs/INTERFACE_CONTRACTS.md) · [OpenAPI](docs/contracts/v1.1.0/openapi.json) |
| 安装、启动、停止和离线验证 | [运行指南](docs/guides/GETTING_STARTED.md) |
| 查看模块调用、Phoenix 与架构对照 | [观察工具指南](docs/guides/OBSERVABILITY.md) |
| 核对批次验收与真实失败 | [独立后端验收](docs/validation/README.md) · [P5 协议与历史](docs/PHASE5.md) |
| 查阅决策及开发过程 | [DECISIONS](docs/DECISIONS.md) · [DEVLOG](docs/DEVLOG.md) |
| 复核旧架构、旧命令和实验 | [历史归档](docs/archive/README.md) |

旧 `Start-TemporalMemory.ps1` 继续服务原在线链。不同代实现、协议和实验结果分别阅读；本 README 的当前版本不覆盖旧记录。
