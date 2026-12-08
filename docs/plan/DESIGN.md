# TemporalMemory 需求 契约与设计依据

## 接口契约 1.0.0 的职责收敛
applies-to: [next-api-public-contract, next-run-progress-contract, next-answer-context-contract, next-intent-contract, next-ui-contract-client, next-contract-artifacts, next-contract-offline-acceptance, next-observation-precision]
统一公开字段与版本，业务主责仍在原模块；运行结束、业务结果与图刷新分开，不通过新增中间业务层对齐接口。

契约包 1.0.0 定义时间提案、回答输入、归档运行读取和生成前端类型。1.1.0 更新直接来源的读视图与回答证据，详见下文 M3。1.2.0 的历史段定位、澄清确认、条件、时间和预算以 Gate 1 决议为依据。[Wave 1 验收](../validation/next/WAVE1_ACCEPTANCE.md) · [当前完整契约](../INTERFACE_CONTRACTS.md) · [1.0.0 版本说明](../contracts/v1.0.0/RELEASE_NOTES.md)

1.5.0 增加离线评分报告，能力标签、执行结果、观察到的存储损害与缺失标注各自登记。[评分协议](../validation/next/WAVE4_SCORER.md)

1.4.0 增加排队取消。单执行者只有成功将 queued 改为 running 才会启动实际用例。取消状态与取消事件在同一事务保存。HTTP 模型客户端把尝试总数与各阶段耗时写入审计。[运行稳定性和保留边界](../validation/next/WAVE3_STABILITY.md)

1.3.0 增加独立批量来源协议。检索在 M 提供的可见视图上开展；词面和可选向量只参与 R 的排序。固定场景和规模实验使用独立数据库与离线语义适配器。[Wave 2 验收](../validation/next/WAVE2_SCALE.md)

本文件只关联设计，不定义任务状态。已确认规则、实现现状和尚未实施的研究方向分别标明；原文中的候选技术或旧目录建议不自动视为当前代码。详细原记录见各节链接。

## 项目目标和研究问题
applies-to: [a-application, m-memory, t-temporal, g-graph, e-evaluation, delivery-docs]
目标是从中文连续对话维护可追溯的动态记忆，验证版本化、时间约束和有限图路径的实际价值，而非预先证明某个基线必胜。

需求来自 [PROJECT §1–2](../PROJECT.md)：RQ1 过期误用/错误覆盖；RQ2 关联证据与一至两跳问答；RQ3 可解释性、延迟和成本；RQ4 冲突、计划、模糊时间及拒答边界。原课程目标 P0/P1 与研究 P2 不等同于 Phase 0–6；早期演示截止日只作为历史，不重新承诺为当前期限。

## 冻结边界和架构演进
applies-to: [composition, legacy-core, legacy-models, legacy-graph, legacy-online, legacy-evaluation]
旧包中的六动作、断言 v2/v3、state-v1、旧 core/v2 与新独立 temporal_memory_next 是不同代际，不能按名称都叫“新核心”。

[模块设计 §16](../architecture/BACKEND_MODULE_DESIGN.md) 的渐进替换曾是方案；用户随后批准独立代码空间、冻结旧实现、最终一次性切换。以独立批次验收及 [PROJECT 顶部最新记录](../PROJECT.md) 为准。新包不导入旧包，不自动迁移旧库；旧数据与历史协议只读保留，未完成项在各代任务中说明是否已交接。

最初 Gradio、BERT-NLI、AutoDL、本地小模型等是候选路线，当前工作台用 React/FastAPI、语义验证用已有 Qwen 服务。不增加“必须补齐候选框架”的任务。历史 NetworkX/PyVis/BGE 已在旧链使用，新 G 和 R 不因此自动拥有相同依赖或验收。

## 一项判断的唯一所有者
applies-to: [a-application, m-memory, t-temporal, s-semantic, r-retrieval, g-graph, i-adapters, api-interface, ui-workbench]
M 管变化与版本选择，T 管时间，R 管候选覆盖，S 管语义提案，A 管流程和最终证据适用性组合；API、I 与前端只执行各自边界职责。

