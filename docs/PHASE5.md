# Phase 5 — 实验评估

更新时间：2026-10-17 · 文档修订 r3。本文统一维护 P5 的能力边界、数据与评分协议、扩展设计、实施计划和实际审计结果，取代原来的五份分散文档。文档合并不改变研究协议或业务语义。

需求入口：[PROJECT.md](PROJECT.md)；进度：[TASKS.md](../TASKS.md)；开发历史：[DEVLOG.md](DEVLOG.md)。

## 导航

- [1. 目标与当前状态](#status)
- [2. 能力覆盖矩阵](#capabilities)
- [3. 数据适配与独立评分协议](#protocol)
- [4. 最小研究扩展设计](#extensions)
- [5. 研究价值与结论边界](#research)
- [6. 实施计划与预算控制](#plan)
- [7. 首轮审计与验证记录](#audit)
- [8. 环境、命令与交付文件](#usage)

<a id="status"></a>

## 1. 目标与当前状态

检验版本化记忆能否减少失效信息误用，以及时序图谱在相同证据预算下能否改善关联证据召回。不预设完整系统一定优于基线。

| 状态 | 内容 |
| --- | --- |
| 已确认 | Track A 审核兼容子集主实验；Track B 保留全部 S1–S7 的能力诊断 |
| 已确认 | 沿用 B0/B2/Ours；消融仅关闭图路径时间检查，B2/Ours 共用写入 |
| 已完成 | 原数据独立校验、来源哈希锁、能力分析、最小无 gold 输入与结果评分框架 |
| 已验证 | 195 项测试通过，P4 的 10 项回放检查通过；离线探针为 7 场景/38 查询 |
| 待审核 | 逐单位能力/查询适配、原生动作与状态侧标注；尚无 Track A 批准单位 |
| 待实施 | 公平基线执行器、状态型评分及真实 Qwen/BGE 链路；S3/S5/S7 扩展需先讨论 |
| 已授权 | 后续 5–10 个 dev 场景真实预跑；首轮实际付费 API 调用为 0 |
| 待确认 | 正式 validation/test 付费预算、独立人工审核安排及具体统计推断口径 |

统一虚拟环境为 `.venv`，Python 3.12.13。当前结果属于结构与功能验证，尚无正式模型质量或图谱增益结论。原始 ZIP、标准答案和 P4 核心逻辑保持原样。

<a id="capabilities"></a>

## 2. 能力覆盖矩阵

依据：最新版 PROJECT.md §7、用户确认的双轨方案、当前源码、dev 中每类首个代表场景及开发集结构统计。分类是代码能力审查，不是模型表现，也不是独立人工标注审核。

### 支持状态的单位

- SUPPORTED：指定子能力已有完整数据路径，按兼容协议可评价，不承诺每个输入预测正确。
- PARTIAL：已有部分子能力，但完整场景不能全部评价。
- NOT_SUPPORTED：指定任务所需机制不存在，不能以 UNKNOWN 冒充执行成功。
- INCOMPATIBLE_PROTOCOL：动作单位、时间解释、模态或接口不同，尚不能公平对齐。

整类状态取完整场景的保守判断；一个 PARTIAL 场景可同时包含 SUPPORTED 和 NOT_SUPPORTED 子项。原包完整保留。Track A 必须逐事件/查询旁路审核，不以类别整体删除数据；Track B 保留所有单位及覆盖状态。

### S1–S7 矩阵

| 场景 | 整类状态 | 已有能力及代码依据 | 缺失或协议差异 | 评价影响 |
| --- | --- | --- | --- | --- |
| S1 兼容/去重 | PARTIAL | `memory/policy.py:same_claim,ConservativePolicy.decide` 支持精确重复 MERGE、多值 COEXIST；`graph/projection.py`、`reasoning/paths.py` 支持显式 2 跳；`storage/sqlite.py:sources` 保存合并来源 | 数据的事件级 ADD 可能对应多个候选的 MERGE/COEXIST；项目实体不在默认 LLM subjects；日期未知的路径只表示不确定关联；尚无无标签查询适配与 MEMORY_COUNT 定义 | 可测集合、来源与关联证据；候选动作须独立审定。不能把关系存在当作日期有效或全部支持 |
| S2 状态演化 | PARTIAL | 显式唯一目标、明确起点的 SUPERSEDE 和闭区间截断；`MemoryManager.at/accepted`、`SQLiteStore.list_latest_revisions`、`GraphProjector.refresh(known_at=...)` 支持历史 | E3 是另一天的 POINT，同值但时间不同，工程不自动 MERGE；开区间断言的持续性与日期确定查询需审查；自然语言替换未必符合明确 intent 条件 | 已审定的显式更新/历史子项可入 A；跨时间同值合并、模糊有效性留诊断，不能通过改时间让其合并 |
| S3 历史纠错 | PARTIAL | 原始 Episode、修订、来源不可覆盖；`ConservativePolicy.decide` 对 correct 返回 CONFIRM；可保留纠错前的 known_at 认知，计划标签保留 | **NOT_SUPPORTED：自动纠错事实视图**。原事实内容/起点不可改，`append_revision` 仅允许截止、失效和状态变化；无纠错专用版本关系；YEAR/整数值与现有字符串/日期契约不同 | 可以测保留证据及安全待确认；不能将 CONFIRM 当 REVISE 成功，也不能声称纠错后的现值已维护 |
| S4 争议保留 | INCOMPATIBLE_PROTOCOL | `analysis.uncertain` 可触发 CONFIRM，`SQLiteStore.pending` 保留候选及原来源 | 原生抽取无 UNVERIFIED_REPORT 模态；CONFIRM 不等于已维护的 DISPUTED 候选集合；无 CANDIDATES/官方截止查询适配；空 claims 的 RETAIN 事件在当前 pipeline 可能无请求而不保存 Episode | 来源存在/不选边可单独检查；不能把未核实内容接纳成可靠事实。RETAIN/IGNORE 不映射，整类先保留协议诊断 |
| S5 模糊时间 | PARTIAL | `ValidDateRange` 对未知边界三态判断；`DateResolution`/`make_candidate` 将可解析的可能范围与事实边界分开 | **NOT_SUPPORTED：旬范围解析、迁移窗口约束求交及窗口内外状态恢复**。当前只支持日/周表达；未知起点替换会 CONFIRM；原数据 DATE_RANGE 是迁移时点范围，不是整段事实成立 | 可测不编造日期；不能称已恢复迁移窗口或历史城市，也不能用全部 UNKNOWN 替代应可确定的窗口外答案 |
| S6 迟到证据 | PARTIAL | 记录/系统写入时间与 valid 日期独立；`known_at`、来源按时刻过滤和历史读快照已有实现 | **NOT_SUPPORTED：用迟到迁移事件重建两条旧事实的起点和历史区间**。更新旧起点被存储契约拒绝，未知起点演化与跨谓词迁移推导无专门规则 | 可验证旧认知隔离；不能据接口支持就声称迟到证据后的历史修正已正确。应对同一 valid_at 的两个 known_as_of 分别评分 |
| S7 假设依赖失效 | PARTIAL | 显式点观察可保留，不自动假定只有一次迁移；有来源简单 1–2 跳与旧版本追溯 | **NOT_SUPPORTED：Hypothesis/Derivation 的显式分层、依赖边、失效传播、多次迁移时间线重建和计数**；复合 object 无类型化事件模型 | “从未产生该假设”可评价为未错误提升，不能算已执行失效传播。INVALIDATE_INFERENCE、三次迁移及关联结论重算留完整诊断 |

### 子能力直接结论

| 子能力 | 状态 | 依据 |
| --- | --- | --- |
| 来源与不可覆盖版本、MERGE 来源累计 | SUPPORTED | `storage/sqlite.py` 的追加表、触发器、sources/history |
| 满足 Phase 2 条件的明确取代 | SUPPORTED | `memory/policy.py`、`memory/manager.py` |
| 已接受事实的系统历史快照与三态日期过滤 | SUPPORTED | `MemoryManager.at`、`GraphProjector.refresh` |
| 有显式事实和精确实体的 1–2 跳证据路径 | SUPPORTED | `EvidenceReasoner`、`validate_path` |
| 未知结束日不被视为无限未来 | SUPPORTED | `ValidDateRange.contains/overlaps`、`assess_edges` |
| 原包事件动作对原生候选动作的统一 Macro-F1 | INCOMPATIBLE_PROTOCOL | 两套标签与粒度不同，尚无审核侧标注 |
| S3 自动纠错、S5 旬约束推理、S7 假设失效 | NOT_SUPPORTED | 见下述扩展设计 |
| 无标签自然语言问题到查询的通用解析 | NOT_SUPPORTED | P4 输入为结构化 PathQuery，无此解析器 |

### 代表性开发样例与待审事项

- TM-S1-001：E2 一次消息既新增 Go 又重复 Python，事件单一 ADD 不代表两条候选都应 ADD；项目的两条边来自同一事件，**事件证据 F1 不能证明 2 跳链充分**。
- TM-S2-001：E3 的同值新日期、起点仍未知的后续查询需要结果级检查，不能扩大 MERGE 规则迎合标签。
- TM-S3-001：证书年份纠错不是事实后来发生变化；2024 既是值又被标注 YEAR，不能随意构造 2024-01-01 为精确生效日。
- TM-S4-001：查询中出现未替换的 `{pr}`；需旁路记问题缺陷，不自动读取 gold 修复实体名。
- TM-S5-001：DATE_RANGE 约束迁移时间，依赖“只变一次”的显式陈述；窗口不能填进 valid_from/valid_to 冒充完整事实区间。
- TM-S6-001：同一历史日期在迟到证据前后分别 UNKNOWN/上海，核心是认知时刻与修正能力共同成立。
- TM-S7-001：不生成单次迁移假设本身允许合格，但不能由此证明维护过依赖图或修正过推导结论。

以上只是开发代表性审查，尚未完成全量语义人工审核；自动数量/Schema/引用检查单独记录在审计报告。

<a id="protocol"></a>

## 3. 数据适配与独立评分协议

日期：2026-10-17。已确认：双轨、四类能力标记、原标签保留、不修改原时间语义、不允许 gold 构造查询。下列具体分母/适配细节为可审核的 r1 提案；已实现最小通用校验/评分接口，不声称已具备所有主实验评分器。

### 数据与任务隔离

原始 ZIP 是不可改写的来源，记录 archive SHA256、schema/manifest 和各 data/blind/eval_requests 文件哈希。对已解压副本只比较内容，不运行原包生成器或覆盖标准答案。Schema 合格不表示语义合格，特别是原 Schema 对 valid_time 和 canonical_state 的内部结构约束有限。

runner 只读取 blind，无 claim_annotations、gold_decisions、expected_state、gold_assumptions。输入按字段白名单构造，类别/模板/ID 仅用于审计与分组，不作为模型推理特征。查询生成只取 question、query_type、valid_at、known_as_of；结构化查询可从这些公开字段和已见来源做独立解析/旁路人工注释，不能读取 expected 或 gold predicate constraints。

scorer 是独立步骤，可读取 oracle；两者不共用包含 gold 的任务对象或缓存。测试集在本轮只做自动结构/完整性检查，不做语义浏览或模型调参。

### 动作和状态

| 层次 | 记录方式 | 是否可直接同分 |
| --- | --- | --- |
| 原包事件主动作 | 保留原标签及事件 ID | 只在原包协议内部使用 |
| 工程候选事实动作 | 每条候选有原生动作、来源、目标和请求 ID | 需旁路逐候选原生 gold 与审核记录 |
| 存储变化 | 记录写前/写后事实、修订、来源、失效变化 | 通过状态语义比较，不由动作名称代替 |
| 查询记忆视图 | 答案、确定性、证据、valid_at、known_as_of | 需显式答案/时间协议及等价证据集合 |

不做 CONFIRM→DISPUTE、IGNORE→RETAIN 映射。原生 Macro-F1 分母是审核过且 unit_id 唯一的候选事实单位，六类固定列示；缺失/失败为错误而非删样本；原包事件动作的六分类表不能和它合并。

实际错误覆盖率建议以“本应保留且在当前检查点可见的 gold 断言/日期片段”为分母，分子为被错误删除、失效或错误改写内容/时间的单位；不损害原始消息但损害认知视图也计错。需要审核的状态侧标注，不从预测动作推算。代理误覆盖率单列原包事件定义，二者绝不互换。

历史版本完整性：应保留且当时可见的断言修订/认知切片中，可重建且内容/状态一致的比例。来源完整性：应保留的可见来源链接中仍可追溯原文的比例。原消息保留、断言版本、来源链接是不同分母。

### 时间适配

- valid_time 是世界有效日期；工程继续使用日级闭区间。
- record_time 是获知时刻；数据 recorded_at 转为 Episode.recorded_at。实验可将确定性重放的系统写入时刻设为同一事件获知时刻并保存顺序，不能添加 1 分钟后又声称 checkpoint 时已有写入。真实 wall-clock 调用时间单独记录。
- uncertain_interval 是可能的时点/迁移窗口；不能直接变成事实有效区间。
- unknown_boundary 是未说明或未确定的起止；null 绝不自动变成无限未来。
- POINT/DATE 只有字段语义确实表示当日断言时才可适配为同日起止；YEAR 不能偷偷当作确定生效日。START_KNOWN_END_OPEN 只保留明确起点，结束未知；原句“到今天/仍然”可能提供额外观察证据，须旁路标注，不通过改 null 语义取得答案。
- DATE_RANGE 先保留原范围和含义；旬约定见扩展设计，目前不支持。若源字段经审核确为半开有效区间，单独记录已知 end-exclusive 到闭区间的转换；不对模糊窗口作该转换。

### 查询、未来信息与预算

每个查询的可见来源必须同时属于 checkpoint 事件前缀，且 recorded_at <= known_as_of；known_as_of <= checkpoint.knowledge_cutoff。双时间问题 valid_at 可以早于或晚于获知日期，不据它裁剪来源。

最小框架逐查询使用无状态的可见证据输入，校验预测引用不越界。它仅隔离问答输入，**不能证明状态型记忆修正正确**。后续状态型 runner 需顺序 ingest、持久化快照，历史查询仍传 known_at，而不能靠重新喂一份历史文本冒充记忆维护。

各基线的独立事实数量、上下文上限和输出格式一致。路径的全部中间事实进入预算；多个事实可能出自同一事件，不能把“1 个事件”当作“1 条事实”。不能因原包证据 ID 粒度较粗而放松多跳预算。B2/Ours 的共享写入轨迹必须相同，缓存键包含完整历史上下文、模型/提示/设置版本。

### 评分口径

每个查询输出 status（ok / not_supported / api_error / parse_error / system_error / protocol_error）、answer_kind、value、evidence_event_ids。只有 ok + UNKNOWN + null 表示语义拒答；其余状态不算正确 UNKNOWN。UNCERTAIN 需单独侧标注；原包只提供 UNKNOWN/INTERVAL 时，不将任意含糊文本等同于标准拒答。

- 答案正确率：所有预先确定适用查询为分母，缺失/失败为错。SET 无序去重，其他答案类型严格区分（BOOLEAN 不等于 INTEGER）；UNKNOWN 必须 null。没有预测时返回缺失数量，不假造实验分数。
- 正确拒答率：gold=UNKNOWN 的查询中 ok UNKNOWN 的比例；错误拒答率：gold 非 UNKNOWN 中 ok UNKNOWN 的比例。全 UNKNOWN 在确定题上全错。
- 回答覆盖率：适用查询中 ok 且非 UNKNOWN 的比例；另报执行成功率和能力覆盖率。NOT_SUPPORTED 不等于语义拒答。
- 证据：按查询计算事件 ID P/R/F1，并报告支持集合完整率；审核后可接受 alternative support sets。事件引用不代替事实路径的连通、时间和充分性检查。
- 当前/历史/双时间/多跳按 query_type 单列。known_as_of 越界证据为 protocol_error，不能因答案碰巧正确获分。
- 全量视图始终保留所有查询和四类能力分布；A 子集必须来自有来源哈希、审核人、理由、查询 ID 和适配版本的旁路注释。没有审核文件时 Track A 数量为未冻结，不显示主实验成绩。
- 原生动作、存储损害、版本完整性、过期事实误用和路径充分性必须有对应状态/事实级标签，未提供时标记未计算（null/NOT_AVAILABLE），不能用事件 F1 填充这些指标。

### 性能与费用

记录 Qwen/BGE 每次真实尝试、任务、输入数量、usage、延迟、错误类别、缓存命中、重试；Embedding usage 当前适配器未透出，后续仅增加观测接口，不改返回向量或业务语义。缺失 usage/cost 用 null，不按字符伪造 token。

预跑仅 5–10 个 dev 场景，按 S1–S7/请求类型与缓存共享分层估算全量调用，不只按成功调用外推。价格需有当时实际账单或显式价格配置/日期；费用未知时只报告调用和 token 估算。validation/test 付费调用在预算确认前禁止，离线 Schema/评分检查不受此限制。

<a id="extensions"></a>

## 4. 最小研究扩展设计（未实施）

本节提出后续方案；不授权或实施 P0–P4 核心语义变更。扩展应显式启用、版本化，并先通过设计讨论。

### S3：明确历史纠错

最小能力：将新证据指向被纠正的旧断言，追加新的纠错断言与裁定；保留原始观察、旧认知和纠错理由。区分“过去说错了”和“后来状态变了”，不使用 SUPERSEDE 的新起点减一天来处理纠错。

建议模块：

- `contracts`：增加 correction/disposition 契约，字段涵盖目标断言、纠错来源、替代内容、获知时刻、待确认/已裁定状态；不直接放宽 MemoryFact 的可修改字段。
- `memory`：独立、更保守的纠错策略，仅在目标唯一、来源明确、纠正内容清楚时提出裁定；歧义继续 CONFIRM。用户确认纠错是否可自动接受后再实施。
- `storage`：追加纠错关系和新断言，不改旧行；若需新表，显式 schema 迁移，旧库备份和只读兼容测试。
- `graph/reasoning`：按 known_at 应用纠错裁定，重新投影事实；旧时间片仍可看到当时错误认知，关系不得冒充普通状态演化。

对 P4 的影响：默认关闭时保持现有行为；启用后当前投影和历史视图的事实选择会改变，必须重新验收历史源链、审计和路径充分性。YEAR 值与事件日期的类型化适配须独立处理。

### S5：模糊时间约束

最小能力：新增 `TransitionConstraint` 或类似旁路契约，单独保存迁移时点的 earliest/latest、precision、原文、来源与 recorded_at。不能把该窗口当作事实连续成立区间。

数据集约定建议只在显式实验配置中使用：上旬 1–10 日、中旬 11–20 日、下旬 21 日至月末，均为可能迁移日期的闭窗口；该约定待确认后实现，不推广为自然语言普遍规则。

建议模块：`temporal` 增加可配置的旬解析和约束求交；`contracts/extraction` 保存范围类型；`memory/storage` 追加范围修订；`reasoning` 在有明确唯一迁移条件时判定窗口前/内/后。窗口为空或约束冲突须保留争议，不强行选日期。

对 P4 的影响：既有 ValidDateRange、空边界与路径交集判断保持不变；新约束推理用独立接口，不将范围下界或上界写回旧事实精确起点。未经设计确认不自动修订旧事实。

### S7：假设、结论与依赖失效

最小能力：区分 Evidence（原始消息）、Assertion（已声明事实）、Hypothesis（候选解释）、Derivation（有规则/前提的结论）。保存每个推导的支持事实/假设、规则版本与认知时刻；新证据反驳时追加失效事件，沿显式依赖更新结论。

建议模块：`contracts` 新建假设/推导/依赖/失效事件；`storage` 追加存储；`memory` 维护直接依赖；`graph` 分开事实边与依赖边；`reasoning` 检查前提在该 known_at 是否仍有效。首版只处理无环有限依赖，不做通用真值维护系统。

对 P4 的影响：推导边不能混入当前只遍历事实边的算法，默认路径规则不变；若扩展允许推导边，必须显式配置、展示规则及全部前提，并重新验收证据预算、时间合法性及充分性。

S7 中即使不生成“单次切换”假设，也不能从点观察猜测完整时间线。事件重建/计数是另一子任务，需结构化迁移事件，而不是把 dict 简单转成字符串供原 MemoryFact 使用。

### S6 与上述扩展的关系

已支持 known_at 不代表已支持迟到证据修正。S6 的最小补充需要追加迁移约束/更正关系，重建历史区间，并保留每次修正前后的认知切片。可复用 S3/S5 的新契约，但不得放宽当前 `append_revision` 直接允许改起点；此路径也须先确认设计。

<a id="research"></a>

## 5. 研究价值与结论边界

| 假设 | 当前可做的实验 | 不能据此推出的结论 |
| --- | --- | --- |
| 时间版本化降低失效记忆误用 | A 中已审核的明确演化/历史场景，B0 与 B2 比较答案和实际状态 | Append-only 本身通常不覆盖，错误覆盖可能存在地板效应；不能强行宣称该指标必改善 |
| 图谱改善关联证据召回 | B2 与 Ours 共享写入，对等事实/上下文预算，比较证据完整性与多跳查询 | 相同更新动作不是图谱收益；词面精确链接不证明通用语义推理 |
| 时间过滤减少不相容证据链 | Ours 与仅关闭路径时间检查的消融，gold 判定规则保持相同 | 不支持“删除时间字段后算法仍相同”或跨时期因果结论 |
| 保守拒绝减少危险写入 | 原有冲突/未知日期任务，分别统计错误确定回答及错误拒答 | 全部 UNKNOWN/CONFIRM 不算总体优秀，必须报告覆盖率与确定题正确率 |
| S3 纠错后恢复正确历史视图 | 当前仅能测拒绝危险更正、来源保留 | 需纠错关系/版本设计后才能检验成功修正及其对下游影响 |
| S5 窗口收缩改善不确定时间推断 | 当前仅能测不伪造精确日期 | 需区分约束和有效区间后实现范围推理，再检验窗口内外答案 |
| S7 依赖维护防止过期结论继续使用 | 当前可测不提升未经证实假设 | 需独立假设/结论及依赖失效后，才能检验传播正确性、充分性和代价 |

这些是可证伪的假设，不是本轮已取得的效果。程序合成、未独立审定的诊断集不能单独支撑真实世界泛化或优于其他成熟系统的结论。

<a id="plan"></a>

## 6. 实施计划与预算控制

### 基线与消融


| 方案 | 记忆维护 | 证据检索 | 主要用途 |
| --- | --- | --- | --- |
| B0 | 仅追加 | Embedding | 简单记忆基线 |
| B2 | 时间感知版本化 | 属性/Embedding，无图路径扩展 | 检验版本与时间机制 |
| Ours | 与 B2 相同 | 时间约束图路径 | 检验图谱带来的证据收益 |
| Ours 去路径时间检查 | 写入策略保持相同 | 仅关闭检索/路径时间约束 | 观察过期/不相容证据混入情况 |

B2 与 Ours 共用更新链路，更新动作结果应相同；图谱贡献主要在证据检索和关联查询。消融仍按完整 gold 时间规则评分，不把取消约束后的结果重新定义成正确。

各方案共享基础模型、抽取提示、生成参数、输入可见时刻和同样的独立事实/上下文预算；图遍历中间事实也计入预算。相同输入的模型调用可缓存，缓存键包含完整请求、模型、提示词和设置，不能复用不同历史状态的分析。更新动作 Macro-F1 只在动作语义及评分单位一致的实验中计算。


### 两层评估


1. **结构化输入评估**：使用经审核的事实、时间和来源，定位写入、历史状态与图路径错误，不混入抽取误差。该条件须在报告标记为人工结构化/Oracle 输入。
2. **真实模型链路评估**：输入无标签原始对话，沿用已验证的 Qwen/BGE 服务配置，独立报告抽取、关系分析、更新及查询错误。模型输入不可包含 gold 字段。

查询先按现有结构化接口评测，注明问题是否已预先解析。自然语言解析/自由答案生成若纳入，需另行冻结接口、提示词与评分规范。


### 首轮已完成的工作


1. 输出 [能力矩阵与研究价值](PHASE5.md#capabilities)、[独立适配/评分协议](PHASE5.md#protocol)、[S3/S5/S7 最小扩展设计](PHASE5.md#extensions)。
2. 校验原 ZIP 哈希、manifest、Schema、数量、场景/模板划分、引用和时间边界，以及 blind/eval_requests 是否与允许输入一致；不重写源数据。
3. 实现无 gold 查询输入、防未来来源校验、最小预测/评分接口及突变测试；不修改原记忆策略或 P4 图路径规则。
4. 输出机器审计和逐类诊断，保留全量 S1–S7。Track A 的逐单位适配尚需人工审核，不能凭类别名称自动批准。

### 后续关卡

| 关卡 | Track A 主实验 | Track B 全量诊断 | 验收与停止条件 |
| --- | --- | --- | --- |
| P5.1 数据/协议审核 | 逐单位审核兼容范围、原生动作侧标签、无 gold 结构化查询 | 所有 S1–S7 保留四类支持标记及原因 | 原数据哈希固定，未来泄漏测试通过，协议/标注争议可追溯 |
| P5.2 离线实现 | B0/B2/Ours；Ours 去路径时间检查的消融 | 未支持项产生明确诊断，不冒充 UNKNOWN | 同模型/可见时刻/事实预算；B2/Ours 写入完全相同，P4 回归通过 |
| P5.3 dev 预跑 | 已授权 5–10 个代表性 dev 场景，先覆盖风险类型 | 对不支持/协议冲突明确报告，不强行执行 | 记录实际调用、usage、延迟、失败及估算；全量预算未批准则停止付费扩展 |
| P5.4 正式评测 | 冻结后 validation 选配置，再固定 test 终测 | 同时报告全量覆盖分布与缺失能力 | 需正式预算与独立审核安排；测试集不选策略，缺失/失败保留分母 |
| P5.5 报告 | 结果、配对差异、场景级区间、误差及成本 | S3/S5/S6/S7 研究缺口和扩展影响 | 无效果提升也如实交付，不将规则重放当模型实验 |

### 预算控制

本轮只实施离线最小框架，真实 API 调用数应为 0。后续预跑上限为 10 个 dev 场景，不读取 test gold；运行前保存模型 ID、配置与调用/重试限制。正式 validation/test 付费入口必须要求已确认的预算配置；本轮不提供绕过该限制的 live CLI。

实际价格或账单未知时不报告金额。缓存、共享抽取和基线特有调用分开估算。没有完成任何一种真实基线时，不将其记为已有实验结果。

### 暂不实施的语义变更

S3 纠错、S5 旬范围与约束修订、S6 历史重建、S7 假设/结论依赖见扩展设计，均需先讨论；不因数据 gold 要求而放宽自动 MERGE、SUPERSEDE 或修改 MemoryFact 原记录。

### 统计报告

关键比较按场景配对汇总；Bootstrap 区间按场景重采样，不把同一对话多题当作独立样本。具体采样参数在正式运行前审核冻结。

<a id="audit"></a>

## 7. 首轮审计与验证记录

日期：2026-10-17。本轮范围为 A–D 分析、独立数据校验、防未来信息泄漏测试和最小离线框架；不是完整 P5 或真实模型实验。

### 原数据保护与实际校验

原包：`data/TemporalMemory-Eval-v0.1.0.zip`。

```text
SHA256 09bcdb380315288bc4f77a8eaa87c8834aa9db838916773bb5385d6accc3c369
```

原 ZIP 未改写；现有解压目录只读比较，21 个成员的内容与 ZIP 一致。ZIP 及所有成员 SHA256 固定在 [source_lock.json](../experiments/data/source_lock.json)。未执行数据包生成/导出脚本，未修改原标准答案。测试中的损坏副本只生成在 pytest 临时目录。

独立 `scripts/audit_phase5.py` 校验结果：通过，无结构错误。

| 划分 | 场景 | 事件 | 检查点 | 查询 |
| --- | ---: | ---: | ---: | ---: |
| dev | 56 | 224 | 224 | 304 |
| validation | 28 | 112 | 112 | 152 |
| test | 56 | 224 | 224 | 304 |
| 总计 | 140 | 560 | 560 | 760 |

每类 S1–S7 各 20 个场景；35 个模板家族按划分隔离；场景/事件/断言/检查点/查询 ID、人物/项目 ID 隔离及 manifest 哈希通过。JSON Schema 使用 Draft 2020-12，独立强制带时区的时间格式，不依赖可选 RFC3339 检查包是否安装。

另验证：事件顺序、claim 来源、决策目标到达时序、检查点前缀、known_as_of 上界、gold 证据引用时刻、日期/答案基本类型、假设依赖可见性。blind 必须等于无 gold 字段投影，eval_requests 必须精确等于前缀与获知时刻共同裁剪的输入。

### 需保留的警告

- 20 条问题含未替换的占位符，开发代表例为 TM-S4-001 的 `{pr}`。未自动改题、补实体或改 gold；应旁路记录问题缺陷。
- **3 种事件原文、39 种问题原文在不同划分中完全重复**（统计唯一文本种类，不是重复行数）。模板家族无交集不意味着自然语言或任务逻辑独立；不能因此声称消除了模板泄漏风险。
- 原 Schema 对 valid_time、canonical_state 等内部结构较宽松；本次补充了日期类型和引用检查，但没有完成全量事实级语义审定。
- 本次仅人工查看开发代表性样例。validation/test 标准答案仅由自动校验器检查结构和引用，未用于人工调参或生成模型输入。

### 最小框架已实现的边界

- `evaluation/inputs.py`：只接受字段白名单，拒绝混入 gold；先限制 checkpoint 事件前缀，再按 known_as_of 裁剪。模型仅收到问题与可见原文，来源 ID 转成不暴露 S 类别的 opaque handle。
- `evaluation/runner.py`：适配器只收到 `ModelQuery`，不传数据集/答案对象；执行状态与语义 UNKNOWN 分离，引用越界为 protocol_error，异常正文不进入报告。
- `evaluation/scoring.py`：评分进程独立读 oracle，保持全量分母；答案、拒答、事件级证据及调用观测分开。UNKNOWN 不等于 API/解析/系统失败；全 UNKNOWN 在可回答题上判错。
- 源锁与旁路审核草案：[dev_review_draft.json](../experiments/annotations/dev_review_draft.json) 仅有工程兼容性 triage，不是独立 gold，也未批准任何 Track A 单位。全量能力类型分布保留；未完成逐项审核时不制造确定的支持覆盖率点估计。
- 未实现的原生动作 gold、实际状态损害、历史/来源完整性、过期事实误用和路径充分性评分均显式列在 `uncomputed_metrics`，不以事件引用 F1 代替。

### 实际运行与测试

1. 首轮开始时既有基线为 155 passed。迁移旧环境失效后建立 Python 3.12.13 环境，现已统一使用 `.venv` 及 dev/graph/eval 依赖；环境迁移历史见 DEVLOG。
2. 完整 pytest：**195 passed**，其中新增 40 项评测测试。覆盖未来证据、错误目标、相同获知时刻的事件前缀、gold 注入、源锁/Schema/划分、类型错误、缺失分母、全部 UNKNOWN、防伪证据、调用去重、只读 runner 输入和旧 known_at 行为。
3. P4 回放：`scripts/verify_phase4.py --output runs/phase5/p4-regression` 的 10 项检查通过，未改动 P4 业务模块。
4. 离线 plumbing probe：按 S1–S7 各取 1 个 dev 场景，共 7 场景、38 查询。当前未接通任何模型/基线适配器，全部明确 NOT_SUPPORTED；这只是框架检查，不能当作算法准确率。
5. probe 的评分保留 dev 全部 304 个查询：38 个 not_supported、266 个 missing，Track A 尚未批准，正式主实验指标为空。显示这些结果是为了验证不静默删样本，不代表真实系统全量性能。

运行产物在 `runs/phase5/`，由 Git 忽略；本轮真实 API 调用数为 **0**。目前没有基线质量、图谱提升或真实 API 成本结论。

<a id="usage"></a>

## 8. 环境、命令与交付文件

### 安装与测试

项目要求 Python >=3.11，本机统一使用 `.venv`。首次创建环境时执行：

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv/Scripts/python.exe -e ".[dev,graph,eval]"
.\.venv\Scripts\python -m pytest -q
```

已有环境时直接使用其解释器，不重复创建。也可使用标准库 venv 和 `python -m pip install -e ".[dev,graph,eval]"` 完成等价安装。

### 离线审计与框架检查

```powershell
.\.venv\Scripts\python scripts/audit_phase5.py `
  --extracted-root data/TemporalMemory-Eval-v0.1.0/TemporalMemory-Eval
.\.venv\Scripts\python scripts/evaluate_phase5.py inputs --output runs/phase5/inputs.json
.\.venv\Scripts\python scripts/evaluate_phase5.py probe --limit-scenarios 7 --output runs/phase5/probe.json
.\.venv\Scripts\python scripts/evaluate_phase5.py score `
  --predictions runs/phase5/probe.jsonl --output runs/phase5/probe-diagnostic.json
```

`inputs` 仅读取 blind，导出独立 model_input 和 citation_map；模型只使用 model_input。`probe` 限定 dev，无模型适配器，不是基线实验。`score` 是独立读取 oracle 的评分步骤，保留同划分缺失单位的分母。当前 CLI 无正式付费批量入口。

### 文件职责

| 文件/目录 | 职责 |
| --- | --- |
| `src/temporal_memory/evaluation/` | 独立审计、无 gold 输入、adapter 接口与结果级评分 |
| `scripts/audit_phase5.py` | 原 ZIP、Schema、manifest、引用及输入完整性校验 |
| `scripts/evaluate_phase5.py` | 离线 inputs/probe/score 命令 |
| [source_lock.json](../experiments/data/source_lock.json) | 原 ZIP 及全部成员的固定哈希 |
| [dev_review_draft.json](../experiments/annotations/dev_review_draft.json) | 工程兼容性 triage，非独立 gold，未批准 Track A |
| `runs/phase5/` | 实际机器报告和临时预测，Git 忽略 |

原生动作、状态损害、版本/来源完整性及路径充分性评分器没有对应标签或实现时，必须标为未计算。不能将事件证据 F1 当作事实链充分性。
