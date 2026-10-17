# TemporalMemory

《基于时序知识图谱与语义推理的 Agent 动态记忆演化系统》

TemporalMemory 是一个面向中文单用户场景的独立研究原型，目标是把对话中的动态事实整理为带时间、来源和版本的记忆，并支持有证据路径的有限图查询。当前已完成 **Phase 0–4：工程初始化、数据与时间契约、动态记忆管理、真实模型接入、时序图谱与有限证据路径**。正式效果评估、API 和 Web 演示尚未实现。

需求依据：[docs/PROJECT.md](docs/PROJECT.md)。阶段任务见 [TASKS.md](TASKS.md)，架构边界见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 本地开发

需要 Python 3.11 或更新版本。离线开发和 Mock 验证不需要 GPU、模型权重或外部服务。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
```

macOS / Linux 使用 `.venv/bin/python` 代替上述 Python 路径。

图谱、API、Web、本地模型推理的依赖分别声明为可选组，按需安装。HTTP 模型接入无需下载权重；`.env` 解析使用可选的 `services` 依赖组。

Phase 1 提供 `temporal_memory.contracts` 中的严格、不可原地修改的数据模型，以及 `temporal_memory.temporal.resolve_date_expression`。明确日期和少量相对日期可解析为日期或可能日期范围；不支持的表达返回 `None`。相对日期使用带时区的消息记录时间作参照，原文随结果保存。未知事实时间不会自动填入记录时间。

## Phase 2 离线回放

```powershell
.\.venv\Scripts\python scripts/replay_phase2.py
# 可选：保存合成演示数据，重复运行相同请求会复用原结果
.\.venv\Scripts\python scripts/replay_phase2.py --database phase2-demo.sqlite3
```

脚本使用人工结构化输入与 Mock 分析，依次输出 ADD、MERGE、COEXIST、CONFIRM、IGNORE、SUPERSEDE。SQLite 保存原消息、每次修订快照、来源链接和决策审计。具体研究规则见 [Phase 2 策略](docs/PHASE2_POLICY.md)。

业务入口为 `temporal_memory.memory.MemoryManager`，持久化入口为 `temporal_memory.storage.SQLiteStore`。`ingest(IngestRequest)` 在事务中重新校验输入并决定写入；请求需显式携带来源、候选、语义分析和带时区的处理时间。`accepted(user_id, known_at=...)` 查询系统已接受的最新陈述，`at(user_id, day, known_at=...)` 查询指定日期并分别返回确定与不确定结果。空结束日期不表示持续有效。

## Phase 3 模型接入

```powershell
.\.venv\Scripts\python scripts/verify_phase3.py --mock
# 真实服务：先填写 .env，字段见 .env.example
.\.venv\Scripts\python scripts/verify_phase3.py --env-file .env --output runs/phase3-live-report.json
```

已通过用户配置的 Qwen/BGE 服务验证中文抽取、语义分析、检索和 `ADD → SUPERSEDE` 更新。针对本次 Qwen3.5 服务，验证时使用 `TEMPORAL_MEMORY_ENABLE_THINKING=false` 和 `TEMPORAL_MEMORY_TIMEOUT_SECONDS=90`；复现命令见 [模型接入说明](docs/PHASE3_MODELS.md)，实际结果与边界见 [验证记录](docs/PHASE3_VERIFICATION.md)。这只是开发验证，正式效果评估留待 Phase 5。

`ModelMemoryPipeline` 在事务外完成模型调用和结构校验，再批量原子写入。输出无效时拒绝该消息的写入，真实服务失败不会自动切换到 Mock。模型、提示词和检索配置随请求记录；模型输出不直接决定数据库动作。

## Phase 4 图谱与证据路径

```powershell
.\.venv\Scripts\python -m pip install -e ".[dev,graph]"
.\.venv\Scripts\python scripts/verify_phase4.py --output runs/phase4
```

打开 `runs/phase4/graph.html` 查看日期图谱与 1–2 跳证据；另有 `latest.html` 和 `history.html`。图谱由 SQLite 已接受事实重建，边附修订和来源；未知日期/条件单列待核对，历史版本不混入最新认知。该脚本使用人工合成输入，无模型调用。

已有数据库可通过 `scripts/export_graph.py` 只读导出。接口、查询语义和命令见 [图谱说明](docs/PHASE4_GRAPH.md)，实际测试与浏览器验收限制见 [验证记录](docs/PHASE4_VERIFICATION.md)。

## Phase 5 实验评估

已完成数据审计、能力分析和最小离线评测框架，正式基线与真实模型实验尚未开展。能力矩阵、评分协议、扩展设计、计划、审计结果与复现命令统一见 [docs/PHASE5.md](docs/PHASE5.md)。虚拟环境统一使用 `.venv`。

## 目录

```text
docs/                    需求、架构、决策和开发记录
src/temporal_memory/     契约、时间、模型、记忆、SQLite、图谱与证据路径
configs/                显式模型、谓词与更新策略配置样例
tests/                   pytest 基础环境和后续业务测试
data/samples/            仅存放脱敏的小型演示样例
experiments/             实验方案和可复现实验脚本（后续阶段）
scripts/                 更新回放、模型验证、图谱回放与只读导出
TASKS.md                 分阶段任务与验收标准
```

不提交私人对话、密钥、模型权重、数据库实例或大型评测数据。运行显式选择真实服务的命令才会调用模型接口。