依据 [模块设计 §10、§14–15](../architecture/BACKEND_MODULE_DESIGN.md) 与 [四边界重构](../architecture/NEXT_BOUNDARY_REFACTOR.md)。HTTP 检查外部命令形状，S 解码模型 DTO 并绑定来源，M 裁定身份/范围/修订，I 通过事务落实一致性。内部已类型化对象不反复 JSON 往返校验。引用存在不等于自然语言答案已被证明，不能用所有函数重复校验替代语义质量测试。

## 共享契约与内部小能力
applies-to: [m-memory, t-temporal, r-retrieval, s-semantic, a-application, g-graph]
共享是复用一个有明确归属的领域概念，而不是另建万能 common 模块；同一时间函数可以用于状态、证据和图路径而不复制规则。

| 契约或小能力 | 当前归属 | 使用方与边界 |
| --- | --- | --- |
| SourceMessage / SourceQuote | M.models，S 构造边界 | M/I 留存，A/G/前端引用；引用原文不被展示层重写 |
| MemoryContent / Proposal / Version / ChangeSet / View | M | R 查候选，S 比较，G 投影；只有 M 生成最终变化 |
| TimeAnnotation / TargetTime / QueryTimeScope | T | S 映射，M 选视图，A/G 请求资格；不访问存储 |
| QueryNeed / QueryBinding / CandidateSet / Coverage | R 契约，S 解释/绑定 | A 消费；ID、完整范围、截断和未知类型不能丢失 |
| EvidencePackage / AnswerResult | A 契约 | S 回答、E 评分、UI 高亮；不把相关事实自动当充分依据 |
| RunEvent / 请求时钟 | A，I 持久化 | SSE/UI 只回放实际阶段；领域事件时间与调用耗时分开 |
| 稳定 ID 与版本身份 | 所属领域构造位置 | 图边/来源/版本互相引用；ID 不承担语义归一 |

模块内部文件和公开入口见 [ARCHITECTURE](ARCHITECTURE.md)。原计划中的 `semantic/replay.py`、`retrieval/scope.py` 等职责可由现有文件承载，目录相同不是验收标准。接口列表是职责说明，不授权创建空壳类。

## 二十项需求到模块的路径
applies-to: [a-application, m-memory, t-temporal, s-semantic, r-retrieval, g-graph, i-adapters, e-evaluation, ui-workbench, acceptance-data]
以需求 N01–N20 检查模块是否完整，不能把“某目录已创建”替代行为验收。表中路径是目标职责流，不保证每个真实样例已通过。

| 原需求 | 经过的模块 | 验收重点 |
| --- | --- | --- |
| N01 无日期偏好与苹果类型 | A→S→R→M→I | 无日期能保存，关系不推定对象类型 |
| N02 重复和来源追加 | A→S→R→M/T→I | 不重复卡片，独立来源与观察时间保留 |
| N03 多值共存 | A→S→R→M→I | Python/Go/Rust 不自动互斥 |
| N04 同工具跨项目 | A→S→R→M→I，A.browse→UI | context 结构化，不由前端恢复范围 |
| N05 事实/计划/条件/否定 | S→M/T→I，A.evidence→S.answer | 条件未知与无条件不同，计划不当完成事实 |
| N06 截止日纠错 | S→R→M/T→I | 保留旧认知，属性日期不当生效边界 |
| N07 居住状态变化 | S→R→M/T→I | 按证据采用新状态，不猜连续性 |
| N08 明确撤回 | S→R→M→I | 目标唯一，撤回不生成反向事实 |
| N09 当前状态 | S→M.select_view→R→T→A→S | 当前已知与现实永续区分 |
| N10 严格历史 | S→M→R→T→A→S | 明确日期资格，未知不补全 |
| N11 迟到证据/过去获知 | M.select_view→R/S→T | 在召回和模型绑定前隔离未来信息 |
| N12 完整多值列表 | S→R→M/T→A→S | 完整范围读取与回答预算分别统计 |
| N13 关联项目工具 | S→R→G→T/A→S | 一至两跳连通、逐边资格和来源 |
| N14 澄清歧义 | S→R→M→A/UI | 保留提案，澄清再走同一用例 |
| N15 卡片/簇/时间线/图 | A.browse→M/T/G→UI | 同一范围指向同一版本 |
| N16 阶段展开和断流 | A.run→I.run→API/SSE→UI | 实际事件推进，重连不重交 |
| N17 更换模型/向量 | S/R→I，composition 装配 | M/T 不变，质量与成本重新验收 |
| N18 导入导出 | 输入适配→A，A.browse→输出 | 共用写入规则，保留获知与导入时钟 |
| N19 对照消融/复核 | E→公开 A 用例→独立评分 | 同配置、输入、预算，gold 不进在线 |
| N20 回答证据高亮 | A.AnswerResult→UI | 使用稳定引用，非从答案文字猜匹配 |

