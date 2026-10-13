# TemporalMemory

《基于时序知识图谱与语义推理的 Agent 动态记忆演化系统》

TemporalMemory 是一个面向中文单用户场景的独立研究原型，目标是把对话中的动态事实整理为带时间、来源和版本的记忆，并支持有证据路径的有限图查询。当前仅完成 **Phase 0：项目初始化与架构设计**；业务功能尚未实现。

需求依据：[docs/PROJECT.md](docs/PROJECT.md)。阶段任务见 [TASKS.md](TASKS.md)，架构边界见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 本地开发

需要 Python 3.11 或更新版本。Phase 0 不需要 GPU、模型权重或外部服务。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
```

macOS / Linux 使用 `.venv/bin/python` 代替上述 Python 路径。

图谱、API、Web 的依赖已声明为可选组，待相应阶段接入。模型推理依赖及模型版本将在 Phase 3 确认后配置，避免初始化时下载大体积模型。

## 目录

```text
docs/                    需求、架构、决策和开发记录
src/temporal_memory/     可安装的 Python 包；各子包暂为模块边界
tests/                   pytest 基础环境和后续业务测试
data/samples/            仅存放脱敏的小型演示样例
experiments/             实验方案和可复现实验脚本（后续阶段）
TASKS.md                 分阶段任务与验收标准
```

不提交私人对话、模型权重、数据库实例或大型评测数据。仓库当前不会自动连接任何模型服务。
