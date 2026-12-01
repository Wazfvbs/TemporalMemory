# 历史实现与既有实验：证据、范围和状态说明

核对日期：2026-11-23。本文件为 [历史任务](HISTORY_TASKS.md) 提供出处，不重新执行实验，也不修改原记录。章节中的测试数量是**各次历史验收**，不是本次全量结果；成功运行、业务正确、正式研究结论分别判断。所有链接相对于本文件。

## 工程初始化及风险登记
applies-to: [hist-p0-package, hist-p0-toolchain, hist-p0-documents, hist-p0-risks]

Phase 0 已建立独立 Python 工程、Mock 可开发的轻量依赖和文档职责；最初风险是模型结构化输出、时间边界、候选遗漏及图路径证据。初始架构文档只更新到早期实现，不能代替独立后端的新结构图。

依据：[DEVLOG](../DEVLOG.md) 的「2026-10-13」初始化记录、[DECISIONS](../DECISIONS.md) 的「独立仓库结构」「轻量核心与可选依赖」；[pyproject.toml](../../pyproject.toml)、[ARCHITECTURE](../archive/legacy/ARCHITECTURE.md)、[TASKS](../../TASKS.md) 的 Phase 0 区块。

## 领域契约与日期语义
applies-to: [hist-p1-contracts, hist-p1-time-policy, hist-p1-date-parser, hist-p1-invariants]

原始契约区分消息、记忆、关系和决策；日期按日闭区间，简单相对日期以消息记录时间为参照并保留原文。空结束边界只表示未知，不构成无限持续的证明。这是后续共享时间判定的历史前提。

依据：[DECISIONS](../DECISIONS.md)「2026-10-13 — Phase 1 日期解释」；[contracts/models.py](../../src/temporal_memory/contracts/models.py)、[temporal/dates.py](../../src/temporal_memory/temporal/dates.py)、[TASKS](../../TASKS.md) 的 Phase 1 区块。

## 六动作与版本化存储
applies-to: [hist-p2-policy, hist-p2-candidates, hist-p2-storage, hist-p2-views, hist-p2-regression]

Phase 2 实现属性候选、独立关系分析与受控策略，以及 SQLite 事务、版本、来源和更新事件。重复自动合并限定为同内容同条件同时间；明确取代还要求目标与日期可判定；追溯更正、同日冲突和歧义保护进入确认。这里描述的是冻结的六动作系统，不是新后端的变化模型。

依据：[PHASE2_POLICY](../archive/legacy/PHASE2_POLICY.md)、[storage/sqlite.py](../../src/temporal_memory/storage/sqlite.py)、[retrieval/candidates.py](../../src/temporal_memory/retrieval/candidates.py)、[contracts/updates.py](../../src/temporal_memory/contracts/updates.py)；[TASKS](../../TASKS.md) Phase 2 完成记录。

## 模型接入、真实服务与未验证部署
applies-to: [hist-p3-adapters, hist-p3-live-services, hist-p3-model-audit, hist-p3-pipeline, hist-p3-retrieval-diagnostic, hist-p3-local-runtime]

Phase 3 已通过已有 HTTP Qwen/BGE 服务的有限真实验证，并保存配置和输出记录；模型请求在事务外 prepare，提交时校验一致性。可选本地模型适配器存在，不代表本地 GPU、量化或下载流程已经通过真实验收。开发 Recall@3 只支持当时小样本结论。

依据：[PHASE3_MODELS](../archive/legacy/PHASE3_MODELS.md)、[PHASE3_VERIFICATION](../archive/legacy/PHASE3_VERIFICATION.md) 的模型配置、实际验证及限制；[providers/http.py](../../src/temporal_memory/providers/http.py)、[providers/local.py](../../src/temporal_memory/providers/local.py)、[retrieval/smoke.py](../../src/temporal_memory/retrieval/smoke.py)。

## P4 图投影与有限路径
applies-to: [hist-p4-policy, hist-p4-projection, hist-p4-time-paths, hist-p4-path-validation, hist-p4-export, hist-p4-acceptance]

P4 从已接受事实和一致数据库快照生成 NetworkX 多重有向图，支持显式别名、当前/历史认知、条件三态及最多两跳证据路径；替代链是独立审计关系。用户于 2026-10-17 确认 P4；当时无法完成自动浏览器操作的限制保留，不用后续前端测试改写这次验收。

