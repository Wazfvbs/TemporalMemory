# TemporalMemory

《基于时序知识图谱与语义推理的 Agent 动态记忆演化系统》

TemporalMemory 是一个面向中文单用户场景的独立研究原型，目标是把对话中的动态事实整理为带时间、来源和版本的记忆，并支持有证据路径的有限图查询。当前已完成 **Phase 0–4**，开展了 P5 开发诊断，并提供本地审查工作台。当前暂停业务开发，优先审查现有结果；正式效果评估和 Phase 6 服务尚未完成。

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

已完成数据审计、能力分析和最小离线框架，并实现 B0/B2/Ours/路径时间消融的状态型执行器，开展 7 场景真实 dev 诊断预跑。用户选择暂不批准 Track A；模型截断与校验失败保留统计，正式 validation/test 尚未开展。能力矩阵、审核协议、实际预跑记录与复现命令统一见 [docs/PHASE5.md](docs/PHASE5.md#dev-pilot)。虚拟环境统一使用 `.venv`。

离线结构化回放（不调用模型）：

```powershell
.\.venv\Scripts\python scripts/run_phase5.py --mode structured --output runs/phase5/my-structured-run
.\.venv\Scripts\python scripts/score_phase5_run.py --run runs/phase5/my-structured-run
```

输出目录须为新目录；其中使用显式 Mock embedding，不作为真实 BGE 质量实验。真实入口仅允许有调用上限的 5–10 个 dev 场景，费用未知时不报告金额。

## 审查工作台

```powershell
.\.venv\Scripts\python scripts/review_phase5.py --open
```

打开 <http://127.0.0.1:8765/>，默认查看 `live-dev-v2`。可按层次筛选问题线索，逐事件对照原文、抽取、语义关系及写入；查看版本快照、四方案查询、来源图、调用错误和 Token。审查笔记保存在浏览器，可导出 JSON；不代表批准 Track A。

工作台仅读取已有 dev 产物，不调用模型、不改数据库或标准答案。无需额外运行依赖，完整使用指引与观测限制见 [Phase 5 审查说明](docs/PHASE5.md#review)。本地完整轨迹在被 Git 忽略的 `runs/phase5/`；新克隆只有摘要时，需复制已有轨迹才能逐条审查，不会自动补跑。

**审批报告**：打开 [网页审批](http://127.0.0.1:8765/#view=approval)，查看 81 项 AI 初审意见，按对象/建议/进度筛选，逐项修改结论、理由和建议更正内容。输入自动保存浏览器草稿，可导出、重新导入；不改变正式批准。完整报告在 [phase5_ai_review_v1.json](experiments/reports/phase5_ai_review_v1.json)，汇总与操作见 [审批说明](docs/PHASE5.md#approval)。没有本机运行轨迹时仍可阅读报告中的原始证据。

**发给外部评审**：根目录的 [TemporalMemory-Review-v1.zip](TemporalMemory-Review-v1.zip) 约 79 KiB，解压后双击 HTML 即可审批，无需安装、启动服务或联网。也可直接发送 [单文件 HTML](TemporalMemory-Review-v1.html)。请评审者填写姓名/代号，导出审批 JSON 发回；该文件与原审批网页兼容，原 HTML 本身不会携带其填写意见。打包与使用说明见 [离线包](docs/PHASE5.md#offline-package)。

**当前裁定**：用户已采纳全部 AI 建议，保留通过/修订/暂缓，冻结 19 查询的限定答案范围。真实 v2 旧输出离线复评为 B0 14/19，B2/Ours/消融均 11/19，新增模型调用 0；不是正式实验。网页可查看裁定及复评；原 AI 报告和 v1 离线包保留历史状态，详见 [用户裁定](docs/PHASE5.md#ratification)。动作 F1、完整状态指标及付费批量仍未批准。

**V3 评测验收**：已按用户确认的四项规则完成协议旁路与离线回归，新增 54 项人工/Mock 测试，完整 **304 passed**。原答案、预测和 P4 算法保持不变；模态、未知条件、替代充分证据和获知时间分别核验。真实 v2 的 31 条策略执行与原规则一致，但仍有抽取/最终状态错误；19 题答案比例未变。查阅 [协议差异、失败案例与修复预算](docs/PHASE5.md#reliable-v3) 和 [新版诊断报告](experiments/reports/phase5_protocol_v3_regression.json)。本轮模型调用 0，阶段 C 仅为修复计划。

## 目录

```text
docs/                    需求、架构、决策和开发记录
src/temporal_memory/     契约、时间、模型、记忆、SQLite、图谱与证据路径
configs/                显式模型、谓词与更新策略配置样例
tests/                   pytest 基础环境和后续业务测试
data/samples/            仅存放脱敏的小型演示样例
experiments/             来源锁、待审旁路标注与开发预跑摘要
scripts/                 更新回放、模型验证、评估与本地审查入口
TASKS.md                 分阶段任务与验收标准
```

不提交私人对话、密钥、模型权重、数据库实例或大型评测数据。运行显式选择真实服务的命令才会调用模型接口。
