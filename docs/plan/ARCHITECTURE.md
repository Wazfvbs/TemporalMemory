# TemporalMemory 模块结构与文件归属

本文件是根 PLAN 的唯一模块定义。前八个模块为独立后端核心；后续节点用于外围、冻结资产及工程活动归属，不是新增核心层。连线表示职责级协作/调用，非实际执行次数或 Python 全量 import 图；装配依赖与运行调用分别注明。内部功能随各模块正文列出，共享结构不复制成额外万能模块。

`tests/**` 是跨模块验收代码，按用例从证据索引链接，排除在运行模块的 `files:` 归属之外。项目配置、启动模板与前端说明的文件归属见下方对应模块。

## 编排完整的写入 查询和浏览用例 {#a-application}
module: A 应用用例
layer: 独立后端应用层
files: [src/temporal_memory_next/application/**]
connects: s-semantic | 请求抽取 比较 问题理解 版本绑定和回答
connects: r-retrieval | 按可见范围请求候选和覆盖信息
connects: m-memory | 请求统一变化裁定和版本视图
connects: t-temporal | 对证据应用共享时间资格
connects: g-graph | 按需投影及连接一至两跳证据
connects: i-adapters | 留存来源 读取快照和运行事件
links: [diagnostics]

内部功能：`write.py` 保存原文并编排提案/比较/变化；`query.py` 先选获知视图再召回/绑定；`evidence.py` 组织属性适用性、路径与覆盖；`answer.py` 处理回答引用和回退；`browse.py` 输出记忆与图；`runs.py` 处理单执行者生命周期；`contracts.py/events.py` 定义命令、结果和实际阶段事件。`clarifications.py` 编排待处理提案的显式决议；`budget.py` 按完整路径、冲突和身份见证分配回答页。

入口是 `remember/ask/browse`；根运行完成、业务 partial/deferred、模型失败、语义 UNKNOWN 分别留存。用例保存已提交进度，并按 step_id/proposal_id 记录真实阶段；图谱刷新是独立读取。A 不再自行生成记忆修订，不把动画作为提交证据。当前实现使用显式用例和装配；依赖倒置的剩余范围以代码为准，不宣称所有具体类依赖都已消除。

## 裁定内容身份和记忆生命周期 {#m-memory}
module: M 记忆管理
layer: 独立后端领域核心
files: [src/temporal_memory_next/memory/**]
connects: t-temporal | 使用获知截止和共享时间对象选择历史版本
connects: i-adapters | 通过 ChangeCommitter 提交已裁定变化集合

内部功能：`models.py` 管来源、内容、提案、版本、变化与 deferred 契约；`identity.py` 管内容身份、项目范围和等价；`changes.py` 处理新增、来源追加、纠错、状态变化、撤回；`views.py` 恢复指定获知时刻的版本；`service.py` 暴露唯一裁定入口；`ports.py` 声明提交端口。M→I 是运行时端口实现，不表示领域直接导入 SQLite。

同条件多值兼容，来自独立消息的重复确认追加来源。M 裁定同来源是否已直接支持目标版本并记录跳过原因，保留原始提案。跨名归属依据由同会话的显式身份陈述提供。上下文表示作用范围，条件表示成立前提。

`project_aliases.py` 核对原文中的直接身份声明，从截止可见的已采用记录构造已确认和有争议的别名集合。`project_scope.py` 读取记录的项目范围，为查找生成请求名称下的临时内容视图。数据库保存原名与声明来源。

M 的读视图从版本链还原指定获知截止的直接支持与累计修订来源。I 保存写入版本时绑定的原文片段，A 为回答提供可见版本的直接证据。M4 按可见的 `target_version_id` 选中状态段，依照全记忆最新追加版本保护并发。`conditions.py` 表示条件的原文依据与规范命题；`clarifications.py` 对用户选定的候选重新执行 M 裁定。[Wave 1 验收](../validation/next/WAVE1_ACCEPTANCE.md) · [M2 归属验收](../validation/next/PROJECT_SCOPE_RECALL_V1.md) · [M3 来源验收](../validation/next/SOURCE_REVISIONS_V1.md)

## 共享时间表达和资格判断 {#t-temporal}
module: T 时间规则
layer: 独立后端纯领域规则
files: [src/temporal_memory_next/temporal/**]

内部功能：`models.py` 区分有效期、观察、目标时间及查询范围；`parse.py` 解析明确日期与已支持的相对表达；`normalize.py` 在 S→T 边界转换带依据与精度的时间提案及查询时间；`qualify.py` 提供 knowledge_visible、qualify 和 qualify_path。T 无数据库或模型调用，不决定修订对象和回答文案。

最新已知断言与严格历史资格分开；按日闭区间、未知边界、迟到证据及路径相容性共用规则。未知不自动等于无限期，可能区间不等于确定有效期。日级 observed_on 与未知精度保留已通过离线验收；时间角色的真实模型判断仍待验证，原失败记录保留。

## 理解自然语言并提出结构化语义结果 {#s-semantic}
module: S 语义任务
layer: 独立后端语义边界
files: [src/temporal_memory_next/semantic/**]
connects: i-adapters | 通过传输契约发送模型任务并接收原响应
links: [m-memory, t-temporal, r-retrieval]

内部功能：`tasks.py` 定义 extract/compare/interpret/bind/answer；`contracts.py` 声明任务输入输出；`model_io.py` 保存模型 DTO 并调用 T 将时间提案转为领域对象；`prompts.py` 集中五任务提示及请求构造；`remote.py` 负责单次任务调用、解码、来源绑定与输入选择；`mock.py` 提供 Mock 与记录响应适配。计划中的独立 `semantic/replay.py` 当前合在适配器内，不虚列已实现文件。

2026-11-24 的 compare 输入移除来源、版本链和记录时间等审计字段，保留完整 content、raw_text、quote、explicit_intent、目标及候选 memory_id。extract 仅规范同一次模型回复中 quote、完整 content 和 explicit_intent 全部相同的项，保留首项原索引并记录警告。跨消息来源归并归 M。该批使用公共契约包 1.0.0，v1 首轮与 v2 复测分别归档。当前契约包为 `1.5.0`，语义数据协议为 `next-semantic-v4`，默认提示为 `next-semantic-prompts-v4.2`。历史提示 v3 在一项带固定输入的别名诊断中取得了实际响应。[S 五任务诊断](../validation/next/SEMANTIC_TASKS_V1.md) · [M2 诊断](../validation/next/PROJECT_SCOPE_RECALL_V1.md)

模型负责提案和回答语言，不能直接更新库。开放关系不推定对象类型；问题理解不从 gold 建查询。语义绑定只能引用当前可见版本。抽取 explicit_intent 是唯一更新意图入口，比较不重复意图；回答只输出文本与版本引用。记录适配缺任务时明确失败，不回退 Mock。五任务的手工参考响应仅验证契约与边界，不证明真实语义质量；时间角色、原子断言与完整查询链仍需各自验收，真实运行另见 S 报告。

## 召回候选并说明覆盖范围 {#r-retrieval}
module: R 检索
layer: 独立后端读取能力
files: [src/temporal_memory_next/retrieval/**]
connects: i-adapters | 在混合排序时调用所注入的向量适配器
links: [m-memory, s-semantic]

内部功能：`contracts.py` 定义 QueryNeed/QueryBinding/CandidateSet/Coverage；`search.py` 分开写入候选、查询召回和完整范围读取；`ranking.py` 给候选排序；`binding.py` 检查模型绑定版本属于候选集。R 不负责最终事实有效性，也不生成修订。

写入在可见版本中优先保留显式目标、有关的项目身份声明及相同内容，超过默认 50 条时按范围过滤并限制交给 S 的候选数。点查也有独立上限。列表请求仍枚举范围内全部候选。可选向量策略对确定的词面短名单重排，词面扫描与 SQLite 可见视图读取仍随输入规模增长。`find_for_query` 提供已知结构字段的有界精确读取，`read_full_scope` 枚举对应范围，自然语言查询通过 `recall` 进入 S 绑定。[Wave 2 规模与替换验收](../validation/next/WAVE2_SCALE.md)

`project_query.py` 针对显式项目查询构造检索用视图，使用 M 提供的可见别名、争议声明与范围规则。绑定和回答继续引用存储版本，跨名所需的身份见证单独传给 A。

## 投影已提交记忆并查找有限路径 {#g-graph}
module: G 图谱关联
layer: 独立后端可选关联能力
files: [src/temporal_memory_next/graph/**]
connects: t-temporal | 对路径应用同一时间资格与区间相容性
links: [m-memory]

内部功能：`contracts.py` 定义图节点、事实边与 EvidencePath；`projection.py` 从 MemoryView 投影实体、事实及范围；`paths.py` 有界遍历一至两跳并调用 T。边引用记忆版本和来源，普通直接查询不依赖图。

不持久化另一套事实、不独立纠错、不从共同提及生成无依据事实。浏览子图与回答证据预算分开；计划、否定、条件与历史资格由同一查询证据流程解释。

## 连接存储 模型传输和运行日志 {#i-adapters}
module: I 外部适配
layer: 独立后端基础设施
files: [src/temporal_memory_next/adapters/__init__.py, src/temporal_memory_next/adapters/sqlite.py, src/temporal_memory_next/adapters/clarifications.py, src/temporal_memory_next/adapters/model.py, src/temporal_memory_next/adapters/embedding.py, src/temporal_memory_next/adapters/batch.py, src/temporal_memory_next/adapters/batch_contracts.py, src/temporal_memory_next/adapters/events.py, src/temporal_memory_next/adapters/runs.py]
links: [m-memory, s-semantic, diagnostics]

内部功能：SQLite 事实/来源/版本事务；模型 HTTP 与实际调用量、Token、耗时/错误；Embedding 端口；运行 SQLite 日志、请求身份和 SSE 事件持久化。密钥由后端环境读取，费用缺单价则未知。

运行取消与开始通过同一 SQLite 日志竞争排队状态，唯一胜出的一方可推进运行。模型传输适配器记录可测的连接、收发和解码耗时，远端未给出的排队与计算耗时为空。显式本地清理仅选择纳入管理且无幂等键的终态运行。[Wave 3 运行治理](../validation/next/WAVE3_STABILITY.md)

适配器落实格式、事务和并发版本约束，不注入状态策略。事实库和运行日志为不同库，不承诺跨库恰好一次。真实诊断配置无自动重试，与早期“最多重试一次”的候选方案分开记录。

`embedding.py` 实现 BGE-M3 兼容 HTTP 接口和离线确定性字符向量。HTTP 每次请求占用一个预算名额，错误和耗时写入本地审计。`batch.py` 经公开 A 读写 UTF-8 JSONL 来源，`batch_contracts.py` 定义逐行格式与导入回执。导入时刻只计入回执，导出视图由 A 按获知截止选择。[批量与向量装配指南](../guides/GETTING_STARTED.md#批量来源文件)

## 独立运行案例与评分回放 {#e-evaluation}
module: E 独立后端实验评估
layer: 离线评估
files: [src/temporal_memory_next/evaluation/**, scripts/run_next_live_batch5.py, scripts/run_next_semantic_acceptance.py, scripts/benchmark_next_recall.py, scripts/run_next_layered_replay.py, scripts/check_next_fault_matrix.py, scripts/check_next_metamorphic.py, scripts/check_next_scored_storage.py, scripts/replay_next_recorded.py, scripts/run_next_comparison.py]
connects: a-application | 通过公开用例运行案例并读取结果
connects: acceptance-data | 读取分离的输入和经审核的评价标注
links: [legacy-evaluation]

`runner.py` 通过公开用例运行 B0、B2、Ours 和路径时间消融。`scorer.py` 在预测落盘后计算独立指标，`scorer_metrics.py` 处理各指标的分母，`scorer_contracts.py` 定义评分输出。`replay_next_recorded.py` 检查原始响应的身份、协议兼容性和可回放边界。旧协议的判定和当前协议的判定分别保留。[Wave 4 验收记录](../validation/next/WAVE4_ACCEPTANCE.md)

E 不进入在线依赖图。结果必须区分模型理解、策略执行、状态、答案与证据质量；不能用 UNKNOWN 或 HTTP 200 代替业务通过。

## 唯一装配后端与可替换依赖 {#composition}
module: 装配与包边界
layer: 组合入口
files: [src/temporal_memory_next/bootstrap.py, src/temporal_memory_next/__init__.py, pyproject.toml]
connects: a-application | 装配写入 查询 浏览和运行协调器
connects: m-memory | 注入统一 MemoryService
connects: r-retrieval | 注入 MemoryRetriever
connects: s-semantic | 选择 Mock 记录响应或真实语义适配
connects: i-adapters | 创建独立 SQLite 和日志实现
connects: diagnostics | 按需组合观察包装

`build_backend/build_runtime` 通过 `retriever` 接纳完整检索器，或根据 `embedding/candidate_limit/write_limit` 构造 R。两入口向 write/query 提供同一个检索器实例。默认使用词面排序。测试分别以确定性向量和本机模拟 HTTP 服务替换适配器，按字节比较固定场景的 M/T 输出。[Wave 2 替换证据](../validation/next/WAVE2_SCALE.md)

## 将 HTTP 请求映射到应用用例 {#api-interface}
module: 独立后端 API
layer: 接口适配
files: [src/temporal_memory_next/api/__init__.py, src/temporal_memory_next/api/routes.py, src/temporal_memory_next/api/schemas.py, src/temporal_memory_next/api/response.py]
connects: composition | 获取已装配的后端运行对象
connects: a-application | 创建会话 提交写入查询和读取运行
connects: diagnostics | 挂载只读追踪与结构查看接口

`/api/rebuild` 提供会话、消息、查询、运行、SSE、记忆、来源、版本、图谱、澄清决议和证据续页。schemas 处理 HTTP 输入，response 定义 write/query/resolve/legacy 输出分支。next-api-v1 明确 HTTP 错误与运行失败、业务结果的区别。路由不自行判定记忆更新；SSE 按运行序号续读，重新连接不重交模型请求。旧运行及旧事件只读，不自动升级或恢复执行。

## 展示记忆 时间线 图谱与执行过程 {#ui-workbench}
module: React 研究工作台
layer: 前端展示
files: [frontend/src/**, frontend/index.html, frontend/replay.html, frontend/vite.config.ts, frontend/tsconfig*.json, frontend/package.json, frontend/package-lock.json, frontend/README.md, frontend/前端设计.md, scripts/check_canvas.mjs, scripts/check_online_canvas.mjs, scripts/check_workbench.mjs, scripts/check_diagnostics_browser.py, scripts/check_next_contract_browser.py, scripts/check_next_mock_e2e.py]
connects: api-interface | 独立 next 页面读取会话 运行和证据
connects: legacy-online | 冻结旧页面读取原在线服务或归档
connects: diagnostics | 查看模块调用 产物和 Phoenix 链接

内部功能：DemoApp/OnlineApp/NextBackendApp 三类入口；MemoryCanvas、clusters、presentation 实现记忆簇、环绕/分层布局、时间线和关联高亮；nextApi/useNextRun 消费生成的 OpenAPI 类型并恢复请求/事件，旧 api/useRun 保留；Panels/EventArtifact 显示证据；RunDiagnostics 展开实际调用。

浅色视觉、比例、拖动缩放和细节面板保持；模拟数据、S1–S7 与真实模型明确标识。旧两代画布能力不等于已完整迁入 next 页面；完整接入和一次性主入口切换仍有验收任务。前端不从原文补业务字段或重新裁定时间。

## 观察真实调用并展示声明结构 {#diagnostics}
module: 可视化观察工具
layer: 可选工程诊断
files: [src/temporal_memory_next/adapters/observation.py, src/temporal_memory_next/api/diagnostics.py, src/temporal_memory_next/api/diagnostic_schemas.py, tools/observability/**, tools/kedro-view/src.jsx, tools/kedro-view/index.html, tools/kedro-view/vite.config.js, tools/kedro-view/package.json, tools/kedro-view/package-lock.json]
links: [a-application, composition, ui-workbench]

本地 trace/产物为完整记录；Phoenix 通过 OTLP 收取相同标识和有界预览；Kedro-Viz 独立 React 18 构建展示声明依赖。主前端 React 19 不降级，Python 编排不交给 Kedro。T/G 内部细粒度计时和可靠数据血缘只是可选后续需求。

## 保留早期契约 策略和多代记忆核心 {#legacy-core}
module: 冻结旧记忆与查询核心
layer: 历史实现
files: [src/temporal_memory/__init__.py, src/temporal_memory/contracts/**, src/temporal_memory/memory/**, src/temporal_memory/storage/**, src/temporal_memory/temporal/**, src/temporal_memory/core/**, src/temporal_memory/query/**, scripts/replay_phase2.py, scripts/run_assertion_memory.py, scripts/run_state_memory.py, scripts/query_state_memory.py, scripts/verify_temporal_semantics.py, scripts/verify_state_integration.py]
connects: legacy-models | 旧链完成抽取 候选召回与关系分析
connects: legacy-graph | 提供旧事实修订和共享状态投影

包括六动作策略、assertion-v2/v3、state-v1、旧 core/v2 和多代自然语言查询。历史快照可复核，原有逻辑不为了适配新评测而重写。旧六动作仍属于历史协议，不是 next 的统一入口。

## 保留旧抽取 检索与模型适配 {#legacy-models}
module: 冻结旧模型链
layer: 历史实现
files: [src/temporal_memory/providers/**, src/temporal_memory/extraction/**, src/temporal_memory/retrieval/**, scripts/verify_phase3.py]
links: [legacy-core]

Qwen 结构化抽取/关系任务、BGE 属性与向量候选、原文校验和分层输出保存。历史真实调用和各版 Prompt 保留；曾经验证某旧模型链不证明新语义 DTO 已通过。

## 保留 P4 及共享时间图投影 {#legacy-graph}
module: 冻结旧时序图谱
layer: 历史实现
files: [src/temporal_memory/graph/**, src/temporal_memory/reasoning/**, scripts/export_graph.py, scripts/query_state_graph.py, scripts/verify_phase4.py, scripts/verify_state_graph.py]
connects: legacy-core | 只读事实 来源 修订和状态裁定

P4 GraphSnapshot/NetworkX/PyVis、EvidenceReasoner 与后续 state-graph-v1 保留；图与 SQLite 事实同源，历史替代审计和可遍历事实分开。新 G 采用独立实现，未将 NetworkX/PyVis 当作必需依赖。

## 保留旧在线服务和审查入口 {#legacy-online}
module: 冻结旧 API 与审查服务
layer: 历史接口
files: [src/temporal_memory/api/**, src/temporal_memory/adapters/**, src/temporal_memory/web/**, src/temporal_memory/workbench/**, src/temporal_memory/review/**, scripts/run_api.py, scripts/run_workbench.py, scripts/review_phase5.py, scripts/build_review_bundle.py, scripts/export_workbench.py, scripts/seed_temporal_workspace.py, TemporalMemory-Review-v1.html, TemporalMemory-Review-v1.zip]
connects: legacy-core | 旧 online-v1 或 api-v2 调用旧核心
connects: legacy-graph | 展示冻结图及证据路径
connects: legacy-evaluation | 只读原实验和审批结果

包括早期静态审查包、React 回放、online-v1、旧 `/api/v2` transport 与既有合成记忆空间。入口冻结保留，不把新 `/api/rebuild` 接到旧数据库，也不因这次计划整理停止用户服务。

## 保留原始 P5 基线 协议与结果 {#legacy-evaluation}
module: 冻结原实验资产
layer: 历史评估
files: [src/temporal_memory/evaluation/**, experiments/**, configs/**, scripts/run_phase5.py, scripts/score_phase5_run.py, scripts/run_phase5_regression.py, scripts/report_phase5_regression.py, scripts/run_protocol_regression.py, scripts/run_graphiti_comparison.py, scripts/run_assertion_validation.py, scripts/report_assertion_validation.py, scripts/evaluate_phase5.py, scripts/audit_phase5.py, scripts/prepare_protocol_v3.py, scripts/ratify_phase5_review.py, scripts/verify_refactor_baseline.py, scripts/verify_minimal_repairs.py, scripts/verify_layered_repairs.py, scripts/verify_assertion_repairs.py]
connects: legacy-core | 运行冻结版本化写入与状态读取
connects: legacy-models | 使用冻结配置的抽取和 Embedding
connects: legacy-graph | 比较路径能力和关闭路径时间检查的消融
links: [acceptance-data]

原数据 ZIP/哈希、S1–S7、V2/V3旁路、19题批准范围、B0/B2/Ours/消融、真实失败记录均保留。Graphiti 共同任务/评分骨架与已运行对照区分，不能生成不存在的胜负结论。

`configs/**` 收录旧 Phase 3/4 示例、断言运行配置及 Phase 5 评估配置，归入历史实验的复现资料。

## 管理复杂场景与审核独立标注 {#acceptance-data}
module: 数据与验收设计
layer: 数据资产
files: [data/**, scripts/validate_next_acceptance.py]
links: [e-evaluation, legacy-evaluation]

独立数据草案 8 场景、64 条来源、48 个查询、16 项故障、12 项边界规范，标准答案草案尚待审核。原 S1–S7 和新 NX 场景不能混为一个已批准基准。场景输入、时钟和 gold 保持分离，未知/不支持/协议不兼容均有覆盖记录。

## 启动 构建和管理本地服务 {#launcher-tooling}
module: 启动与工程工具
layer: 本机运行支撑
files: [Start-TemporalMemory.ps1, Start-TemporalMemory-Next.ps1, Start-TemporalMemory-Next-Live.ps1, Start-TemporalMemory-Diagnostics.ps1, scripts/run_next_api.py, scripts/run_next_observed.py, scripts/next_batch.py, scripts/prune_next_runs.py, .env.example, .gitignore, .gitattributes]
connects: api-interface | 启动隔离的独立后端和静态工作台
connects: a-application | 批量文件客户端经装配调用公开写入和浏览
connects: legacy-online | 按旧模式启动原服务
connects: diagnostics | 按需启动 Phoenix 和架构展示

环境为 `.venv`，Phoenix 独立环境；按端口和进程归属管理服务，日志与运行资产在 runs。关闭网页不代表服务退出。正式发行、云部署和多用户运行不是“启动脚本已提供”就已完成的能力。

## 维护研究依据和可交付文档 {#delivery-docs}
module: 项目文档与交付
layer: 研究与工程管理
files: [PLAN.md, TASKS.md, README.md, docs/**, scripts/export_next_contracts.py, scripts/check_next_integrity.py, scripts/check_next_wave.py]
links: [composition, acceptance-data, e-evaluation, legacy-evaluation]

PROJECT 是需求入口；PHASE5 保留协议和阶段记录；DECISIONS/DEVLOG/TASKS 留存决定与进度；本目录提供结构化计划视图。课程报告、审批包、演示和发行说明分别记录完成范围。研究结论必须以相同配置和独立审核后的实验为依据。
