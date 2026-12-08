# 独立后端架构实施与验收任务

更新于 2026-12-02。本文件按模块维护独立后端的任务与验收标准。当前 M 的实施顺序、协作边界和最近一次真实复测状态见 [M 开发计划](#m-开发计划)。

`[x]` 表示任务标题限定的交付已验收。`[ ]` 表示待办，`[~]` 表示进行中，`[!]` 表示已有明确阻塞，原因见对应条目的 `blocked-by:`。真实模型质量与正式实验分别验收。

阶段依据包括[架构设计](../architecture/BACKEND_MODULE_DESIGN.md)、[复杂场景方案](../validation/next/NEXT_ACCEPTANCE_PLAN.md)、[四边界实现](../architecture/NEXT_BOUNDARY_REFACTOR.md)、[11 月 5 日真实诊断](../validation/next/NEXT_BOUNDARY_LIVE_20261105.md)与[观察工具验收](../guides/OBSERVABILITY.md)。后续的 S 和 M 结果以各自运行记录为准。[验收索引](NEXT_EVIDENCE.md)

## 阶段 0 与唯一装配入口

component: composition
- [x] 建立独立 temporal_memory_next 包和独立数据库目录 {#next-independent-package}
  from: roadmap
  increment: 独立后端阶段0
  tech: Python, pyproject.toml, SQLite
  验收范围：新包不导入旧 temporal_memory，默认库位于 runs/temporal-memory-next；旧包、旧库及历史实验保留，不自动迁移。
- [x] 用 bootstrap 装配可脱离 HTTP 和前端的写入查询浏览用例 {#next-composition-root}
  from: roadmap
  increment: 独立后端阶段0至1
  验收范围：build_backend 与 build_runtime 注入语义、存储、领域服务及可选观察接口；不采用在线方法替换。
- [x] 保存各批代码快照与受保护资产哈希并检查旧包导入边界 {#next-preservation-checks}
  from: roadmap
  increment: 分批验收
  验收范围：各批分别保存源码与测试前后证据；最新真实诊断核验616个受保护文件不变，不改写旧实验结果。
- [ ] 完成新后端干净环境安装和独立启动验收 {#next-clean-install}
  from: roadmap
  increment: 独立后端阶段6
  验收：新机器按声明依赖可安装，Mock、记录响应及配置的真实服务适配分别验证；不能以本机既有依赖代替。
- [!] 验收通过后一次性切换默认主入口并保留只读历史入口 {#next-main-cutover}
  from: roadmap
  increment: 独立后端阶段6
  blocked-by: 完整业务验收和独立 wheel 的干净安装尚未完成
  验收：默认在线主链只使用独立后端；旧数据库、P4、gold和历史实验仍用匹配归档实现复核，不长期维护两条主链。
- [!] 切换后核对失去调用者的旧职责和生产依赖退出清单 {#next-retire-legacy-responsibilities}
  from: roadmap
  increment: 独立后端阶段6
  blocked-by: 默认主入口切换尚未验收
  验收：退出旧Policy继承、重复查询资格、前端原文业务补判及运行时方法替换；保留归档资产，不将删除历史文件作为目标。
- [x] 完成记录回答与替代排序的初步可替换接口检查 {#next-extension-seam-smoke}
  from: roadmap
  increment: 独立后端阶段7
  验收范围：test_retrieval_and_semantic_adapters_are_replaceable 检查 RecordedResponseAdapter 与 StableObjectRanking；不是完整增量交付证明。
- [x] 用第二种真实 LLM 或 Embedding 验证只改适配器与装配 {#next-extension-adapter-proof}
  from: roadmap
  increment: 独立后端阶段7
  验收：固定场景下 M/T 不变；记录第二种适配实现及依赖变化，真实调用另按预算确认。
- [x] 用第二种召回或重排序策略验证 R 的独立扩展 {#next-extension-retrieval-proof}
  from: roadmap
  increment: 独立后端阶段7
  验收：只改 R 和装配，记忆修订与时间资格保持相同；比较完整范围与有界召回的覆盖声明。
- [x] 用导入格式或前端视图验证通过公开 A 用例增量接入 {#next-extension-client-proof}
  from: roadmap
  increment: 独立后端阶段7
  验收：新增入口不复制 M/T/S/R 业务判断，不绕过来源、版本和请求时钟契约。

## 阶段 1 与阶段 2 记忆契约和更新

### M 开发计划

M1 的四项 SQLite 检查及同批 319 项独立后端回归通过。该批的真实验收在 S 抽取遇到两次 HTTP 503；后续 M2 独立样例已完成一次真实写入和自然语言查询，另有一次问题解释超时。[第一批验收](../validation/next/MEMORY_IDENTITY_V1.md) · [M2 验收](../validation/next/PROJECT_SCOPE_RECALL_V1.md)

下表给出建议排期。各任务的复选框、稳定 ID 及验收标准在本节维护；看板按 `increment` 分批筛选。

| 批次 | 下一份可审阅的交付 | 启动条件 |
| --- | --- | --- |
| M1 身份与撤回 | 工程结果已归档。原 6 条写入、2 条查询仍待独立复测 | 已有后续真实写入进入 M，按原案例及预算恢复复测 |
| M2 项目范围 | [项目别名判定表](DESIGN.md#m2-项目别名判定表)四例获准并已实现。按获知时间使用声明，跨名回答分别引用事实与身份来源 | 已完成成对工程验收和有界真实诊断。复杂问法及全链路成本仍待更大样本验证 |
| M3 来源与修订 | 同一来源已支持当前版本时跳过重复归并。按版本分别展示直接证据和修订历史 | 已完成固定真实提案的前后回放及独立来源成对验收 |
| M4 历史修订 | 由版本定位可见历史段，追加更正并保留较新段。消息逐 ChangeSet 提交并分别记录进度 | 两项设计已批准。[领域与接口验收](../validation/next/WAVE1_ACCEPTANCE.md) |

条件等价由 A 的既有 `next-condition-contract-review` 与 S/M 协同评审。M2 的项目身份规则只处理项目范围。

component: m-memory
- [x] 定义来源内容提案变化集合版本快照及采用视图契约 {#next-memory-contracts}
  from: roadmap
  increment: 独立后端阶段1
  验收范围：SourceMessage、SourceQuote、MemoryContent、MemoryProposal、MemoryChangeSet、MemoryVersion、MemorySnapshot、MemoryView 和稳定 ID 可脱离 HTTP/数据库构造。
- [x] 将范围条件模态极性对象类型与目标时间纳入记忆身份 {#next-memory-identity}
  from: roadmap
  increment: 独立后端阶段2及四边界重构
  验收范围：跨项目、条件、模态、极性、类型和有效区间差异不按完全重复归并；不由偏好关系反推对象类型。
- [x] 在 M 统一裁定新增来源归并纠错状态变化及撤回 {#next-change-owner}
  from: roadmap
  increment: 独立后端阶段2
  验收范围：S 只提议关系和意图，M 唯一产生变更；未知关系不默认互斥，多值共存，旧版本可追溯。
- [x] 对完全重复直接追加来源并跳过无必要的比较调用 {#next-exact-duplicate-merge}
  from: roadmap
  increment: 四边界重构
  验收范围：空候选与完全重复不调用 compare；观察时钟或时间原文变化不单独制造同内容新卡片。
- [x] 对目标歧义和不满足修订条件的提案保留待澄清结果 {#next-deferred-proposal}
  from: roadmap
  increment: 四边界重构
  验收范围：未绑定、越界、跨范围或无明确修订意图的冲突进入 DeferredProposal，原文和提案保留，不默认为 ADD。
- [x] 用 ChangeCommitter 端口提交单个 MemoryChangeSet {#next-change-commit-port}
  from: roadmap
  increment: 优化第一批
  验收范围：M 不循环提交单条 SQL 变化；内部来源/会话一致性由领域契约检查，数据库已有关系由 I 核对。
- [x] 按获知截止从版本链重建纠错状态段及撤回视图 {#next-version-view}
  from: roadmap
  increment: 优化第二批
  验收范围：纠错更新当前段、变化保留前段、撤回退出采用；旧截止能恢复旧内容，补来源不复活已撤回记录。
- [x] 统一用途字段匹配并按原命题选择撤回目标 {#next-memory-scope-and-withdrawal}
  from: now
  increment: M1 身份与撤回
  同用途异键的重复陈述追加来源，跨项目的兼容陈述独立共存。查询共用用途字段匹配。候选完整且原命题唯一匹配时，只撤回该条记忆，旧获知视图及来源可复核。[M 验收](../validation/next/MEMORY_IDENTITY_V1.md)
- [ ] 复测 M 第一批三个场景的真实写入、查询和历史视图 {#next-memory-live-scenarios}
  from: now
  increment: M1 身份与撤回
  复用第一批冻结的两个会话、6 条写入、2 条查询和调用预算。核对灯塔项目两条来源、跨项目引用、武汉撤回前后的两份视图。逐项报告实际提案、裁定、提交、答案和未执行原因。若 S 漏提或服务失败，按实际阶段归因。[上次尝试](../validation/next/MEMORY_IDENTITY_V1.md)
- [x] 评审同一会话中项目别名的证据与获知时间契约 {#next-project-scope-protocol}
  from: now
  increment: M2 项目范围
  用户已确认[判定表](DESIGN.md#m2-项目别名判定表)。同会话直接指认从获知时起生效，相抵陈述保留，查询依赖有争议的归属时请求澄清。
- [x] 建立可追溯的项目范围身份归一并验证范围查询 {#next-project-scope-identity}
  from: now
  increment: M2 项目范围
  原名事实和直接身份依据分别写入、重开 SQLite，已核对明确别名、相似项目、迟到及冲突时的截止视图与来源。12 项场景验收通过。真实模型在一例别名声明中执行抽取、绑定和双引用回答，工具事实和问题解释使用固定输入。[复核记录](../validation/next/PROJECT_SCOPE_RECALL_V1.md)
- [x] 治理同一来源的冗余提案与重复归并产生的额外修订 {#next-atomic-proposal-cleanup}
  from: roadmap
  increment: M3 来源与修订
  P-E3 的 4 条真实语义提案及比较判断全部保留。M 实际提交的来源追加由 4 次降为 3 次，Rust 版本由 3 个降为 2 个，三项偏好各保留两条独立来源。[前后对照](../validation/next/SOURCE_REVISIONS_V1.md)
- [x] 区分直接支持证据与累计修订依赖并保存原文引用片段 {#next-support-provenance-contract}
  from: roadmap
  increment: M3 来源与修订
  J-E2 更正后的直接引用仅指向 J-E2 的原文片段，累计来源仍包含 J-E1。更正前的获知截止仍返回旧值与 J-E1。另以登记、更正、独立确认、恢复原值四个截止验证读取 v3 和证据 v6。[验收与复现](../validation/next/SOURCE_REVISIONS_V1.md)
- [x] 明确针对历史状态段的定点修订目标契约 {#next-historical-revision-target}
  from: now
  increment: M4 历史修订
  构造先住甲地、后住乙地、再纠正甲地记录的案例。分别列出更正前获知视图、更正后对过去的视图和最新视图，核对目标版本、旧来源和现行状态。目标有歧义时记录需要补充的依据。
- [x] 审核消息多提案的整体提交或局部成功政策 {#next-message-transaction-policy}
  from: now
  increment: M4 历史修订
  验收：现行为逐 ChangeSet 原子、消息可部分提交；用 F16 等代表场景确认是否需要变更，不声称现有整消息原子性。

## 时间模块的统一资格与缺口

component: t-temporal
- [x] 建立有效时间观察时间获知时间与目标时间对象 {#next-time-contracts}
  from: roadmap
  increment: 独立后端阶段1及四边界重构
  验收范围：TargetTime 与有效区间分开；reference_at 只是参考时钟，known_at 与版本实际 recorded_at 不混同。
- [x] 将确定闭区间未知边界与可能区间交给无存储依赖的 T 判定 {#next-time-qualification}
  from: roadmap
  increment: 优化第二批
  验收范围：普通最新断言可无日期；严格历史未知端不无限延续，明确端点当天可支持；观察不自动成为有效期。
- [x] 统一事实路径时间相容性并在检索前检查获知可见性 {#next-path-time-qualification}
  from: roadmap
  increment: 独立后端阶段4及优化第二批
  验收范围：不相容边使路径不成立，未知共时依据保持未知；未来来源不能进入候选、见证、计数、图路径及回答。
- [x] 完善时间值角色和原文依据以阻止消息日期成为无依据有效边界 {#next-time-role-evidence}
  from: now
  increment: 最新真实诊断后续
  验收：J-E2 截止日纠错只表明新值，不从消息日期05-10推断 valid_from；分别检查目标日期、观察、事件及获知时间。
  2026-11-24：时间提示与手工参考响应覆盖不替代真实角色判断验收；T 归一与资格职责保持不变。
- [x] 设计保留日期精度的观察时间输入契约 {#next-observation-precision}
  from: now
  increment: 最新真实诊断后续
  验收：T-E2 的 observed_at 纯日期得到明确日期精度表示或清楚的局部不适用说明；不通过补零点/时区伪造精度，也不全面放宽 Schema。
  2026-11-23：V3 使用带依据的时间提案，日级观察保存 observed_on，离线贯穿抽取/存储/历史查询验收通过；不自动把原始v2响应转换为新Schema，真实质量仍待复测。
- [x] 核对普通非时态关联和严格同时成立查询的不同需求 {#next-association-time-semantics}
  from: roadmap
  increment: 共享时间语义研究
  验收：latest_known 表达可见关联，strict_history 路径逐边支持指定日期，缺日期的共时查询记录待澄清。G 调用 T 的路径时间资格。

## 语义任务与真实模型边界

component: s-semantic
- [x] 建立可替换语义协议及 Mock 与记录响应适配器 {#next-semantic-ports}
  from: roadmap
  increment: 独立后端阶段1
  验收范围：extract、compare、interpret、bind、answer 的公开协议；记录响应当前在 semantic/mock.py 中实现，非另造未存在的 replay 模块。
- [x] 实现远程抽取比较问题理解与回答适配并保留原文校验 {#next-remote-semantic}
  from: roadmap
  increment: 优化第五批
  验收范围：Schema 与原文引用绑定在 S 边界完成，模型不写库；真实诊断已调用，任务存在不代表真实业务验收通过。
- [x] 以模型专用 DTO 替代直接暴露领域 tuple 与严格对象形状 {#next-model-dto-boundary}
  from: roadmap
  increment: 四边界重构
  验收范围：context 为 JSON 对象，time:null 一次性转为未知时间；非法形状不以多层猜测纠正链吞掉。
- [x] 把事实内容更新意图和目标时间从模型元数据中分离 {#next-semantic-role-separation}
  from: roadmap
  increment: 四边界重构
  验收范围：抽取只读取原文及 message_at；session/source/known 标识本地绑定，更正行为不代替被更正事实，目标月份不充当有效期。
- [x] 新增只绑定实际候选版本及路径端点的语义任务 {#next-semantic-bind}
  from: roadmap
  increment: 四边界重构
  验收范围：next-semantic-v2 允许开放关系；bind 不创造事实、不决定事务和时间资格，旧响应不自动升级。
- [x] 收敛语义模块内部 DTO 提示与任务执行职责 {#next-semantic-internal-seams}
  from: now
  increment: 2026-11-24 S模块内优化
  验收范围：model_io、prompts、remote 分别负责模型 DTO 与领域转换、五任务提示、单次调用与来源绑定。compare 移除审计元数据，保留完整语义内容、raw_text、候选数量与顺序。11 月 24 日使用契约包 1.0.0，v1 首轮和 v2 复测各自归档。当前契约包为 1.1.0，语义协议为 next-semantic-v3，提示为 next-semantic-prompts-v3。[M2 诊断](../validation/next/PROJECT_SCOPE_RECALL_V1.md)
- [x] 规范同次模型响应内完全相同的重复提案 {#next-semantic-exact-output-normalization}
  from: now
  increment: 2026-11-24 S模块内优化
  验收范围：仅在 Schema 解析后 quote、完整 content 与 explicit_intent 全部相同才保留首项，保留原始索引、重复警告及原响应；条件、时间、范围或意图不同均不合并。跨消息聚合与实际记忆身份仍由 M 处理。
- [x] 建立五语义任务的独立手工参考响应验收 {#next-semantic-five-task-offline}
  from: now
  increment: 2026-11-24 S模块内优化
  验收范围：30 个手工参考响应案例、39 项参考测试覆盖 extract、compare、interpret、bind、answer 及边界；参考用例不代表真实质量，真实运行另见 S 报告，不据此完成原八问题端到端查询验收。
- [~] 补验原子事实事实意图及条件计划的真实语义质量 {#next-semantic-quality-regression}
  from: now
  increment: 最新真实诊断后续
  验收：处理冗余抽取/重复撤回，检查未来月份、否定、条件计划、纠错与变化；保留原始请求响应和冻结配置，不能查询 gold 或改评分。
  2026-11-24：完成独立S任务30+10次真实诊断，部分改进但撤回/时间角色/对象粒度仍有失败，保持未完成；全部结果见S报告，不以38个结构化返回当语义通过。
  2026-11-24：五任务提示与参考用例已独立整理；本项仍按真实语义问题及其验证范围单独验收。
- [!] 采用真实 bind 与 answer 完成新查询主线验收 {#next-bind-answer-live-validation}
  from: now
  increment: 最新真实诊断后续
  blocked-by: 最新轮在首次 interpret 超时后停止，需先确认服务稳定性及新的受控调用安排
  验收：八个原计划问题逐项报告完成、失败、未执行与证据质量；人工参考绑定/Mock回答不得替代真实结果。
  2026-11-24：4个独立bind与4个独立answer任务已有真实结果及工程复核，但未运行原8题完整查询链，不替代本任务。
  2026-11-24：直接调用 S 五任务的独立诊断不等于原八问题经过 R/M/T/A/G 的完整查询链验收，本项保持未完成。
- [ ] 验证合法引用但回答曲解证据的剩余语义错误 {#next-answer-entailment-evaluation}
  from: roadmap
  increment: 答案质量验收
  验收：保留结构化原回答并人工或独立评分检查蕴含、模态及条件；引用 ID 校验通过不是文本语义正确性证明，不预设增加一层 LLM 审查。
  2026-11-24：见证引用与事实限定已纳入提示和手工参考用例；真实回答蕴含仍需独立评分，不能从 Schema 通过推出语义通过。

## 开放召回与覆盖

component: r-retrieval
- [x] 提供候选集合覆盖信息及完整范围读取接口 {#next-candidate-coverage}
  from: roadmap
  increment: 独立后端阶段2至3及优化第三批
  验收范围：visible/matched/returned、truncated、未知类型与完整枚举信息分开；完整读取不先调用有上限函数再伪装未截断。
- [x] 用开放候选召回替换自然语言关系的精确字符串前置拒绝 {#next-open-recall}
  from: roadmap
  increment: 四边界重构
  验收范围：字符相似度只排序；普通查询有界、列表完整、写入读取当前可见候选全集；不增“居住=居住在”词表。
- [x] 校验绑定版本引用并保留不完整候选覆盖声明 {#next-bound-candidate-selection}
  from: roadmap
  increment: 四边界重构
  验收范围：select_bound 限制本次候选及最多两条不同事实；实际连通性归 G，截断时未知匹配数量不伪造。
- [x] 在普通查询和列表查询的排序前限定显式结构化范围 {#next-context-scope-before-ranking}
  from: now
  increment: M2 项目范围
  验收范围：用相同主语和关系构造 0、50、100、1000 条异项目干扰，检查候选和范围内截断。通过独立预置事实和 Mock 原文写入两种 SQLite 入口核对普通回答、列表、获知截止及引用。写入继续向 M 提供跨范围比较候选。[验收](../validation/next/PROJECT_SCOPE_RECALL_V1.md)
- [~] 验证有界召回漏选与全量候选的规模和真实成本 {#next-recall-scale-cost}
  from: roadmap
  increment: 规模验收
  16 种输入 × 3 策略共 336 对公开写查的离线规模与实际本机耗时已复核。付费服务的实际 Token、费用或缺单价时的费用未知，随真实服务批次登记。[规模对照](../validation/next/WAVE2_SCALE.md)

## 应用写入查询与证据结果

component: a-application
- [x] 贯通原文先保存模型在事务外执行的写入用例 {#next-write-usecase}
  from: roadmap
  increment: 独立后端阶段2及优化第一批
  验收范围：source→extract→候选→M裁定→事务→结果；来源/提交成功事件均在实际落库后产生。
- [x] 以可见版本召回绑定适用性证据回答组成单一查询主线 {#next-query-usecase}
  from: roadmap
  increment: 独立后端阶段3及四边界重构
  验收范围：M先选版本，R召回，S绑定，按需G，统一适用性与T资格，再回答；普通查询不依赖图谱，wants_association不是硬分流开关。
- [x] 合并显式和自然语言获知截止且不允许模型放宽用户限制 {#next-query-cutoff}
  from: roadmap
  increment: 四边界重构
  验收范围：两种截止取较早者，非法或无时区截止不静默丢弃；在模型绑定及检索计数之前隔离未来记录。
- [x] 统一条件模态极性项目与终点类型的查询适用性 {#next-query-applicability}
  from: roadmap
  increment: 四边界重构
  验收范围：条件未知不当已满足，计划可按计划问题描述，错误对象类型不猜测；分别记录信息缺口，而非全部解释为时间不足。
- [x] 形成逐版本证据见证路径及来源规模的统一证据包 {#next-evidence-package}
  from: roadmap
  increment: 优化第三批及四边界重构
  验收范围：next-evidence-v4 与 next-read-view-v2；中间事实、修订来源、去重原文量计入；直接证据与 UNKNOWN 见证分开。
- [x] 核对答案状态版本引用和覆盖并提供可追踪失败回退 {#next-answer-boundary}
  from: roadmap
  increment: 优化第三批
  验收范围：越界、漏引用、memory ID替代version ID、擅自提升状态均拒绝；保留 answer_draft/error/mode，失败后单次确定性回退不冒充模型成功。
- [x] 浏览写入候选和图谱复用同一采用视图 {#next-browse-usecase}
  from: roadmap
  increment: 优化第二批
  验收范围：浏览可显示带资格标签的历史项，不将所有可见边视为答案；撤回与已退出当前状态不重入普通候选。
- [x] 迁出路由执行职责并持久化运行生命周期 {#next-run-coordinator}
  from: roadmap
  increment: 优化第四批
  验收范围：RunCoordinator 单执行线程，queued/running/终态及业务status分离；图谱真实投影后才发完成，部分提交事件可复核。
- [x] 审核条件未知与明确无条件的表示及匹配协议 {#next-condition-contract-review}
  from: roadmap
  increment: 复杂场景协议审核
  验收：条件缺失、明示无条件和带前提陈述分别表示。用 NX05 的计划与事实检查条件归一、现实前提和完成状态。
- [x] 确认回答证据预算与完整列表分批呈现政策 {#next-evidence-budget-policy}
  from: roadmap
  increment: 复杂场景协议审核
  验收：事实/版本、来源依赖、文本量与Token分开；不直接继承旧实验三事实上限，不暗中截断，超预算明确覆盖与缺口。

## 图谱投影与有限证据路径

component: g-graph
- [x] 只从采用 MemoryView 重建带版本和来源的图谱 {#next-graph-projection}
  from: roadmap
  increment: 独立后端阶段4及优化第二批
  验收范围：边对应具体 version ID，稳定 memory ID 保留；G不修改事实或创建独立图数据库。
- [x] 实现最多两跳路径并调用共享 T 资格 {#next-graph-paths}
  from: roadmap
  increment: 独立后端阶段4及优化第二批
  验收范围：路径连通、原方向、时间不相容、未知共时及知识截止；可见事实路径不同于因果推断。
- [x] 将浏览范围辅助边从回答事实路径中排除 {#next-graph-context-separation}
  from: roadmap
  increment: 四边界重构
  验收范围：查询 projection 的 include_context 关闭；范围连线不能伪装额外事实或绕过事实预算。
- [ ] 完成真实非空多跳及关系类型项目条件约束验收 {#next-graph-live-acceptance}
  from: roadmap
  increment: 独立后端阶段4验收补全
  验收：固定输入中的两条真实事实可构成有引用路径；时间/条件不符与三跳拒绝成对测试；最新真实轮未到达该链路。

## 数据库模型传输和持久化运行适配

component: i-adapters
- [x] 实现严格 JSON 往返和一致版本来源快照读取 {#next-sqlite-roundtrip}
  from: roadmap
  increment: 优化第一至二批
  验收范围：日期、观察时间、条件、模态与上下文重开库后可恢复；版本和来源在同一读事务读取。
- [x] 实现变更集原子提交及持久化身份和引用约束 {#next-sqlite-atomicity}
  from: roadmap
  increment: 优化第一批
  验收范围：来源不可变、跨会话目标拒绝、引用必须来自原文；第二操作失败回滚整集合但保留原文；不承诺整消息原子性。
- [x] 实现真实模型传输调用上限原始响应与用量审计 {#next-http-model-transport}
  from: roadmap
  increment: 优化第五批
  验收范围：超时/坏响应独立记录，已知Token与未知成本区分，不自动重试或改cap；实际语义错误不在I修正。
- [x] 以独立 runs SQLite 保存会话请求身份结果和有序事件 {#next-durable-run-store}
  from: roadmap
  increment: 优化第四批
  验收范围：运行表不写事实库；日志事务统一认领请求、分配序号及保存终态，旧JSONL不自动迁移或双写。
- [x] 实现请求键去重与同键内容冲突保护 {#next-idempotency}
  from: roadmap
  increment: 优化第四批
  验收范围：相同会话/操作/键/内容复用运行和首次默认时间；异内容409，无键同文本视为新操作，重复提交不增加模型调用。
- [x] 实现单执行者锁和中断运行的明确恢复状态 {#next-interruption-recovery}
  from: roadmap
  increment: 优化第四批
  验收范围：异常退出释放锁，重启将未完成运行记为 interrupted，不自动重跑；两个数据库之间不宣称 exactly-once。
- [~] 单独确认超时来源与模型服务稳定性 {#next-service-stability}
  from: now
  increment: 最新真实诊断后续
  验收：区分网络、上游排队和计算延迟，保留请求耗时及没有响应体的事实；不向M/T/G添加补偿规则。
- [x] 审核本地运行记录保留期与队列调用预算 {#next-run-retention-budget}
  from: roadmap
  increment: 本地运行完善
  验收：单执行者队列的排队/取消/保留政策明确；缺单价显示未知，不在未批准时执行全量付费测试。

## 临时 API 与界面接入

component: api-interface
- [x] 建立只映射 HTTP 与公开用例的 /api/rebuild 临时入口 {#next-rebuild-api}
  from: roadmap
  increment: 独立后端阶段5
  验收范围：sessions/messages/queries/runs/memories/graph；带时区ISO时间在HTTP边界解码，严格领域对象不直接接字符串。
- [x] 提供同步异步提交及按序号恢复的真实 SSE {#next-api-sse}
  from: roadmap
  increment: 优化第四批
  验收范围：wait=false 返回202，Last-Event-ID/after续读，心跳非业务阶段；终态停止，不重新提交消息或模型请求。
- [x] 为本地架构追踪和产物增加只读诊断接口 {#next-diagnostic-api}
  from: roadmap
  increment: 可视化观察工具
  验收范围：架构声明与实际调用分开，产物哈希和可选Phoenix链接可读取；接口不改变事实与资格。
- [x] 设计待澄清提案的用户确认接口和后续写入闭环 {#next-clarification-api}
  from: roadmap
  increment: 澄清交互完善
  验收：可查询原提案、候选、状态与来源。确认操作重验目标和版本，复用 M 产生变化，保留幂等运行及中断后可查的事件。

component: ui-workbench
- [x] 增加 backend-next 独立工作台入口并复用既有样式 {#next-workbench-entry}
  from: roadmap
  increment: 独立后端阶段6初次接入
  验收范围：?backend=next 访问独立会话与临时API，原默认在线链未切换；初步入口不等于三画布完整迁移。
- [x] 接入异步运行轮询实际状态和可刷新运行链接 {#next-workbench-runs}
  from: roadmap
  increment: 可视化观察工具
  验收范围：Mock写入查询与刷新回看已在浏览器验证；失败、回退与根运行完成分别呈现。
- [x] 展示实际模块调用的展开详情和 Phoenix 追踪关联 {#next-workbench-diagnostics}
  from: roadmap
  increment: 可视化观察工具
  验收范围：调用次数、输入输出、错误和产物引用来自记录；静态依赖不是执行轨迹，未记录不冒充跳过或成功。
- [ ] 完成三画布证据回放及终态重连的全量新契约浏览器验收 {#next-workbench-full-acceptance}
  from: roadmap
  increment: 独立后端阶段6
  验收：Memory Space、Timeline、Knowledge Graph、来源详情、旧值淡化、回答引用、长中文、键盘、缩放及减少动画；前端不解析原文补范围。
- [ ] 把待澄清提案接入现有面板并验证确认前后状态 {#next-workbench-clarification}
  from: roadmap
  increment: 澄清交互完善
  澄清 HTTP 契约已在 1.2.0 验收，界面确认和三画布刷新随工作台迁移验证。
  验收：歧义未解决前不显示已采用事实，不因等待用户而丢弃原文，沿用现有视觉设计。

## 可选观察层与启动工具

component: diagnostics
- [x] 组合包装模块公开接口并保存本地产物与实际调用追踪 {#next-observer-local}
  from: roadmap
  increment: 可视化观察工具
  验收范围：根/父子调用、起止、状态、错误及SHA-256产物；可选观察失败不改变已提交业务结果。
- [x] 对接 Phoenix OTLP 并验证本地远端追踪标识一致 {#next-observer-phoenix}
  from: roadmap
  increment: 可视化观察工具
  tech: Phoenix21, OpenTelemetry
  验收范围：最后一轮Mock查询8个span与本地ID一致；首次写入与查询共21span，实际模型调用0。
- [x] 用独立 Kedro-Viz 页面显示声明的八模块及契约连接 {#next-observer-kedro}
  from: roadmap
  increment: 可视化观察工具
  tech: Kedro-Viz12.4, React18
  验收范围：依赖与主React19前端隔离，按需加载；未接入Kedro执行器，不声明完整数据血缘。
- [x] 完成观察测试双前端构建和浏览器定位回看验收 {#next-observer-acceptance}
  from: roadmap
  increment: 可视化观察工具
  验收范围：累计207项离线测试、模块节点可见、展开详情、刷新与Phoenix ID对应；旧包全量未重跑。

component: launcher-tooling
- [x] 提供独立后端与可选诊断套件的本机启动入口 {#next-launchers}
  from: roadmap
  increment: 独立后端阶段5及观察工具
  验收范围：Start-TemporalMemory-Next.ps1、Start-TemporalMemory-Diagnostics.ps1 与对应脚本；独立Mock空间，不替换旧用户数据库。
- [x] 验证后台启停所属进程管理端口冲突和隔离依赖安装 {#next-launcher-lifecycle}
  from: roadmap
  increment: 可视化观察工具
  验收范围：仅停止启动器所属进程树，保留库和追踪；重复启动拒绝及端口释放实测，环境变量只影响子进程。

## 数据与评估执行

component: acceptance-data
- [x] 建立八场景六十四消息四十八查询及独立预期草案 {#next-acceptance-corpus}
  from: roadmap
  increment: 复杂场景验收设计
  验收范围：NX01偏好、NX02项目工具、NX03居住、NX04纠错预算、NX05条件计划、NX06同名、NX07时序路径、NX08冲突发布；预期未批准。
- [x] 定义八模块覆盖十六故障十二边界及规模变形规范 {#next-acceptance-specs}
  from: roadmap
  increment: 复杂场景验收设计
  验收范围：结构/引用/时钟/哈希校验；负载规模、替换命名、句式、未来插入、顺序、时区、关图及适配器替换是规范，不全部当已执行。
- [x] 固定三会话九消息八查询的真实开发诊断输入 {#next-live-diagnostic-data}
  from: roadmap
  increment: 优化第五批
  验收范围：next-live-batch5-v1.json 独立于旧S1—S7与19题gold，冻结本轮配置、数据和源码哈希。
- [ ] 人工审核复杂场景预期证据组和能力适用范围 {#next-acceptance-review}
  from: now
  increment: 复杂场景协议审核
  验收：SUPPORTED/PARTIAL/NOT_SUPPORTED/INCOMPATIBLE_PROTOCOL 与 PASS/FAIL/ERROR/NOT_RUN 分开，标注升级另存版本，不按已有预测调题。
- [x] 制作覆盖复杂场景的独立语义提案夹具并执行分层回放 {#next-acceptance-layered-replay}
  from: roadmap
  increment: 复杂场景验收
  验收：固定输入、前缀回放与全量导入旧cutoff比较，Mock不按题号读gold；区分原文理解、领域执行和最终答案。
- [x] 执行规模与成对组合测试并保留全部边界结果 {#next-acceptance-metamorphic}
  from: roadmap
  increment: 复杂场景验收
  验收：优先迟到加纠错、重复加条件、同名加项目、多值加预算、路径加获知截止；0/100/1000干扰等原定规模尚未全量验证。

component: e-evaluation
- [x] 建立仅调用公开应用用例的运行评分和回放基础 {#next-evaluation-scaffold}
  from: roadmap
  increment: 独立后端阶段1至3
  验收范围：当前scorer只返回状态与引用数量，是骨架；不等于答案准确性、证据充分性或完整基线评分器。
- [x] 完成首次只测不改的模块探针和 HTTP 边界诊断 {#next-original-diagnostics}
  from: roadmap
  increment: 优化前诊断
  验收范围：保留34项探针、HTTP时间问题、22项未通过及原响应；后续对应修复新增验收，不重写原失败结果。
- [x] 完成四批边界治理的离线与本机 TCP SSE 验收 {#next-four-batch-regression}
  from: roadmap
  increment: 优化第一至四批
  验收范围：53→92→127→149项；存储、视图、证据回答及运行恢复分别验证，真实语义调用0。
- [x] 完成第五批真实 Qwen 开发诊断并归档全部失败 {#next-batch5-live-run}
  from: roadmap
  increment: 优化第五批
  验收范围：161离线通过；真实29次调用含预检，关闭思考对照9写入2完成7失败，8查询6UNKNOWN2失败；未通过业务验收。
- [x] 完成四边界重构的两百项离线回归与受控只读回放 {#next-boundary-offline-regression}
  from: roadmap
  increment: 四边界重构
  验收范围：人工参考版本绑定和Mock回答使杭州案例supported；不冒充新模型效果，旧预测与gold不变。
- [x] 完成四边界后的受控真实复测并保留停止条件 {#next-boundary-live-run}
  from: roadmap
  increment: 最新真实诊断
  验收范围：18次Qwen、已知22249Token、费用未知；9写入7执行完成含1partial，首查询超时，7题NOT_RUN；bind/answer均0次。
- [x] 实现状态证据历史完整性覆盖与错误分层的独立评分器 {#next-independent-scorer}
  from: roadmap
  increment: 复杂场景评价
  验收：用人工正确/错误/缺失预测验证，分别统计事实、实际存储、最终状态、答案、来源充分性和执行错误；全UNKNOWN不能取得虚高分。
- [!] 完成原响应和固定版本的离线解释重放 {#next-recorded-response-acceptance}
  from: roadmap
  increment: 复杂场景评价
  blocked-by: 11 月 Next 的九批外置原始调用记录在当前工作区缺失，需取回对应原件后复核。
  验收：旧协议不靠改写JSON自动兼容，报告协议不兼容与真实模型失败，原始请求/响应、gold和旧结果保持不变。
- [ ] 审核完整真实回归范围及请求 Token 费用预算 {#next-full-live-budget}
  from: roadmap
  increment: 真实验收准备
  验收：小批预跑估算，明确未知usage与单价；未批准前不执行64消息48查询或正式validation/test的付费批量调用。
- [!] 在服务稳定与协议审核后完成复杂场景真实端到端验收 {#next-full-live-acceptance}
  from: roadmap
  increment: 独立后端阶段6验收
  blocked-by: 预期和评分协议待审核，完整真实调用预算尚未确认
  验收：完整分母、所有失败与NOT_RUN、分模块归因、非空修订/多跳/双时间对照和实际成本；不以少数成功输入宣称能力等效。
- [!] 为新后端执行同模型同可见范围同证据预算的 Graphiti 对照 {#next-graphiti-comparison}
  from: roadmap
  increment: 独立后端真实对标
  blocked-by: 需固定Graphiti版本及适配范围，确认共同任务和真实调用预算
  验收：分开内部请求数、答案正确、证据F1、错误覆盖、拒答覆盖、耗时和成本；时间语义不兼容单列，不沿用旧11题成绩。

## 当前优先顺序

M3 两项已完成。M4 下一步先以“先住甲地、后住乙地、再纠正甲地记录”评审目标历史段，再独立评审一条消息局部提交的行为。M1 的三个真实场景、查询的陌生问法及范围内候选超限时的覆盖与成本继续独立验收。[M 开发计划](#m-开发计划)

## 接口契约集中对齐 1.0.0

component: api-interface
- [x] 明确公开HTTP响应错误与旧运行只读分支并导出合法OpenAPI {#next-api-public-contract}
  from: now
  increment: 接口契约1.0.0
  验收：POST/GET运行同型，422只用于输入；新旧协议显式分支，来源/版本/视图按范围读取，无非法嵌套discriminator。

component: a-application
- [x] 保留部分提交结果并按真实步骤与提案输出事件 {#next-run-progress-contract}
  from: now
  increment: 接口契约1.0.0
  验收：第二提案失败仍有已提交记录；stage/step/proposal可复核，图刷新独立于写入；v1未完成归档不被恢复逻辑修改。
- [x] 向回答提供事实见证路径缺口并明确三类引用单位 {#next-answer-context-contract}
  from: now
  increment: 接口契约1.0.0
  验收：未知见证不升级事实，资格由本地保留；版本/记忆/来源引用分别输出，引用不合法时保留原提案并回退。

component: s-semantic
- [x] 统一更新意图入口与typed查询时间并提供严格五任务回放 {#next-intent-contract}
  from: now
  increment: 接口契约1.0.0
  验收：compare不再输出无效intent；S/T只转换一次时间，缺参数澄清不执行检索/回答；缺记录不静默使用Mock。

component: ui-workbench
- [x] 用生成类型消费新契约并接通幂等恢复与真实结果展示 {#next-ui-contract-client}
  from: now
  increment: 接口契约1.0.0
  验收：typed write/query/legacy分支，partial与澄清不误称完整成功；事件按序列、运行按ID恢复，诊断incomplete准确呈现，保留现有CSS。

component: delivery-docs
- [x] 整理文档目录收敛当前入口并保留历史正文与引用 {#next-docs-organization}
  from: now
  increment: 文档整理20261123
  验收：需求、架构、契约、指南、验收和归档可按用途查找；原方案与旧README保留，PHASE5章节锚点不丢失；冻结数据引用兼容、结构化任务ID保留。
- [x] 输出完整接口文档版本说明和可检查的机器契约快照 {#next-contract-artifacts}
  from: now
  increment: 接口契约1.0.0
  验收：独立实现0.2.0a1、契约包1.0.0，Schema/TypeScript可再生成及漂移检查；原项目版本和实验不被伪升级。

component: e-evaluation
- [x] 完成契约对齐的离线回归与浏览器Mock验收 {#next-contract-offline-acceptance}
  from: now
  increment: 接口契约1.0.0
  验收：独立后端242项通过；浏览器与生成工件结果见版本说明，不作为模型准确性或正式实验分数。

## Wave 0 仓库基线

component: launcher-tooling
- [x] 修复活跃文档并复验独立后端、契约和前端工具链 {#next-wave0-baseline}
  from: now
  increment: Wave 0
  验收范围包括文档与任务引用、历史资产保护、独立包导入边界、可选 HTTP 依赖、启动器、401 项既有回归、新增护栏用例、契约漂移和前端构建。[验收记录](../validation/next/WAVE0_BASELINE.md)
