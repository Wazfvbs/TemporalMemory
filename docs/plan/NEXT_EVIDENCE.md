# 独立后端任务证据索引

## 2026-12-02 Wave 4 独立评分与历史记录核对
applies-to: [next-independent-scorer, next-recorded-response-acceptance, next-graphiti-comparison]

四种离线方案的输入、预测、评分相互分开，实际库另有跨截止的存储与来源核对。按原 S 写入器补验单例文件和汇总副本的恢复，用回环 HTTP 生成一次格式对照并测了三种文件组合。历史九批原件的缺口继续按次记录。[Wave 4 验收记录](../validation/next/WAVE4_ACCEPTANCE.md) · [归档恢复核验](../validation/next/WAVE4_RECORDED.md)

## 2026-12-02 Wave 3 离线分层验收
applies-to: [next-acceptance-layered-replay, next-acceptance-metamorphic, next-service-stability, next-run-retention-budget, next-semantic-quality-regression]

固定提案与独立时钟的双轨回放在全部 48 题保持一致。归因报告单独列出草案状态、候选证据组与内容偏差。16 项故障与 12 项边界均有机器记录；B12 已测后端投影和浏览器契约，完整三画布联动由 Wave 6 验收。模型传输分类和五任务参考经本地模拟验证。[Wave 3 验收](../validation/next/WAVE3_ACCEPTANCE.md)

## 2026-12-02 Wave 2 检索和三个独立扩展示例
applies-to: [next-extension-adapter-proof, next-extension-retrieval-proof, next-extension-client-proof, next-recall-scale-cost]

三种检索配置共享相同的 M/T，固定写查场景在传输替换后仍逐字节相同。三档重复来源和最长 120 项的列表经 public A 写入、查询。1000 条干扰下实际比较输入由 1001 降至 50，截断与待澄清分别留痕。批量文件客户端和两份新 Schema 另有 CLI 子进程回归。[扩展与规模报告](../validation/next/WAVE2_SCALE.md)

## 2026-12-02 Wave 1 领域和接口
applies-to: [next-historical-revision-target, next-message-transaction-policy, next-time-role-evidence, next-association-time-semantics, next-condition-contract-review, next-evidence-budget-policy, next-clarification-api]

454 项独立后端及护栏测试通过。三版契约的 24 份机器定义各自匹配原清单。历史运行 HTTP 回读复用了实际保留的 v5 回答和单独标识的 v6 构造样本。冲突事实及其路径在预算限制下仍需成组呈现。[Wave 1 验收](../validation/next/WAVE1_ACCEPTANCE.md)

## 2026-12-02 Wave 0 开发基线
applies-to: [next-wave0-baseline, next-preservation-checks, next-launchers, next-docs-organization]

401 项既有回归和 6 项新增护栏均通过；启动器 3 种情形在隔离环境实测，1.1.0 契约、前端生成类型与构建均已复核。启动器使用 Mock，新增模型调用为 0。完整命令、字节指纹、历史例外及本机工件见 [Wave 0 验收](../validation/next/WAVE0_BASELINE.md)。

## 2026-11-25 M3 的来源、修订与直接引用
applies-to: [m-memory, next-atomic-proposal-cleanup, next-support-provenance-contract]

固定五条原始写入及六个比较响应，在两个空库中重放修改前后链路。P-E3 的四条提案产生三次有效归并。J-E2 的新截止日只引用更正消息，旧截止仍引用旧消息。四个获知截止的独立用例验证了直接支持、原文偏移和前驱版本。两轮新增网络请求均为零。[归档、结果和复现步骤](../validation/next/SOURCE_REVISIONS_V1.md)

## 2026-11-25 显式范围内的候选召回
applies-to: [r-retrieval, m-memory, next-context-scope-before-ranking, next-recall-scale-cost, next-acceptance-metamorphic, next-project-scope-protocol, next-project-scope-identity]