来源：[BACKEND_MODULE_DESIGN §8](../architecture/BACKEND_MODULE_DESIGN.md)。实际已完成程度看任务和验收文件，不在设计表重复标记。

## 写入与版本管理
applies-to: [a-application, s-semantic, r-retrieval, m-memory, i-adapters]
原文先留存，再抽取、召回、比较，由 M 提出变化集合后提交；模型调用在 SQLite 事务之外，提交成功后才报告写入完成。

当前 `WriteApplication.remember` 对每个提案读取视图；精确重复或空候选跳过模型比较。M 可新增、追加来源、纠错、状态变化、撤回，也可返回 deferred；全消息可能 partial，不能称为全消息原子成功。原始提案、比较与实际变化分别保存，保留业务需要澄清与技术失败的区别。

语义原子性缺口包括同一来源重复抽象断言导致多次 merge、更正和冗余撤回并存。后续在 S 的原子提案和 M 的变化集合边界设计，不增加每个样例的黑名单。依据：[四边界真实复测 §2、§5](../validation/next/NEXT_BOUNDARY_LIVE_20261105.md)。

## M 项目身份与修订的设计顺序
applies-to: [m-memory, next-project-scope-protocol, next-project-scope-identity, next-atomic-proposal-cleanup, next-support-provenance-contract, next-historical-revision-target, next-message-transaction-policy]

M 按原名保存项目范围，另行保存有直接来源的项目身份声明。R 和 A 在对应的获知截止使用同一归属判定；用途等结构化字段沿用原有比较规则。[范围比较](../../src/temporal_memory_next/memory/identity.py) · [项目声明](../../src/temporal_memory_next/memory/project_aliases.py)

