# TemporalMemory

《基于时序知识图谱与语义推理的 Agent 动态记忆演化系统》

TemporalMemory 是一个面向中文单用户场景的独立研究原型，目标是把对话中的动态事实整理为带时间、来源和版本的记忆，并支持有证据路径的有限图查询。当前已完成 **Phase 0–4**、P5 协议、开发回归和断言 v3 单轮真实测试。真实测试部分通过，正式效果评估和 Phase 6 服务尚未完成。

需求依据：[docs/PROJECT.md](docs/PROJECT.md)。阶段任务见 [TASKS.md](TASKS.md)，架构边界见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

最新 [断言 v3 真实测试](docs/PHASE5.md#layered-live-validation)：51 请求（Qwen 29、BGE 22），接口失败/截断 0，12/12 原文留存，10 消息候选完整通过、1 部分保留、1 拒绝；源事实仍有遗漏。原 11 题范围内 B0 **7/11**、B2/Ours **9/11**，后两者答案和证据充分均 9/11。S6 独立历史视图已真实生成有界证明，主基线未混入该结果；S1 漏抽项目语言/偏好子模态、S2 实体引用和独立观察视图问题保留，图路径仍 0。**484 passed**，233 历史文件及 49 业务源码核验不变；详见 [报告](experiments/reports/phase5_layered_live_validation_v1.json)。这是开发诊断，不宣称算法优势。

此前 [断言 v3 离线修复](docs/PHASE5.md#layered-repairs) 保留分层校验、retain 防误丢弃、受约束实体与独立时间字段的验收。全部 16 份旧回复逐条重放，12 消息最后回复为 11 完整/1 部分、14 条断言；三个误 IGNORE 改为 CONFIRM，469 测试、230 历史文件不变。旧 [离线报告](experiments/reports/phase5_layered_repairs_v1.json) 和 [公开夹具](experiments/fixtures/assertion_v3/saved_replies_v1.json) 不改，可无 API 查收：

```powershell
.\.venv\Scripts\python scripts/verify_layered_repairs.py --output runs/layered-review-next
```

上次 [真实验证](docs/PHASE5.md#assertion-live-validation) 仍保留原结果：37 次请求（Qwen 25、BGE 12），12/12 原文留存、8/12 消息通过抽取；B0/B2/Ours 在当轮批准范围内均 7/11，版本化答案及证据充分仅 5/11。不能用本轮离线修复改写这些分数或宣称算法优势，详见 [原报告](experiments/reports/phase5_assertion_live_validation_v1.json)。

此前离线修复见 [PHASE5 第 18 节](docs/PHASE5.md#assertion-repairs)：显式 `assertion-v2` 保存原文与失败回复、独立判断多值兼容、分开当前自述和有界历史推导。原入口和 P4 图谱继续可用，新能力未混入旧成绩。可复现离线查收：

```powershell
.\.venv\Scripts\python scripts/run_assertion_memory.py --input experiments/fixtures/assertion_v2/s6.json --output runs/assertion-review-next
```

输出须为新目录，查看其 `report.json` 的原文处理、断言、已接纳事实、每次回复及查询证据。该入口仅使用人工 Mock，未读取 `.env`；旧审批网页和分发包仍为原快照。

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

输出目录须为新目录；其中使用显式 Mock embedding，不作为真实 BGE 质量实验。普通真实入口允许有调用上限的 5–10 个 dev 场景；已授权单轮 S1/S2/S6 使用独立严格配置，费用未知时不报告金额。

## 审查工作台

```powershell
.\.venv\Scripts\python scripts/review_phase5.py --open
```

打开 <http://127.0.0.1:8765/>，默认查看 `live-dev-v2`。可按层次筛选问题线索，逐事件对照原文、抽取、语义关系及写入；查看版本快照、四方案查询、来源图、调用错误和 Token。审查笔记保存在浏览器，可导出 JSON；不代表批准 Track A。

工作台仅读取已有 dev 产物，不调用模型、不改数据库或标准答案。无需额外运行依赖，完整使用指引与观测限制见 [Phase 5 审查说明](docs/PHASE5.md#review)。本地完整轨迹在被 Git 忽略的 `runs/phase5/`；新克隆只有摘要时，需复制已有轨迹才能逐条审查，不会自动补跑。

**审批报告**：打开 [网页审批](http://127.0.0.1:8765/#view=approval)，查看 81 项 AI 初审意见，按对象/建议/进度筛选，逐项修改结论、理由和建议更正内容。输入自动保存浏览器草稿，可导出、重新导入；不改变正式批准。完整报告在 [phase5_ai_review_v1.json](experiments/reports/phase5_ai_review_v1.json)，汇总与操作见 [审批说明](docs/PHASE5.md#approval)。没有本机运行轨迹时仍可阅读报告中的原始证据。

**发给外部评审**：根目录的 [TemporalMemory-Review-v1.zip](TemporalMemory-Review-v1.zip) 约 79 KiB，解压后双击 HTML 即可审批，无需安装、启动服务或联网。也可直接发送 [单文件 HTML](TemporalMemory-Review-v1.html)。请评审者填写姓名/代号，导出审批 JSON 发回；该文件与原审批网页兼容，原 HTML 本身不会携带其填写意见。打包与使用说明见 [离线包](docs/PHASE5.md#offline-package)。

**当前裁定**：用户已采纳全部 AI 建议，保留通过/修订/暂缓，冻结 19 查询的限定答案范围。真实 v2 旧输出离线复评为 B0 14/19，B2/Ours/消融均 11/19，新增模型调用 0；不是正式实验。网页可查看裁定及复评；原 AI 报告和 v1 离线包保留历史状态，详见 [用户裁定](docs/PHASE5.md#ratification)。动作 F1、完整状态指标及付费批量仍未批准。

**V3 评测验收（A/B 历史记录）**：按用户确认的四项规则完成旁路与离线回归，当时新增 54 项测试、完整 304 passed。原答案、预测和 P4 算法保持不变；真实 v2 31 条策略执行与原规则一致，仍有抽取/最终状态错误，19 题答案比例未变。详见 [协议与验收](docs/PHASE5.md#reliable-v3) 和 [诊断报告](experiments/reports/phase5_protocol_v3_regression.json)。

**阶段 C 最小修复**：新增 37 项测试，完整 **341 passed**。已修订事实/计划与兼容关系 Prompt、受限模态防错、UNKNOWN 的已知证据/缺口解释及截断重试；未修改六动作、V3/gold、19 题范围、图谱或 SQLite 版本逻辑。旧答案冻结重放中证据支持改善，不能据此声称新模型准确率或图谱优势；S1/S2 真实恢复率仍待调用验证。本轮 API 调用 0，报告与预算见 [PHASE5 第 15 节](docs/PHASE5.md#minimal-repairs)。

**随后真实回归**：S1/S2/S6 单轮 44 请求（Qwen 28、BGE 16），2 次传输错误、0 截断，已知 32,860 Token，费用未知。11 道范围内批准题 B0 7/11，B2/Ours/消融各 5/11，比旧同范围各少对 1 题；S1 共存未修复，S2 抽出事实但原文校验失败，S6 已批准答案及证据 3/3。全 15 题、全 dev 304 分母及未支持结果保留，不宣称算法优势。全量 353 项测试及随后 5 项新增审计测试通过；详见 [真实回归报告](docs/PHASE5.md#live-regression)。

**逐字段审查**：[PHASE5 第 17 节](docs/PHASE5.md#decision-review) 提供 S1 完整决策字段/Prompt/规则门槛、S2 六次抽取请求及失败位置、S6 全断言留存的新要求与未实施设计；审查材料不改旧模型输出、评分、数据库或图谱。

```powershell
.\.venv\Scripts\python scripts/verify_minimal_repairs.py --output runs/phase5-minimal-repairs-next
```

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