同一项目问题经预置 SQLite 快照和 Mock 对话写入两条路径验收，核对候选版本、答案和直接来源。四种获批的跨名称场景及边界共 12 项通过；真实 A1 的抽取、绑定和回答保留两个独立版本引用。[项目范围查询验收](../validation/next/PROJECT_SCOPE_RECALL_V1.md) · [M2 判定表](DESIGN.md#m2-项目别名判定表)

## 2026-11-25 M 记忆身份与撤回目标
applies-to: [m-memory, next-memory-scope-and-withdrawal, next-memory-live-scenarios]

固定 S 提案的三个场景共 4 项测试，改前全部失败，改后全部通过。通过公开用例与重开的 SQLite 核对来源、跨项目和用途范围、计划撤回及旧获知视图。独立后端回归 319 项通过，另回放 7 份已有比较响应。真实尝试中，前两条写入均在 S.extract 收到 HTTP 503，M 未收到提案。余下 4 条写入和 2 条查询未执行。工程和真实复测各有独立任务状态。[M 验收与逐项记录位置](../validation/next/MEMORY_IDENTITY_V1.md)

## 2026-11-24 S 模块内职责收敛与五任务参考验收
applies-to: [s-semantic, next-semantic-internal-seams, next-semantic-exact-output-normalization, next-semantic-five-task-offline, next-semantic-quality-regression, next-bind-answer-live-validation, next-answer-entailment-evaluation, next-atomic-proposal-cleanup, next-time-role-evidence]

本轮在现有五任务入口内分离模型 DTO、版本化提示与任务适配。compare 只移除来源 ID、版本链、记录时间等审计元数据，保留完整 content、raw_text、quote、explicit_intent、目标及候选 memory_id；候选集合不缩减。公开契约包仍为 `1.0.0`、语义数据协议仍为 `next-semantic-v3`，当前提示另记 `next-semantic-prompts-v2`，v1真实结果独立保留。

extract 仅对同一次模型回复经 Schema 解析后 quote、完整 content 与 explicit_intent 全部相同的项做规范，保留首项原索引、重复警告和原始响应；不判断同义句，不跨消息合并，也不替代 M 的记忆身份与变更裁定。30 个AI辅助构造参考案例及39项参考测试覆盖五任务与边界，其通过范围是契约与归一行为，不是模型理解正确率；参考仍待独立审核。

依据：[S 实现与验收范围](../validation/next/SEMANTIC_TASKS_V1.md)、[模型 DTO](../../src/temporal_memory_next/semantic/model_io.py)、[五任务提示](../../src/temporal_memory_next/semantic/prompts.py)、[任务适配器](../../src/temporal_memory_next/semantic/remote.py)、[参考响应测试](../../tests/test_next_semantic_tasks.py)、[职责与输出规范测试](../../tests/test_next_semantic_optimization.py)。最终295项离线通过，40份真实响应离线回放一致；真实30+10任务调用保留38个结构化结果和2个失败，质量仍有缺口，逐例见S报告。

原子事实与冗余摘要、时间角色、真实回答蕴含以及原八问题端到端查询验收仍保持未完成。即使独立 S 任务取得真实结果，也须按任务范围报告，不能替代 R/M/T/A/G 全链路验收；旧响应、原实验、gold 与批准范围不变。

## 2026-11-23 文档分类与入口整理
applies-to: [delivery-docs, next-docs-organization]

依据：[文档导航](../README.md)、[当前需求](../PROJECT.md)、[历史归档](../archive/README.md)、[验收索引](../validation/README.md)。21份根目录文档分类，PROJECT原方案与旧README完整存档；PHASE5章节、原实验结果与机器契约保持。检查移动后的链接、锚点、结构化计划和冻结资产哈希，不执行新的业务或真实模型实验。

## 2026-11-23 接口契约 1.0.0
applies-to: [api-interface, a-application, s-semantic, t-temporal, ui-workbench, next-observation-precision, next-api-public-contract, next-run-progress-contract, next-answer-context-contract, next-intent-contract, next-ui-contract-client, next-contract-artifacts, next-contract-offline-acceptance]
独立后端242项回归通过，HTTP/阶段/时间/回答与前端契约已对齐；14项浏览器场景与6项实际HTTP/SQLite的Mock联通检查通过。本轮不执行真实模型，保持历史实验与数据库记录。

依据：[完整契约](../INTERFACE_CONTRACTS.md)、[版本与验收](../contracts/v1.0.0/RELEASE_NOTES.md)、[机器定义](../contracts/v1.0.0/openapi.json)、[哈希清单](../contracts/v1.0.0/manifest.json)。时间角色仍需真实语义验证，精度表示与一次转换已有离线覆盖；旧的纯日期失败原记录不被改写为成功。

整理日期：2026-11-23。这里是现有记录的结构化索引，不是一次新的测试报告。任务完成状态在 NEXT_TASKS.md 单独定义；本文件没有复选框，也不改变归档结果。

## 独立代码空间与装配
applies-to: [composition, next-independent-package, next-composition-root, next-preservation-checks, next-memory-contracts, next-semantic-ports, next-evaluation-scaffold]

新包、独立存储与公开Python用例已经存在；Mock、记录回答与评分骨架可脱离旧在线链运行，评分骨架只返回状态和引用数，不表示科研指标已实现。

依据：[TASKS独立后端段](../../TASKS.md)、[bootstrap](../../src/temporal_memory_next/bootstrap.py)、[领域模型](../../src/temporal_memory_next/memory/models.py)、[语义协议](../../src/temporal_memory_next/semantic/tasks.py)、[评分骨架](../../src/temporal_memory_next/evaluation/scorer.py)、[基础11项测试](../../tests/test_temporal_memory_next.py)。后续每批保护哈希见各验收报告。TASKS中的阶段0—7追加说明与后续验收优先于早先未勾选条目。

## 第一批数据传输与事务边界
applies-to: [i-adapters, next-change-commit-port, next-sqlite-roundtrip, next-sqlite-atomicity, next-write-usecase, next-rebuild-api, next-message-transaction-policy]

第一批累计53项测试通过，HTTP时间映射、严格JSON恢复、单ChangeSet原子提交及提交后事件已经验收；来源独立保留，整条消息原子性不在完成范围。

依据：[NEXT_BATCH1_ACCEPTANCE §1—4](../validation/next/NEXT_BATCH1_ACCEPTANCE.md)、[存储边界测试](../../tests/test_next_storage_boundary.py)。工件 `runs/next-batch1-20261105T095756Z/` 保存pytest、TCP、代码快照与保护哈希。语义全为Mock，不能据HTTP 200推断历史回答正确；之后的运行去重由第四批补齐。

## 第二批采用视图与共享时间规则
applies-to: [m-memory, t-temporal, next-version-view, next-time-contracts, next-time-qualification, next-path-time-qualification, next-browse-usecase, next-graph-projection, next-graph-paths]

第二批累计92项通过，从一致版本快照恢复获知截止下的采用视图；纠错、状态段、撤回、未知边界和时间不相容路径由统一规则处理，原文与版本历史保留。

依据：[NEXT_BATCH2_ACCEPTANCE §2—5](../validation/next/NEXT_BATCH2_ACCEPTANCE.md)、[视图实现](../../src/temporal_memory_next/memory/views.py)、[共享时间规则](../../src/temporal_memory_next/temporal/qualify.py)、[时间视图测试](../../tests/test_next_temporal_views.py)。工件 `runs/next-batch2-20261105T102139Z/`。前缀回放与全量导入旧cutoff对照覆盖merge/correction/state_change/withdraw；模型是否正确提出这些操作仍需另测。

## 时间语义仍需明确的边界
applies-to: [next-historical-revision-target, next-support-provenance-contract, next-association-time-semantics]

现有修订目标指向memory和当前状态段，尚未提供更早状态段的定点目标；累计来源不等于每条都支持新值，最新模式下多边共时资格也不等于普通关联需求已充分解决。

依据：[第二批§6遗留事项](../validation/next/NEXT_BATCH2_ACCEPTANCE.md)、[第三批§5及§7](../validation/next/NEXT_BATCH3_ACCEPTANCE.md)、[qualify_path](../../src/temporal_memory_next/temporal/qualify.py)。这些边界未被最新记录宣布完成。后续应先确定需求和契约，不在查询、图谱和展示各补一套例外。

## 第三批检索覆盖证据包与回答边界
applies-to: [r-retrieval, a-application, next-candidate-coverage, next-evidence-package, next-answer-boundary, next-answer-entailment-evaluation, next-evidence-budget-policy]

第三批累计127项通过；完整枚举、逐版本引用、来源规模和回答失败回退已验证。引用合法不证明回答文本蕴含正确，规模计数也不代表产品预算和充分支持协议已完成。

依据：[NEXT_BATCH3_ACCEPTANCE §4—7](../validation/next/NEXT_BATCH3_ACCEPTANCE.md)、[证据回答测试](../../tests/test_next_evidence_answer.py)、[回答边界](../../src/temporal_memory_next/application/answer.py)。0/3/51/200范围读取、60语言列表、越界与遗漏引用、状态升级和故障回退均有离线证据；工件 `runs/next-batch3-20261105T104225Z/`。条件/模态的后续基本适用性已由四边界重构接通，第三批旧“未实现”不能原样当现状。

## 第四批持久化运行和事件恢复
applies-to: [next-run-coordinator, next-durable-run-store, next-idempotency, next-interruption-recovery, next-api-sse, next-run-retention-budget]

第四批累计149项通过；运行持久化、同键复用、409冲突、真实TCP/SSE断流续读和进程中断标记已验收。没有跨事实库与运行库exactly-once承诺，也没有自动重演已失败模型请求。

依据：[NEXT_BATCH4_ACCEPTANCE §3—8](../validation/next/NEXT_BATCH4_ACCEPTANCE.md)、[运行测试](../../tests/test_next_runs.py)、[RunCoordinator](../../src/temporal_memory_next/application/runs.py)、[SQLite运行适配](../../src/temporal_memory_next/adapters/runs.py)。工件 `runs/next-batch4-20261105T105948Z/`。旧application/events.py与adapters/events.py仅保留离线用途，线上装配不再双写；保留期/排队预算尚未确认。

## 真实语义适配补齐及第五批失败基线
applies-to: [s-semantic, next-remote-semantic, next-http-model-transport, next-live-diagnostic-data, next-batch5-live-run]

第五批补齐HttpModelTransport与远程语义任务，累计161项离线通过；真实诊断共29次生成调用，关闭思考对照中9写入仅2完成，8查询6UNKNOWN及2失败，未通过业务验收。

依据：[NEXT_BATCH5_ACCEPTANCE §1—8](../validation/next/NEXT_BATCH5_ACCEPTANCE.md)、[适配测试](../../tests/test_next_remote.py)、[诊断输入](../../data/acceptance/next-live-batch5-v1.json)、[诊断运行器](../../scripts/run_next_live_batch5.py)。工件 `runs/next-batch5-20261105T115351Z/` 保存原配置、探针与关闭思考轮，不把29次混成相同配置的性能样本。此前“缺少真实语义适配”的阻塞已解除；真实质量尚未通过。

## S与R边界重构
applies-to: [next-model-dto-boundary, next-semantic-role-separation, next-semantic-bind, next-open-recall, next-bound-candidate-selection, next-recall-scale-cost]

模型输出以ModelContent/ModelQuery一次性映射领域契约，抽取不再读取session/source/known元数据；R先召回可见候选，S绑定已有version_id，消除开放关系被严格字符串过滤提前丢失的问题。

依据：[NEXT_BOUNDARY_REFACTOR §1—2](../architecture/NEXT_BOUNDARY_REFACTOR.md)、[semantic/remote.py](../../src/temporal_memory_next/semantic/remote.py)、[retrieval/search.py](../../src/temporal_memory_next/retrieval/search.py)、[retrieval/binding.py](../../src/temporal_memory_next/retrieval/binding.py)。time:null可表示未知，context数组等旧协议形状不偷偷升级。新写入全候选适用本地有限规模，BGE尚未接入。

## M统一更新与保守延后
applies-to: [next-memory-identity, next-change-owner, next-exact-duplicate-merge, next-deferred-proposal, next-clarification-api, next-workbench-clarification]

M在主链判定完整内容身份并唯一生成变化集合；精确重复无需比较模型，修订目标歧义或约束不满足返回deferred。现有运行可以复核待澄清提案，但尚无完整前端确认闭环。

依据：[NEXT_BOUNDARY_REFACTOR §3及§6](../architecture/NEXT_BOUNDARY_REFACTOR.md)、[memory/identity.py](../../src/temporal_memory_next/memory/identity.py)、[memory/changes.py](../../src/temporal_memory_next/memory/changes.py)、[application/write.py](../../src/temporal_memory_next/application/write.py)。next-write-v2将completed/partial/needs_clarification与技术失败分开；原文保留不意味着提案已被采用。

## A查询编排和图路径范围
applies-to: [next-query-usecase, next-query-cutoff, next-query-applicability, next-graph-context-separation, next-condition-contract-review, next-boundary-offline-regression]

查询按获知可见性→候选→语义绑定→按需路径→适用性与时间→证据→回答执行；自然语言及显式截止取较早者，路径辅助范围边被排除，条件未知不解释为已满足。

依据：[NEXT_BOUNDARY_REFACTOR §4—6](../architecture/NEXT_BOUNDARY_REFACTOR.md)、[application/query.py](../../src/temporal_memory_next/application/query.py)、[application/evidence.py](../../src/temporal_memory_next/application/evidence.py)、[边界测试](../../tests/test_next_boundaries.py)。累计200项离线通过，工件 `runs/next-boundaries-20261105T144755Z/`。杭州受控重放使用人工绑定及Mock回答，不是新模型准确率。条件仍精确比较，不具备通用蕴含能力。

## 最新真实复测与完整分母
applies-to: [next-boundary-live-run, next-bind-answer-live-validation, next-graph-live-acceptance, next-full-live-acceptance]

2026-11-05四边界后复测实际18次Qwen、BGE0、bind0、answer0；9写入7执行完成含1业务partial、2失败；首查询interpret超时，其余7题NOT_RUN，查询链没有获得真实业务验收。

依据：[NEXT_BOUNDARY_LIVE_20261105 §1—7](../validation/next/NEXT_BOUNDARY_LIVE_20261105.md)，工件 `runs/next-boundaries-live-20261105T153508Z/`。Qwen/Qwen3.5-35B-A3B，temperature0、thinking关闭、4096输出上限、60秒超时；已报告输入18913/输出3336共22249Token，超时用量未知，p50 7.885秒/p95 60.340秒，总费用未知。9来源、8记忆、13版本和10个实际尝试运行SSE核对可复核。没有新答案可用于准确率或Evidence F1评分。

## 最新真实问题一 冗余提案与范围身份
applies-to: [next-atomic-proposal-cleanup, next-project-scope-identity, next-semantic-quality-regression]

P-E3正确追加三种语言来源后又把抽象表述归并到Rust，产生额外修订；J-E2同时提出多余撤回；J-E3与截止日的项目context分别使用星河-01项目和星河-01，范围查询尚未运行。

依据：[最新真实报告§2和§5](../validation/next/NEXT_BOUNDARY_LIVE_20261105.md)。原始 `006-extract.response.txt`、`007-compare.response.txt` 与J-E2/J-E3工件保留。应分别检查S原子提案、M同来源变化一致性及范围身份，不宣称已证实所有范围查询失败，也不能按样例字符串过滤。

## 最新真实问题二 时间角色日期精度与服务超时
applies-to: [next-time-role-evidence, next-observation-precision, next-service-stability]

J-E2把消息日期作为valid_from，缺乏原文依据；T-E2的observed_at纯日期不符合datetime契约而整批失败；T-E3抽取及P-Q1理解连续ReadTimeout触发停止，尚不能区分网络、排队或模型计算原因。

依据：[最新真实报告§2、§3、§5—6](../validation/next/NEXT_BOUNDARY_LIVE_20261105.md)，T-E2响应为 `016-extract.response.txt`。上海未入库意味着后续UNKNOWN不能证明双时间隔离正确；条件北京计划同样没有本轮成功提案。修复需明确角色和精度，不拼接零点伪造时间点，不向M/T/G追加传输补偿。

## 可视化观察工具的已验收边界
applies-to: [diagnostics, next-observer-local, next-observer-phoenix, next-observer-kedro, next-observer-acceptance, next-diagnostic-api, next-workbench-entry, next-workbench-runs, next-workbench-diagnostics, next-launchers, next-launcher-lifecycle]

2026-11-07观察工具累计207项离线通过，主前端与Kedro独立构建通过；Mock浏览器写入查询、刷新回看及Phoenix八个span标识一致，启停所属进程、端口释放和重复启动检查已完成。

依据：[OBSERVABILITY使用、职责、当前边界与验收](../guides/OBSERVABILITY.md)、[观察实现](../../src/temporal_memory_next/adapters/observation.py)、[诊断API](../../src/temporal_memory_next/api/diagnostics.py)、[NextBackendApp](../../frontend/src/canvas/NextBackendApp.tsx)、[RunDiagnostics](../../frontend/src/canvas/RunDiagnostics.tsx)、[观察测试](../../tests/test_next_observation.py)、[诊断启动器](../../Start-TemporalMemory-Diagnostics.ps1)。工件 `runs/observability/browser-check/` 与 `phoenix-verification.json`。T内部/G查询路径无独立span，不能将未记录理解为未执行；静态架构、实际调用、完整数据血缘是不同概念。

## 完整前端验收与一次性切换仍待完成
applies-to: [next-clean-install, next-main-cutover, next-retire-legacy-responsibilities, next-workbench-full-acceptance]

独立前端入口与诊断面板已接通，默认旧主入口仍保留；最新真实写入只部分验证，查询链未通过，尚没有干净环境安装与三画布完整新契约验收的完成记录。

依据：[模块设计§16阶段5—6与退出条件](../architecture/BACKEND_MODULE_DESIGN.md)、[最新真实报告结论](../validation/next/NEXT_BOUNDARY_LIVE_20261105.md)、[OBSERVABILITY当前边界](../guides/OBSERVABILITY.md)。新入口集成不等于最终切换；用户明确的一次性切换方案优先于较早“逐步替换”草稿，冻结历史不等于删除历史代码或数据。

## 阶段7可扩展性验证的实际范围
applies-to: [next-extension-seam-smoke, next-extension-adapter-proof, next-extension-retrieval-proof, next-extension-client-proof]

基础测试只验证替代排序及记录回答接口可用；第二种真实模型/Embedding、完整召回替换和新导入或视图三个增量证明仍需独立交付，不能用接口存在推断扩展必然无需改架构。

依据：[基础测试最后一项](../../tests/test_temporal_memory_next.py)、[模块设计§9及§16阶段7](../architecture/BACKEND_MODULE_DESIGN.md)、[Embedding协议](../../src/temporal_memory_next/adapters/embedding.py)。更广的可选研究需求由总路线图登记，本文件只登记已承诺的独立性验收。

## 复杂场景测试资产与审核状态
applies-to: [acceptance-data, next-acceptance-corpus, next-acceptance-specs, next-acceptance-review, next-acceptance-layered-replay, next-acceptance-metamorphic]

next-v0.1-draft提供8场景64消息48查询，预期答案待审核；16故障12边界及规模变形表是测试规范，不能当作这些案例已执行或已通过。

依据：[NEXT_ACCEPTANCE_PLAN §3—9](../validation/next/NEXT_ACCEPTANCE_PLAN.md)、[数据包说明](../../data/acceptance/next-v0.1-draft/README.md)、[数据验证器](../../scripts/validate_next_acceptance.py)。三层执行区分语义夹具、记录响应与真实链路；前缀回放与全量导入历史截止必须一致。原S1—S7、19题批准范围、gold和旧实验分数不修改。

## 原诊断历史与后续修复范围
applies-to: [next-original-diagnostics, next-four-batch-regression]

原34项探针与22项未通过记录是优化前快照；第一至四批已经分别处理事务、版本时间、证据回答和运行恢复，不能把旧缺口列表整体当成最新状态，也不能倒改原报告为通过。

依据：[REBUILD_DIAGNOSTIC_20261105](../validation/next/REBUILD_DIAGNOSTIC_20261105.md)、[第一批](../validation/next/NEXT_BATCH1_ACCEPTANCE.md)、[第二批](../validation/next/NEXT_BATCH2_ACCEPTANCE.md)、[第三批](../validation/next/NEXT_BATCH3_ACCEPTANCE.md)、[第四批](../validation/next/NEXT_BATCH4_ACCEPTANCE.md)。累计53/92/127/149项不是同一轮自然语言正确率；本次计划整理未重新执行这些测试。

## 评分器真实预算和公平对标
applies-to: [e-evaluation, next-independent-scorer, next-recorded-response-acceptance, next-full-live-budget, next-graphiti-comparison]

11 月该项记录时，独立评分器只提供引用摘要。12 月 2 日多维评分器已通过对抗验收，四方案离线运行已封存。复杂场景预期仍为草案，Graphiti 本机未安装。完整真实实验和成本观测保留待执行状态。[Wave 4 验收记录](../validation/next/WAVE4_ACCEPTANCE.md)

依据：[scorer.py](../../src/temporal_memory_next/evaluation/scorer.py)、[NEXT_ACCEPTANCE_PLAN §7—9](../validation/next/NEXT_ACCEPTANCE_PLAN.md)、[PROJECT 研究评价要求](../PROJECT.md)、[最新真实报告§6—7](../validation/next/NEXT_BOUNDARY_LIVE_20261105.md)。需要先以人工正确/错误/缺失预测验收分母、状态、证据组和拒答，再重放旧响应；共同任务统一模型、输入可见截止和回答证据预算，内部调用数量与时间语义不兼容单列。