M3 已核对同来源的集合复述、独立消息的重新确认及纠错前后的直接来源。M4 用目标版本定位历史段，追加更正并保留当前住所。多提案消息仍逐 ChangeSet 原子提交，原文、成功版本与其余项的处理状态可跨重启核对。[M 开发计划](NEXT_TASKS.md#m-开发计划)

### M2 项目别名判定表

**2026-11-25 用户确认。** 在单个会话内采用用户明确指认的别名。名称、后缀或所用工具相似，只能提供查找线索。下表四行是独立的构造案例。来源编号指向本行对应原文。时间均为 2026 年 6 月北京时间（UTC+08:00），表内记录的是系统获知时刻 `known_at`。每次查询只使用在 `known_as_of` 当时可见的依据。

| 场景 | 来源原文与获知时刻 | 建议的写入行为 | 查询与期望证据 |
| --- | --- | --- | --- |
| 明确别名 | A1，01 日 09:00「星河-01项目也叫银帆。」A2，01 日 10:00「银帆使用 Go。」 | 保留两个原名和 A1 的身份依据，工具事实归入该项目，直接来源为 A2。 | 01 日 11:00 问「星河-01项目用什么工具？」答 Go。A2 支持工具，A1 支持跨名称归属。 |
| 相似项目 | B1，01 日 09:00「星河-01 用 Go。」B2，01 日 10:00「星河-01B 用 Rust。」 | 按原项目名分别保存。 | 01 日 11:00 分别问两项目的工具，星河-01 返回 Go（B1），星河-01B 返回 Rust（B2）。 |
| 迟到确认 | C1，01 日 09:00「北辰使用 Julia。」C2，03 日 09:00「我 1 号说的北辰就是晨星项目。」 | C1 按「北辰」保存。收到 C2 后，当前视图可把 C1 关联到晨星项目，同时保留 C1 的原名和历史版本。 | 对同一句「晨星项目用什么工具？」，截止 02 日 12:00 缺少跨名依据；截止 03 日 12:00 可答 Julia（C1、C2）。两个截止均可按「北辰」查到 C1。 |
| 身份依据冲突 | D1，01 日 09:00「银帆就是北辰。」D2，01 日 10:00「北辰用 Go。」D3，02 日 09:00「银帆和北辰是两个项目。」 | 分别保留 D1、D3 的陈述和时刻，D2 按原名可查。D3 没说明身份发生变化或前说有误，跨名归属待澄清。 | 截止 01 日 12:00，按银帆可答 Go（D1、D2）。截止 02 日 12:00，按银帆应指出两条身份陈述冲突（D1、D3）；按北辰仍可答 Go（D2）。 |

获批规则以同一用户明确指认为依据，从系统获知该依据起按原文明示的范围解释旧称。相抵陈述分别保存；若确认归属会改变答案，跨名查询请求澄清。第三方转述、模型推测和涉及改名日期的案例需要各自的来源或有效时间依据。工具、职责等事实的历史有效区间仍按各自来源判定。[开发验收](../validation/next/PROJECT_SCOPE_RECALL_V1.md)

### M3 直接来源与修订依赖

M 先确定哪个版本是这次归并的目标。该来源已经直接支持目标且没有新增的明确观察日期或时刻时，保留提案和判断记录，跳过重复提交。同条消息的不同观察可以分别查证，来源 ID 计一次。另一条消息重新确认可独立追加来源。纠错生成包含新证据的版本，旧版本和前驱链仍可审查。

M3 的读取视图 `next-read-view-v3` 中，`direct_support` 给出支持所选内容的来源及可用原文片段，`source_ids` 保留累计修订来源。证据协议 `next-evidence-v6` 将引用版本的直接来源交给回答。片段缺失时保留来源 ID，原文位置留空。按获知时间先选版本，再读取当时的直接依据。[M3 归档及边界](../validation/next/SOURCE_REVISIONS_V1.md)

## 时间角色和双时间读取
applies-to: [t-temporal, m-memory, s-semantic, a-application, g-graph]
有效时间、观察时间、获知时间、目标日期分别表达；观察到新状态可以影响当前采用，但不能凭观察日期确定真实历史边界。

已确认日期闭区间，简单相对日期按原文所属消息或提问的参考时间解析且保留原文；未知结束日不等于持续有效。strict_history 需要有效时间证据，latest_known 可回答无日期普通记忆。迟到证据改变现在对过去的理解，但 known_as_of 仍恢复过去实际知道的版本。

剩余真实问题：更正把消息日期误填 valid_from；observed_at 返回纯日期但接口要求 datetime。不能自动拼零点与时区来假造精度，不能用“所有日期都忽略”规避严格历史。在 1.2.0 中，T 检查起止角色的原文依据，误用消息日期的起点留空并保留告警。

来源：[PHASE5 §22–24](../PHASE5.md#shared-temporal-stage1)、[NEXT_BATCH2](../validation/next/NEXT_BATCH2_ACCEPTANCE.md)、[NEXT_BOUNDARY_LIVE](../validation/next/NEXT_BOUNDARY_LIVE_20261105.md)。

## 查询 语义绑定 证据回答和预算
applies-to: [a-application, r-retrieval, s-semantic, t-temporal, g-graph, ui-workbench]
自然语言问题先被理解为需求，再在获知范围内召回和绑定现存版本；直接证据与有限路径按需要组合，最终回答只能消费证据包。

新链 interpret→select_view→recall→bind→build_evidence→answer；图谱只为关联需求扩展。A.evidence 统一检查模态、条件、极性、对象类型与 context，时间委托 T；S 不决定最终数据库状态。引用按版本定位，旧引用不能偷偷改名为当前版本。

完整枚举与 Top-K 截断分开；候选覆盖、选中事实数、依赖/来源链和文本量分别报告。旧实验“3事实/3断言/8000字符”是对应版本的冻结预算，不能不经设计就当成新链硬上限；1.2.0 按四个独立上限选择完整证据组。版本、唯一来源、来源字符、包含输出预留的模型 Token 分别计量。续页按会话与同一快照读取。语义相关、引用合法、证据充分和答案正确是不同评价维度。

来源：[旧查询设计与修复](../PHASE5.md#query-service-refactor)、[NEXT_BATCH3](../validation/next/NEXT_BATCH3_ACCEPTANCE.md)、[四边界重构](../architecture/NEXT_BOUNDARY_REFACTOR.md)。新 bind/answer 本轮真实未执行，Mock 与受控参考绑定不作为其准确率。

## 图投影与证据依赖
applies-to: [g-graph, t-temporal, m-memory, a-application, legacy-graph]
图只投影已提交记忆，不维护第二套事实真相；路径每一步有版本与来源，历史查询逐边满足日期、条件和获知截止。

互斥单值的最新采用依据 M；多值共存不新增互斥规则；计划、假设和否定保留标签。两条分别最新的观察不证明同时成立。图边的原始方向和查询遍历方向分开，中间事实同样计入证据。

目前有限路径不等于 S7 推导依赖失效维护。旧状态演化/替代审计不是普通可遍历事实；普通关联采用截止前的路径，严格同日共时由 T 逐边核验指定日期，缺日期时要求澄清。

来源：[PHASE4_GRAPH](../archive/legacy/PHASE4_GRAPH.md)、[PHASE5 §24](../PHASE5.md#shared-temporal-stage3)、[NEXT_BATCH3](../validation/next/NEXT_BATCH3_ACCEPTANCE.md)。

## 界面与运行事件
applies-to: [ui-workbench, api-interface, a-application, i-adapters, launcher-tooling]
保持认可的浅色视觉与 Memory Space/Timeline/Knowledge Graph；流程变化时只调整节点和字段，动画始终来自实际记录。

历史展示包含可展开数据流、暂停/单步/倍速、原文详情、审批与笔记、记忆簇、环绕及分层布局、实体外环、弱化无关卡片和过期卡片。UI 不从原文重新猜项目范围、时间或纠错。原模拟补充数据、S1–S7、真实模型三模式清楚区分。

新 API 将写入与查询记为 `next-runs-v2`，将解答待处理写入提案的 resolve 记为 `next-runs-v3`。两者新事件均使用 `next-events-v2`。请求键按会话和操作隔离，同键不同内容返回 409，重连按序号读取事件。单执行者重启时将未完成的当前协议运行标为 interrupted。v1 归档按原记录只读。事实库与运行日志分别提交，新旧页面独立管理会话。

来源：[前端设计](../../frontend/前端设计.md)、[PHASE5 §25–40](../PHASE5.md#workbench-replay)、[NEXT_BATCH4](../validation/next/NEXT_BATCH4_ACCEPTANCE.md)。

## 观察工具的分工
applies-to: [diagnostics, ui-workbench, composition, launcher-tooling]
Phoenix 诊断真实调用，React Flow 展示项目运行，Kedro-Viz 比较声明结构；它们复用追踪和模块描述，均不接管记忆业务。

本地完整产物用哈希引用，Phoenix 预览有明确上限；Mock 无实际 Token 则不伪造成本。主 React 19 和 Kedro React 18 分离构建，Phoenix 隔离环境。T/G 内部细粒度追踪是可选增量，调用图不等于完整数据血缘，未记录不能等同未执行。

来源：[OBSERVABILITY](../guides/OBSERVABILITY.md)、[DECISIONS 2026-11-07](../DECISIONS.md)。

## 数据适配 双轨实验和四项评分规则
applies-to: [legacy-evaluation, e-evaluation, acceptance-data, delivery-docs]
Track A 使用审核兼容子集，Track B 保留完整 S1–S7 并报告 SUPPORTED/PARTIAL/NOT_SUPPORTED/INCOMPATIBLE_PROTOCOL；兼容分数和完整覆盖率必须一起呈现。

保持原 ZIP、哈希、gold 和预测，旁路标注版本化。事件主操作、候选动作、存储变化和最终视图独立评价；不做 CONFIRM→DISPUTE、IGNORE→RETAIN 的同义映射。V3 四规则：保留原模态/年份输出；固定 ADD/COEXIST 候选与单位；状态比较加 modality/condition；审核后的替代充分证据组允许组间替代而组内共同充分。

输入只含公开问题、时钟与可见来源，gold 仅在评分阶段读取；known_as_of 同时约束内容、版本、引用和中间路径。B0 追加+Embedding、B2 版本化、Ours 共享 B2 写入+图、消融关闭路径时间检查。B1 直接覆盖和 B3 静态图是早期可选基线，不替换当前四方案。

实际错误覆盖、版本/来源完整性、当前/历史/双时间答案、过期误用、证据 P/R/F1、路径连通与充分、正确/错误拒答、覆盖、失败、p50/p95、Token/成本分别统计。无标签指标记未计算，不用代理量冒充真实损害；全部 UNKNOWN 不能获高分。NOT_RUN 不能填成错误答案或语义拒答；其分母规则随对应预先冻结的诊断/评分协议披露。

来源：[PHASE5 §1–5、§13](../PHASE5.md)、[19题批准与V3](../PHASE5.md#reliable-v3)、[Graphiti协议](../PHASE5.md#refactor-batch5)。正式 validation/test 和付费批量须先确认预算与审核，当前无新增授权。

## 复杂验收与研究扩展的边界
applies-to: [acceptance-data, e-evaluation, t-temporal, m-memory, g-graph]
新 NX 数据用于暴露架构与行为边界；64 条来源、48 个查询及故障/边界规范属于草案，不等于真实执行覆盖或已批准 gold。

NX01 偏好/水果/品牌，NX02 跨项目工具，NX03 居住与迟到，NX04 更正/延期/撤回，NX05 条件计划，NX06 同名实体，NX07 时间不相容多跳，NX08 冲突来源。离线正反例、结构化输入、保存响应回放、真实端到端分别验收。

S3 可按 M4 协议修订明确的历史状态段；冻结数据标签的逐项适用性仍需核验；S5 要区分可能迁移窗口和真实有效期，“上中下旬”约定仍待明确；S7 需新增显式证据依赖和失效维护，会影响 M/G 与查询契约，不能仅通过图边删除实现。保持 P4 资产和旧协议独立。

来源：[NEXT_ACCEPTANCE_PLAN](../validation/next/NEXT_ACCEPTANCE_PLAN.md)、[PHASE5 §4](../PHASE5.md#extensions)。

## 增量开发和必须演进契约的需求
applies-to: [composition, i-adapters, r-retrieval, t-temporal, m-memory, g-graph, ui-workbench, e-evaluation, road-hybrid-retrieval, road-query-cache, road-open-domain, road-view-extension, road-batch-import-export, road-metric-extension, road-external-benchmark, road-cost-aware-memory, road-complex-time, road-uncertain-window, road-probabilistic-time, road-s3-correction-protocol, road-source-trust, road-cross-session-identity, road-feedback-retention, road-learned-resolution, road-memory-pollution, road-derived-dependencies, road-propagation-study, road-external-graph-store, road-multimodal-evidence, road-concurrent-execution, road-multi-user, road-online-evaluation, road-adaptive-architecture]
新模型连接、检索策略、导入格式和展示可以局部扩展；概率时间、依赖失效、可信度仲裁、跨会话身份、多模态和并发需要承认契约变化。

依据 [模块设计 §9、§12、§15](../architecture/BACKEND_MODULE_DESIGN.md)。先完成阶段7的模型/检索/格式三个替换实验，再讨论长线研究。可扩展性意味着职责总体稳定，不承诺任意需求永不改核心。具体候选见 [ROADMAP_TASKS](ROADMAP_TASKS.md)，均未因本次计划整理启动。

## 交付 发行和资产保全
applies-to: [delivery-docs, launcher-tooling, composition, legacy-evaluation]
课程报告、启动成功、Mock 界面、正式实验和稳定发行是不同交付；不能用一个完成状态替代其他验收。

旧发行评估为 808 passed/10 failed，候选 v0.2.0-alpha.1 未发行；新后端 207 项离线不能冲销旧失败。数据集 v3.1、API v2、协议号和软件版本各自管理。课程 Word 报告按本人独立完成和真实局限撰写，仅为文档资产。

正式切换需独立库、核心场景、图/查询一致性、SSE恢复、Mock/离线/真实适配和干净环境安装均验收。保留旧源码与运行归档，不自动推送远端、删除历史、训练或下载大型模型。

来源：[RELEASE_READINESS](../archive/legacy/RELEASE_READINESS.md)、[PROJECT](../PROJECT.md)、[课程报告](../reports/TemporalMemory_课程项目报告_王有强.docx)。