依据：[PHASE4_GRAPH](../archive/legacy/PHASE4_GRAPH.md)、[PHASE4_VERIFICATION](../archive/legacy/PHASE4_VERIFICATION.md)、[DECISIONS](../DECISIONS.md)「2026-10-17 — P4 验收确认与 P5 计划」；[graph/projection.py](../../src/temporal_memory/graph/projection.py)、[graph/visualization.py](../../src/temporal_memory/graph/visualization.py)。

## P5 原始数据审计与适用范围
applies-to: [hist-p5-dataset-audit, hist-p5-capability-matrix, hist-p5-input-isolation, hist-p5-dev-sidecars, hist-p5-minimum-runner, hist-p5-action-units, hist-p5-query-adapter]

首轮校验保留压缩包、成员哈希、Schema、划分及 manifest 警告。S1–S7 按任务能力区分四类支持状态；数据是合成诊断初稿，不是已独立审核的正式 Benchmark。开发侧包含 38 查询、29 候选动作、14 状态单元；输入与 gold 分开，动作评价不得简单重命名两套标签。

依据：[PHASE5 §2 能力矩阵](../PHASE5.md#capabilities)、[§3 协议](../PHASE5.md#protocol)、[§7 审计](../PHASE5.md#audit)、[§9 P5.1](../PHASE5.md#dev-pilot)；[dev_review_v1.json](../../experiments/annotations/dev_review_v1.json)、[evaluation/inputs.py](../../src/temporal_memory/evaluation/inputs.py)、[evaluation/data.py](../../src/temporal_memory/evaluation/data.py)。

## 基线定义及真实开发预跑
applies-to: [hist-p5-baselines, hist-p5-fairness, hist-p5-dev-pilot, hist-p5-optional-baselines]

主实验执行器为 B0 append-only+Embedding、B2 时间版本化、Ours 共用 B2 写入加图路径，以及关闭路径时间检查的消融。中间事实计入预算；同写入的更新结果不能作为图贡献。七场景开发预跑及工程复测累计记录 184 请求（Qwen 115、BGE 69），金额未知。B1/B3 保留为可选对照，没有借开发结果宣称完成正式研究。

依据：[PHASE5 §6 基线与预算](../PHASE5.md#plan)、[§9 P5.2/P5.3 及实际结果](../PHASE5.md#dev-pilot)；[PROJECT 原方案](../archive/design/PROJECT_V0_3_20261123.md) §7 基线表与「至少 B0/B2/Ours；B1/B3 视时间可做」；[evaluation/experiment.py](../../src/temporal_memory/evaluation/experiment.py)。

## 正式评分与批量实验仍待完成
applies-to: [hist-p5-independent-review, hist-p5-native-action-score, hist-p5-state-metrics, hist-p5-full-coverage-report, hist-p5-formal-batch]

实现评分工具不等于获得正式可比较标注。原生动作 Macro-F1 需明确评价单位和分母；实际状态错误与动作代理指标分开；兼容分数与全量覆盖并列报告。独立审核及正式 validation/test 费用上限没有因为开发预跑授权而自动满足，正式付费批量任务仍受阻。

依据：[PHASE5 §3 评分口径](../PHASE5.md#protocol)、[§6 后续关卡](../PHASE5.md#plan)、[§9 评分与错误分类](../PHASE5.md#dev-pilot)、[§14.7 下一步](../PHASE5.md#reliable-v3)；[TASKS](../../TASKS.md) P5 未完成项。本文保留这些未完成要求，不安排在冻结旧包继续叠加功能。

## 审查页面、AI 报告与离线包
applies-to: [hist-review-workbench, hist-review-ai-report, hist-review-offline-package, hist-review-provenance]

审查工具已提供运行事件、输入/输出、存储快照、四方案结果和引用详情；81 个审查单元有 AI 初审及用户可编辑结论。独立 HTML/ZIP 可断网双击使用，审批/笔记可导出；AI 初稿、用户结论和自动草稿有独立来源。工具存在不构成外部评审已经完成的证据。

依据：[PHASE5 §10 审查工作台](../PHASE5.md#review)、[§11 AI 审批](../PHASE5.md#approval)、[§12 外部离线包](../PHASE5.md#offline-package)；[phase5_ai_review_v1.json](../../experiments/reports/phase5_ai_review_v1.json)、[workbench/server.py](../../src/temporal_memory/workbench/server.py)。

## 用户裁定与 19 题冻结范围
applies-to: [hist-review-ratification, hist-review-nineteen, hist-review-rescoring]

用户采纳 AI 初审后，记录为 33 通过、32 需修订、16 暂缓；正式限定开发查询范围冻结为 19 题，四份保存预测进行离线复评。这个批准范围表示题目和协议的有限适用性，不表示 Ours 回答正确，也不等于独立盲审；原分母与旧结果保留。

依据：[PHASE5 §13 裁定及复评](../PHASE5.md#ratification)、[§14.3 19 题核对](../PHASE5.md#reliable-v3)；[dev_review_v2.json](../../experiments/annotations/dev_review_v2.json)、[dev_protocol_v3.json](../../experiments/annotations/dev_protocol_v3.json)。

## V3 四项规则及离线评分验收
applies-to: [hist-v3-modality-scoring, hist-v3-operation-scoring, hist-v3-state-scoring, hist-v3-evidence-scoring, hist-v3-offline-regression]

V3 保留预测原文，独立判断模态/年份；固定候选和动作单位；状态匹配加入 modality、condition 三态及来源/时间；替代充分证据组仍受 known_as_of 约束。先做 54 项人工/Mock 正反例，再回放四次已有真实输出。评分协议测试通过不能反推真实抽取或系统状态已经正确。

依据：[PHASE5 §14.1–14.7](../PHASE5.md#reliable-v3)、[dev_protocol_v3.json](../../experiments/annotations/dev_protocol_v3.json)、[phase5_protocol_v3_regression.json](../../experiments/reports/phase5_protocol_v3_regression.json)、[phase5_protocol_v3_inputs.json](../../experiments/reports/phase5_protocol_v3_inputs.json)。

## S1/S2/S6 最小修复与请求稳定性
applies-to: [hist-c-error-tracing, hist-c-prompt-repair, hist-c-response-stability, hist-c-offline-validation]

阶段 C 追踪 S1 complementary 与保守策略、S2 已发生事实被抽为 PLAN、S6 UNKNOWN 缺少当前已知引用，调整有限 Prompt/语义校验及未知回答说明。截断不以同一预算重复请求；来源校验保持。历史离线总计 341 通过，修复覆盖 37 项新增用例，但仍需真实诊断。

依据：[PHASE5 §15.1 定位与15.2–15.5实施验收](../PHASE5.md#minimal-repairs)、[evaluation/unknown.py](../../src/temporal_memory/evaluation/unknown.py)、[providers/http.py](../../src/temporal_memory/providers/http.py)。

## 三场景实测及字段级原因复核
applies-to: [hist-c-live-regression, hist-c-field-review]

三场景真实回归记录 44 请求；固定可评分 11 题为 B0 7/11，其余 5/11，不能视为改进成功。S6 批准题与未批准错误 UNKNOWN 分开保留；随后形成 S1 全字段决策链、S2 请求/原文哈希及 S6 原始断言留存设计材料。

依据：[PHASE5 §16 真实结果](../PHASE5.md#live-regression)、[§17 决策审查](../PHASE5.md#decision-review)、[phase5_decision_review_v1.json](../../experiments/reports/phase5_decision_review_v1.json)、[phase5_s2_request_review_v1.json](../../experiments/reports/phase5_s2_request_review_v1.json)。

## 断言 v2：先留证据、再解释
applies-to: [hist-assertion-v2-retention, hist-assertion-v2-compatibility, hist-assertion-v2-history, hist-assertion-v2-validation]

assertion-v2 将来源先持久化，保留解析断言、失败响应与多维不确定性；分离关系分类与兼容判断，并增加当前自述和有界单迁移历史视图。405 项离线通过；37 个真实请求中 12 条原文全部留存、8/12 消息抽取通过，各方案 7/11，版本化证据充分仅 5/11。项目空格、可选迁移字段及 retain 错误仍在。

依据：[PHASE5 §18 留存修复](../PHASE5.md#assertion-repairs)、[§19 真实验证](../PHASE5.md#assertion-live-validation)；[storage/assertions.py](../../src/temporal_memory/storage/assertions.py)、[memory/compatibility.py](../../src/temporal_memory/memory/compatibility.py)、[temporal/assertion_history.py](../../src/temporal_memory/temporal/assertion_history.py)。

## 断言 v3：基础校验与可选约束分层
applies-to: [hist-assertion-v3-validation, hist-assertion-v3-retain, hist-assertion-v3-time, hist-assertion-v3-replay, hist-assertion-v3-live]

v3 保留基础严格校验，将可选迁移字段失败局部化，修正 retain=false 误弃和可追溯实体格式解析，区分事件、观察与范围。16 份旧响应重放；真实单轮 51 请求（29 Qwen、22 BGE），12/12 原文留存，10 完整/1 部分/1 拒绝。B0 7/11，版本化方案均 9/11；本轮图路径为 0，不能宣称图谱带来增益。

依据：[PHASE5 §20 分层修复及重放](../PHASE5.md#layered-repairs)、[§21 真实测试与局限](../PHASE5.md#layered-live-validation)、[contracts/layered.py](../../src/temporal_memory/contracts/layered.py)、[extraction/assertions.py](../../src/temporal_memory/extraction/assertions.py)。

## 时间阶段一与二：统一资格、独立状态裁定
applies-to: [hist-time-shared-kernel, hist-time-sidecar-replay, hist-time-state-integration, hist-time-state-regression]

共享规则与版本化时间注释不把观察时间补成有效边界；状态裁定与兼容存储动作分开，旧观察退出最新资格仍保留历史。阶段一 32 项新增/516 历史总计、9 诊断/7 断言离线；阶段二总计 543，覆盖迟到证据、获知截止及明确/未知时间。都是离线结果，不是正式 P5 对照更新。

依据：[PHASE5 §22](../PHASE5.md#shared-temporal-stage1)、[§23](../PHASE5.md#shared-temporal-stage2)；[temporal/semantics.py](../../src/temporal_memory/temporal/semantics.py)、[temporal/annotations.py](../../src/temporal_memory/temporal/annotations.py)、[storage/state.py](../../src/temporal_memory/storage/state.py)。

## 时间阶段三：显式版本图谱入口
applies-to: [hist-time-graph-integration, hist-time-graph-budget, hist-time-graph-replay]

state-graph-v1 复用状态与共享时间资格，保留原 P4；每边有断言/来源/支持类型，演化关系与遍历事实分开。默认预算为 3 事实、3 不同断言、8000 字符，计入中间边和依赖。42 项新增、585 历史总计通过；9 查询及 7 探针对照主状态，既有 gold 和记录不变。

依据：[PHASE5 §24 图谱接入](../PHASE5.md#shared-temporal-stage3)、[graph/state.py](../../src/temporal_memory/graph/state.py)、[contracts/state_graph.py](../../src/temporal_memory/contracts/state_graph.py)。

## 回放工作台与模拟叙事画布
applies-to: [hist-ui-replay-flow, hist-ui-replay-review, hist-ui-replay-validation, hist-ui-narrative-canvas, hist-ui-canvas-proportions]

React/TypeScript/Vite/React Flow 工作台支持实际记录展开和截止联动；缺失耗时标为未记录。历史回放有 605 项后端总计及 21 浏览器检查；用户前端设计的 Light Narrative Canvas 是另一项纯模拟交付，30 浏览器检查、后端请求 0。后续中心高度与 Timeline 遮挡调整保留，不改变时间推断规则。

依据：[PHASE5 §25 回放](../PHASE5.md#workbench-replay)、[§26 模拟画布](../PHASE5.md#narrative-canvas)、[前端设计](../../frontend/前端设计.md)、[frontend/README](../../frontend/README.md)、[MemoryCanvas.tsx](../../frontend/src/canvas/MemoryCanvas.tsx)。

## online-v1 后端、SSE 与前端连接
applies-to: [hist-online-api, hist-online-events, hist-online-controls, hist-ui-online-binding, hist-ui-online-validation]

旧在线入口支持独立会话库、写入、查询草稿/查询、记忆/图谱、运行及 SSE；原文先保留，事务提交后报告成功，断线从序号恢复而不重发模型。前端保留同键恢复、部分失败和原模拟入口。相关后端由 108 到 109 项、在线 Mock 浏览器 23 项及模拟浏览器 30 项通过；这些不等于付费真实服务全部验收。

依据：[PHASE5 §27](../PHASE5.md#online-backend)、[§28](../PHASE5.md#online-canvas)；[api/app.py](../../src/temporal_memory/api/app.py)、[api/ledger.py](../../src/temporal_memory/api/ledger.py)、[canvas/useRun.ts](../../frontend/src/canvas/useRun.ts)、[canvas/OnlineApp.tsx](../../frontend/src/canvas/OnlineApp.tsx)。

## 三模式及可读输入过程结果
applies-to: [hist-ui-three-modes, hist-ui-readable-flow, hist-ui-memory-view, hist-ui-live-experience-review]

三模式分别是原模拟展示、S1–S7 手动提交真实模型和自由真实对话；不把模拟静态内容标为真实抽取。可读记忆卡片、实际阶段产物与来源详情逐步接入；S1/S3/S4 反馈后显示真实合并来源、当前/历史区别和纠错待处理。构建及有限回归完成，最新真实交互仍需用户逐项查收。

依据：[PHASE5 §29](../PHASE5.md#three-modes)、[§30](../PHASE5.md#readable-online-flow)、[§31](../PHASE5.md#memory-space-review)；[ExperienceMode.tsx](../../frontend/src/canvas/ExperienceMode.tsx)、[DevScenarios.tsx](../../frontend/src/canvas/DevScenarios.tsx)、[api/memory_space.py](../../src/temporal_memory/api/memory_space.py)。

## 旧内部 core 的前三批实现
applies-to: [hist-core-freeze-snapshot, hist-core-contracts, hist-core-write, hist-core-query, hist-core-offline-validation]

2026-10-25 的冻结快照保留 315 工作树文件、1021 证据文件和 123 数据库文件；旧包内部 core 建立 domain/application/ports，随后实现受控写入及确定性查询、证据包和澄清。批次一 24 契约测试，批次二相关 58/总计 663，批次三相关 64/总计 669；这批实现仍属于旧包，不能称作独立 next。

依据：[PHASE5 §32](../PHASE5.md#refactor-batch1)、[§33](../PHASE5.md#refactor-batch2)、[§34](../PHASE5.md#refactor-batch3)；[baseline-v1.json](../../experiments/refactor/baseline-v1.json)、[batch1](../../experiments/refactor/batch1-acceptance-v1.json)、[batch2](../../experiments/refactor/batch2-acceptance-v1.json)、[batch3](../../experiments/refactor/batch3-acceptance-v1.json)。

## 旧 api/v2 候选入口的边界
applies-to: [hist-core-v2-api, hist-core-v2-ui-adapter, hist-core-v2-validation]

旧 /api/v2 采用独立目录和显式结构化 Mock，缺真实 provider 时返回 model_required；前端添加传输适配但保持默认旧协议。67 相关测试/672 历史总计通过。运行事件是可恢复记录，不代表已经有后台队列；该候选也没有被此处标成已完成主入口切换。

依据：[PHASE5 §35](../PHASE5.md#refactor-batch4)、[batch4-acceptance-v1.json](../../experiments/refactor/batch4-acceptance-v1.json)、[api/v2.py](../../src/temporal_memory/api/v2.py)。

## Graphiti 对照骨架与尚未验证的结论
applies-to: [hist-graphiti-protocol, hist-graphiti-probe, hist-graphiti-adapter, hist-graphiti-live-comparison]

共同任务冻结、可见输入、预算及离线评分/环境探针已经交付；历史批次五相关 73 项通过。记录显示 Graphiti 未安装固定，真实对照未执行，没有答案正确率或证据质量对齐结论。固定版本、受限适配、公平协议和真实预算是后续前置；新独立后端同样不能继承不存在的胜出结果。

依据：[PHASE5 §36](../PHASE5.md#refactor-batch5)、[graphiti-common-v1.json](../../experiments/refactor/graphiti-common-v1.json)、[graphiti-environment-v1.json](../../experiments/refactor/graphiti-environment-v1.json)、[graphiti-comparison-status-v1.json](../../experiments/refactor/graphiti-comparison-status-v1.json)、[batch5-acceptance-v1.json](../../experiments/refactor/batch5-acceptance-v1.json)。

## 关系词表与真实输入边界
applies-to: [hist-open-vocabulary, hist-open-relations, hist-open-input-boundaries, hist-open-comparison-evidence]

旧在线模型链逐步把通用关系与对象类型解耦，接纳原文支持的新关系及限定词；新对象不必先存在于词表。日期表达、唯一空白差异允许可追溯解析；没有据此取消来源验证。兼容比较的伪造引用保留错误并标不确定，不把不存在的依据当作确定关系。

依据：[PHASE5 §37](../PHASE5.md#relation-vocabulary)、[§38](../PHASE5.md#open-relation-core)、[§39](../PHASE5.md#runtime-boundary-relaxation)；[DECISIONS](../DECISIONS.md) 的开放关系和输入边界记录。

## 查询服务、资格分层与 R1/R2/R3
applies-to: [hist-query-contracts, hist-query-time-qualification, hist-query-natural-entry, hist-query-r1-boundaries, hist-query-r2-carried, hist-query-r3-carried]

query-plan-v2/evidence-bundle-v1/answer-v1 将查询结果和回答分开；无显式日期的普通回忆不因未知边界一律拒绝，严格历史仍受限制。R1 已将执行移入 query.runtime，70 项相关测试通过。TASKS 中 R2 HTTP DTO 分离和 R3 图查询端口仍未勾选；独立后端重构替代旧包渐进式计划，不虚称这些旧依赖已经移除。

依据：[PHASE5 §40、40.1、40.2](../PHASE5.md#query-service-refactor)、[TASKS](../../TASKS.md)「整体重构 R1/R2/R3」、[DEVLOG](../DEVLOG.md)「2026-10-27」R1 条目、[query/runtime.py](../../src/temporal_memory/query/runtime.py)、[query/contracts.py](../../src/temporal_memory/query/contracts.py)。

## 自然问题到证据回答的完整链路
applies-to: [hist-query-answer-loop, hist-query-answer-validation, hist-query-intent-compiler, hist-query-hybrid-candidates, hist-query-question-write-separation, hist-query-open-interpretation, hist-query-seven-diagnostic]

问题链增加模型最终回答与引用校验，之后用小型意图编译成查询并通过属性/关键词/可选向量召回；移除模型在召回前自由拒绝宽泛问题的开关。历史记录包含 180 项相关/12 浏览器及后续 244 项相关检查。七题真实诊断 22 请求为 2 partial、3 fallback、2 failed；后续优化不是一次完整正式重测。疑问误写成断言的第三步仍是待转交需求。

依据：[PHASE5 §40.3](../PHASE5.md#natural-query-answer-loop)、[§40.4](../PHASE5.md#query-intent-compiler)、[§40.5](../PHASE5.md#query-hybrid-candidates)及相邻 40.6–40.8；[query/compiler.py](../../src/temporal_memory/query/compiler.py)、[retrieval/query.py](../../src/temporal_memory/retrieval/query.py)、[TASKS](../../TASKS.md)「查询职责重构」及第三步未完成项。

## 证据预算修正、四题及八题真实诊断
applies-to: [hist-query-evidence-selection, hist-query-four-diagnostic, hist-query-eight-diagnostic]

同一事实完成资格判断后可以选择独立充分的重复来源；不同模态、条件、时间及推导依赖不可合并以规避预算。四题 12 次调用中语言列表成功，笔记绑定失败、计划部分覆盖、历史超时。八题只测不改另有 25 调用，3 执行完成（含1 fallback）/5失败；两个报告不混成一轮成果。

依据：[PHASE5 §40.15–40.16](../PHASE5.md#query-service-refactor)、[QUERY_DIAGNOSTIC_20261030](../archive/legacy/QUERY_DIAGNOSTIC_20261030.md) 的逐题结果、调用统计和归因。

## 查询边界修复及遗留质量要求
applies-to: [hist-query-boundary-repair, hist-query-targeted-retest, hist-query-state-coverage-gap, hist-query-pagination-gap, hist-query-live-quality-gap]

修复用途与实体混淆、唯一空白绑定、无匹配及事实/计划引用范围后，231 项离线检查和 23 API 检查通过。8+5+2 题的迭代真实调用共 54 次，最后局部历史和两跳成功，不能合并为固定配置一次 8/8。截止日更正状态、完整枚举/分页、候选截断说明、上游超时和真实质量仍需独立验收。

依据：[PHASE5 §40.17](../PHASE5.md#query-service-refactor)、[QUERY_REPAIR_20261030](../archive/legacy/QUERY_REPAIR_20261030.md)、[RELEASE_READINESS](../archive/legacy/RELEASE_READINESS.md)「发行建议」、[TASKS](../../TASKS.md) 后续未完成项。

## 隔离测试空间及有时间维度的合成种子
applies-to: [hist-data-two-spaces, hist-data-v3-space, hist-data-v31-times, hist-data-v31-copy, hist-data-v3-user-validation]

旧空间归档后建立空白插入和复杂查询空间；v3 包含 52 来源、55 人工断言、52 卡片及 30 检查问题，覆盖居住变化和获知时间。v3.1 将 52 来源分布在 39 日期/52固定时刻，保留原文、事实区间和检查协议，并复制独立测试空间。种子是人工合成展示数据，不能算真实抽取；5离线/7浏览器及后续11离线不是30题全部真实通过。

依据：[PHASE5 §40.10–40.11及40.13](../PHASE5.md#query-service-refactor)、[时间演化种子 README](../../data/seeds/temporal-workspace-v3/README.md)、[DEVLOG](../DEVLOG.md)「创建时间演化查询空间 v3」「v3.1 合成消息时间分布」「V3.1 独立测试副本」。

## 图谱环绕、分层边及回答聚焦
applies-to: [hist-ui-graph-layout, hist-ui-answer-focus, hist-ui-ring-spacing]

现有画布有环绕/线性切换、内容分区、用户/事实/关联实体层次和有限边聚焦；回答时弱化无关卡片及边。位置分散与紧凑度是展示算法，不产生事实关系。后期回答聚焦有 15 项浏览器检查；轻度收紧在80节点样例中宽高约减少6–7%，不能保证任意规模无重叠。

依据：[MemoryCanvas.tsx](../../frontend/src/canvas/MemoryCanvas.tsx) 的 `graphZoneFor`、`radialGraphNodes`、`graphLayout` 与边选择逻辑；[PHASE5 §40.9及40.14](../PHASE5.md#query-service-refactor)、[DEVLOG](../DEVLOG.md)「回答聚焦与环绕布局间距」「图谱轻度收紧与偏好查询诊断」。

## 话题聚簇、旧值淡化和展示归组
applies-to: [hist-ui-topic-clusters, hist-ui-correction-fade, hist-ui-project-grouping]

Memory Space 以唯一话题归组、两条预览、展开/搜索/引用聚焦组织卡片；19 项浏览器检查通过。correction_pending 旧值仅淡化并注明待处理（21 检查），不假称已归档。原文清楚但旧结构未含项目范围时，展示归组做了有限兼容（8检查），不写数据库或创造图边；这不作为新架构前端推断业务字段的许可。

依据：[PHASE5 §40.12及40.18](../PHASE5.md#query-service-refactor)、[clusters.ts](../../frontend/src/canvas/clusters.ts)、[DEVLOG](../DEVLOG.md)「记忆空间按话题聚集」「更正旧值卡片淡化」「按原文项目范围归组」。

## v3.1 输入失败后的读取恢复
applies-to: [hist-ui-v31-recovery, hist-time-event-support-gap]

三次失败分别涉及两次实体空白和一次混合时区；163项离线及5份旧响应重放后恢复读取，显示旧52卡片及哈尔滨断言。原文与失败记录保留；“今天搬往”属于事件、缺少前态迁移的语义仍未完成，哈尔滨可读不等于主居住裁定已更新。

依据：[PHASE5 §40.13](../PHASE5.md#query-service-refactor)、[DEVLOG](../DEVLOG.md)「2026-10-30 — 恢复 V3.1 测试副本读取与输入边界」；[TASKS](../../TASKS.md) 事件支持后续项。

## 环境、启动器与文档归档
applies-to: [hist-launcher-modes, hist-launcher-recovery, hist-launcher-environment, hist-docs-p5-consolidation, hist-docs-git-history]

用户指定环境统一为 .venv，P5 零散方案合并为 PHASE5；Windows 启动脚本支持原模拟、S1–S7及真实模式，并在缺失后补齐。历次经授权的分批 Git 提交只作历史记录；本次结构化计划整理不运行服务、不删除环境、不推送，也不将旧启动参数自动等同于独立后端入口。

依据：[PHASE5 §8 环境职责](../PHASE5.md#usage)、[§29 三模式](../PHASE5.md#three-modes)、[DEVLOG](../DEVLOG.md)「Phase 5 文档统一与环境」相关记录及「2026-11-03 — 分批 Git 归档与发行检查」；[Start-TemporalMemory.ps1](../../Start-TemporalMemory.ps1)、[README](../../README.md)。

## 软件发行与 P0/P1 正式交付缺口
applies-to: [hist-release-audit, hist-release-regression-gaps, hist-release-clean-install, hist-release-demo-thirty, hist-release-study-minimum, hist-release-study-artifacts, hist-release-presentation, hist-release-alpha]

2026-11-03 旧全量测试为 808 passed/10 failed：1项视图时钟、9项归档图引擎指纹；前端构建通过。0.2.0-alpha.1 只是候选，不曾据此发行。正式交付仍要求干净安装、≥30典型输入稳定演示、≥120核心样例及3组对照/1消融、正式图表和演示备份。新后端207项通过不能抹去旧全量失败；Graphiti不是演示Alpha发布前提，但相关研究比较必须另行验证。

依据：[RELEASE_READINESS](../archive/legacy/RELEASE_READINESS.md)「当前验收」「发行建议」、[PROJECT 原方案](../archive/design/PROJECT_V0_3_20261123.md) §7数据/基线、§8 P0/P1、§9里程碑、[TASKS](../../TASKS.md) 发行前置。原10月目标日期已是历史计划，本文没有自行承诺新的发布日期。

## 冻结分代及计划冲突的解释
applies-to: [hist-architecture-generations, hist-architecture-freeze-decision, legacy-core, legacy-models, legacy-graph, legacy-online, legacy-evaluation]

分代顺序是原六动作系统 → 旧包内部 core 与 /api/v2 候选 → 独立 temporal_memory_next。原来“v2为未来核心”及旧R2/R3渐进替换方案，被用户批准的独立代码空间、旧库不迁移、验收后一次性切换替代；旧历史仍需可复核，不代表承诺恢复两条在线主线。原六动作的研究协议不随新变化模型自动换名。

依据：[PHASE5 §32–36](../PHASE5.md#refactor-batch1) 与后续 §41–42 独立后端条目、[BACKEND_REFACTOR_PLAN_20261103](../archive/design/BACKEND_REFACTOR_PLAN_20261103.md)、[BACKEND_MODULE_DESIGN](../architecture/BACKEND_MODULE_DESIGN.md)、[PROJECT](../PROJECT.md) 开头最新独立后端说明；独立实现进度由本计划中 next 任务来源单独承担。

## 原检查单映射及仍存在的状态冲突
applies-to: [delivery-docs, acceptance-data, ui-workbench, launcher-tooling]

本次以有版本和日期的详细验收覆盖早期摘要，保留三种未解决情况：[PROJECT 原方案](../archive/design/PROJECT_V0_3_20261123.md) §8 汇总框未同步；旧全量失败无后续冻结旧链清零凭据；用户体验及正式研究所需审核/预算并未由局部开发测试替代。较新的独立后端测试只更新其自身任务状态；下表中的 PROJECT 章节号均指该归档方案。

| 原始范围 | 结构化任务归属 | 状态解释 |
| --- | --- | --- |
| TASKS Phase 0–4 与 PROJECT §8 的抽取/时间/版本/图谱框 | hist-p0-* 至 hist-p4-* | 分项工程已交付，P0/P1整体验收不是全部完成 |
| PHASE5 §1–9及P5.1–P5.3 | hist-p5-* | 审计与开发预跑完成，正式批量和可比较标注待满足 |
| PHASE5 §10–14 | hist-review-*、hist-v3-* | 审批工具和19题裁定完成，保持开发范围与AI审阅来源 |
| PHASE5 §15–21 | hist-c-*、hist-assertion-* | 修复/实测已归档，失败和图路径0仍是结果 |
| PHASE5 §22–24 | hist-time-shared-*、hist-time-state-*、hist-time-graph-* | 三阶段离线接入完成，原P4/评分不覆盖 |
| PHASE5 §25–31 | hist-ui-*、hist-online-*、hist-launcher-* | Mock/浏览器与真实模型效果分别验收 |
| PHASE5 §32–36 | hist-core-*、hist-graphiti-* | 内部core候选离线完成；Graphiti未验证、旧v2未默认切换 |
| PHASE5 §37–40.8 | hist-open-*、hist-query-* | 开放抽取和查询多轮演进，R2/R3及第三步转交新主线 |
| PHASE5 §40.9–40.18 | hist-data-*、hist-ui-*、hist-query-* | 合成空间、展示及真实定向复测分别计数 |
| RELEASE_READINESS及PROJECT §8/§9 | hist-release-* | 发布候选、实验正式交付和稳定演示仍待验收 |
| PHASE5 §41之后、NEXT_*、观察工具 | 独立next及增量计划来源 | 本文件不重复定义任务或借用其测试结果 |

依据：[TASKS](../../TASKS.md)、[PROJECT](../PROJECT.md)、[PHASE5](../PHASE5.md)、[RELEASE_READINESS](../archive/legacy/RELEASE_READINESS.md)。这份表是定位索引，原始检查框和实验结果保持原样。
