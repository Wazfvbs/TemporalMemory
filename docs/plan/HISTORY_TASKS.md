# 历史实现与既有实验任务索引

核对日期：2026-11-23。范围为 `temporal_memory`、其内部 `core`/`/api/v2` 候选、旧在线链和已有前端/实验资产；独立包 `temporal_memory_next` 的后续工作另列。

这里的 `[x]` 表示标题所限定的交付已经发生，例如“完成一次诊断并保存失败”不表示模型业务全部通过。旧实现冻结后，尚未完成的研究或验收要求保留为 `[ ]`，不自动安排在旧包继续开发；`[!]` 仅用于明确被预算或前置验收阻塞的项目。没有任务因本次整理被重新执行。每组出处及可复核结果见 [历史证据索引](HISTORY_EVIDENCE.md)。

## Phase 0 独立工程初始化

component: legacy-core
- [x] 检查需求并创建独立可安装的 src/temporal_memory 包 {#hist-p0-package}
  from: roadmap
  increment: Phase 0
- [x] 配置 pyproject、gitignore、pytest 与无 GPU 的安装冒烟检查 {#hist-p0-toolchain}
  from: roadmap
  increment: Phase 0

component: delivery-docs
- [x] 建立 PROJECT、ARCHITECTURE、DECISIONS、DEVLOG 与 TASKS 的职责 {#hist-p0-documents}
  from: roadmap
  increment: Phase 0
- [x] 记录抽取、时间误覆盖、候选遗漏、图证据和实验泄漏的优先风险 {#hist-p0-risks}
  from: roadmap
  increment: Phase 0

## Phase 1 数据与时间契约

component: legacy-core
- [x] 定义 Episode、MemoryFact、TemporalEdge、UpdateEvent 与 Decision 契约 {#hist-p1-contracts}
  from: roadmap
  increment: Phase 1
- [x] 确认日期闭区间、未知结束日与 recorded_at 相对日期参照 {#hist-p1-time-policy}
  from: roadmap
  increment: Phase 1
- [x] 实现明确日期和有限相对日期解析并保留原始表达 {#hist-p1-date-parser}
  from: roadmap
  increment: Phase 1
- [x] 验证无效输出、时区、边界和记录时间不替代未知有效时间 {#hist-p1-invariants}
  from: roadmap
  increment: Phase 1

## Phase 2 受控更新与版本存储

component: legacy-core
- [x] 确认六动作、单多值约束、计划取消和保守确认边界 {#hist-p2-policy}
  from: roadmap
  increment: Phase 2
- [x] 实现属性过滤与可替换 Mock 候选召回接口 {#hist-p2-candidates}
  from: roadmap
  increment: Phase 2
- [x] 实现 SQLite 事务、幂等请求、来源、事实修订和更新事件 {#hist-p2-storage}
  from: roadmap
  increment: Phase 2
- [x] 实现当前头版本、指定日期、历史获知截止和待确认读取 {#hist-p2-views}
  from: roadmap
  increment: Phase 2
- [x] 离线覆盖 ADD、MERGE、SUPERSEDE、COEXIST、CONFIRM 与 IGNORE {#hist-p2-regression}
  from: roadmap
  increment: Phase 2

## Phase 3 模型与检索接入

component: legacy-models
- [x] 建立 HTTP、Mock 与已有本地目录的可替换模型适配器 {#hist-p3-adapters}
  from: roadmap
  increment: Phase 3
- [x] 通过已有服务验证 Qwen3.5-35B-A3B 与 BGE-M3 中文提取和检索 {#hist-p3-live-services}
  from: roadmap
  increment: Phase 3
- [x] 记录模型配置、提示词版本、未知 revision、拒绝与重试 {#hist-p3-model-audit}
  from: roadmap
  increment: Phase 3
- [x] 形成事务外 prepare 与事务内 apply 的消息批量原子写入链 {#hist-p3-pipeline}
  from: roadmap
  increment: Phase 3
- [x] 保存小规模开发 Recall@3 与真实 ADD 到 SUPERSEDE 验证 {#hist-p3-retrieval-diagnostic}
  from: roadmap
  increment: Phase 3
- [ ] 若启用本地 GPU 适配器则另行验证推理和显存，不沿用 HTTP 成绩 {#hist-p3-local-runtime}
  from: backlog
  increment: 可选部署验证

## Phase 4 有来源的时序图谱

component: legacy-graph
- [x] 确认精确实体、显式别名、三态资格与最多两跳证据路径 {#hist-p4-policy}
  from: roadmap
  increment: Phase 4
- [x] 从 SQLite 一致快照重建 NetworkX 多重有向图及独立替代审计 {#hist-p4-projection}
  from: roadmap
  increment: Phase 4
- [x] 支持当前、日期和 known_at 图快照及保留方向的逆向遍历 {#hist-p4-time-paths}
  from: roadmap
  increment: Phase 4
- [x] 校验路径来源、日期相容性、条件与搜索截断 {#hist-p4-path-validation}
  from: roadmap
  increment: Phase 4
- [x] 生成离线 PyVis HTML、证据 JSON 与已有库只读导出入口 {#hist-p4-export}
  from: roadmap
  increment: Phase 4
- [x] 记录用户于 2026-10-17 的 P4 验收与当时自动浏览器限制 {#hist-p4-acceptance}
  from: roadmap
  increment: Phase 4

## P5 数据审计与双轨协议

component: acceptance-data
- [x] 保留原 ZIP、成员 SHA256、Schema、数量和场景划分审计 {#hist-p5-dataset-audit}
  from: roadmap
  increment: P5 首轮审计
- [x] 建立 S1至S7 的能力矩阵并区分四类支持状态 {#hist-p5-capability-matrix}
  from: roadmap
  increment: P5 首轮审计
- [x] 分开源对话、查询输入、旁路标注与 gold，验证来源时序 {#hist-p5-input-isolation}
  from: roadmap
  increment: P5 首轮审计
- [x] 建立 38 查询、29 候选动作及14状态单位的开发侧记录 {#hist-p5-dev-sidecars}
  from: roadmap
  increment: P5.1

component: legacy-evaluation
- [x] 实现最小离线 runner、scorer 和无未来信息泄漏检查 {#hist-p5-minimum-runner}
  from: roadmap
  increment: P5 首轮审计
- [x] 区分事件操作、候选操作、存储变化与最终记忆视图 {#hist-p5-action-units}
  from: roadmap
  increment: P5.1
- [x] 实现不使用 gold 的有限查询适配和独立持久化证据审计 {#hist-p5-query-adapter}
  from: roadmap
  increment: P5.1
- [x] 实现 B0、B2、Ours 与关闭图路径时间检查的对照执行器 {#hist-p5-baselines}
  from: roadmap
  increment: P5.2
- [x] 统一基础模型、可见时刻和事实预算，中间边同样计入 {#hist-p5-fairness}
  from: roadmap
  increment: P5.2
- [x] 完成七场景真实开发预跑并保留全部失败、Token 和未知费用 {#hist-p5-dev-pilot}
  from: roadmap
  increment: P5.3
- [ ] 独立审核 V3 新证据组与状态片段，不把 AI 初审等同盲审 {#hist-p5-independent-review}
  from: roadmap
  increment: 正式评测前置
- [ ] 建立原生动作可比较标注与分母后计算 Macro-F1 {#hist-p5-native-action-score}
  from: roadmap
  increment: 正式评测前置
- [ ] 完成实际误覆盖、版本完整性、来源完整性与状态指标验收 {#hist-p5-state-metrics}
  from: roadmap
  increment: 正式评测前置
- [ ] 同时报告兼容子集表现和全量能力覆盖，含拒答与未执行项 {#hist-p5-full-coverage-report}
  from: roadmap
  increment: 正式评测
- [!] 确认正式 API 预算和独立标注安排后执行 validation/test {#hist-p5-formal-batch}
  from: roadmap
  increment: 正式评测
  blocked-by: 正式付费批量上限和独立审核尚未确认；既有开发预跑授权不能续用。
- [ ] 可选增加 B1 模型直接覆盖和 B3 静态图谱对照 {#hist-p5-optional-baselines}
  from: backlog
  increment: 可选对照扩展

## P5 审查工作台与批准范围

component: ui-workbench
- [x] 建立只读事件、快照、四方案答案、证据图和调用审查页面 {#hist-review-workbench}
  from: roadmap
  increment: P5 审查
- [x] 交付81单位AI初审与可修改、导入导出的网页审批表 {#hist-review-ai-report}
  from: roadmap
  increment: P5 审查
- [x] 交付断网双击可用的 HTML 与 ZIP 最小评审包 {#hist-review-offline-package}
  from: roadmap
  increment: P5 审查
- [x] 保留 AI 原稿、用户结论、自动草稿和审批笔记的独立来源 {#hist-review-provenance}
  from: roadmap
  increment: P5 审查

component: acceptance-data
- [x] 保存用户采纳的33通过、32修订、16暂缓及版本化裁定 {#hist-review-ratification}
  from: roadmap
  increment: P5 审查
- [x] 核对19个批准开发查询的ID、协议版本与有限评价范围 {#hist-review-nineteen}
  from: roadmap
  increment: P5 审查

component: legacy-evaluation
- [x] 对四次保存预测做限定范围离线复评，保留旧分母与成绩 {#hist-review-rescoring}
  from: roadmap
  increment: P5 审查

## P5 V3 可靠评分与第一轮最小修复

component: legacy-evaluation
- [x] 独立比较模态和年份，不修改模型原预测来适配 gold {#hist-v3-modality-scoring}
  from: roadmap
  increment: P5 协议阶段 A
- [x] 固定候选集合及动作评价单位，保持 ADD 与 COEXIST 区别 {#hist-v3-operation-scoring}
  from: roadmap
  increment: P5 协议阶段 A
- [x] 状态匹配纳入 modality、三态 condition、时间与来源 {#hist-v3-state-scoring}
  from: roadmap
  increment: P5 协议阶段 A
- [x] 支持替代充分证据组并约束共同充分性和 known_as_of {#hist-v3-evidence-scoring}
  from: roadmap
  increment: P5 协议阶段 A
- [x] 先跑54项人工和Mock正反例，再重放四次原模型输出 {#hist-v3-offline-regression}
  from: roadmap
  increment: P5 协议阶段 B

component: legacy-models
- [x] 定位S1关系到动作、S2事实计划混淆和S6 UNKNOWN来源缺口 {#hist-c-error-tracing}
  from: roadmap
  increment: P5 修复阶段 C
- [x] 最小调整抽取关系Prompt与受限模态校验并保留来源要求 {#hist-c-prompt-repair}
  from: roadmap
  increment: P5 修复阶段 C
- [x] 截断不按同预算重复请求，并分开记录传输和解析错误 {#hist-c-response-stability}
  from: roadmap
  increment: P5 修复阶段 C

component: legacy-evaluation
- [x] 为 UNKNOWN保留可见证据与信息缺口并完成341项历史离线验收 {#hist-c-offline-validation}
  from: roadmap
  increment: P5 修复阶段 C
- [x] 完成44请求三场景真实回归并记录 B0 7/11 与其余5/11 {#hist-c-live-regression}
  from: roadmap
  increment: P5 修复阶段 C
- [x] 交付 S1全字段和门槛、S2请求原文及S6留存设计的审查材料 {#hist-c-field-review}
  from: roadmap
  increment: P5 修复阶段 C

## 原始断言留存 v2 与 v3

component: legacy-core
- [x] assertion-v2 原文先留存，断言、失败响应和不确定性独立保存 {#hist-assertion-v2-retention}
  from: roadmap
  increment: 断言 v2
- [x] assertion-v2 分开语义关系和多值兼容判断 {#hist-assertion-v2-compatibility}
  from: roadmap
  increment: 断言 v2
- [x] assertion-v2 分离当前自述与有界单迁移历史推导 {#hist-assertion-v2-history}
  from: roadmap
  increment: 断言 v2
- [x] assertion-v3 隔离基础严格校验与可选迁移字段，保留局部成功 {#hist-assertion-v3-validation}
  from: roadmap
  increment: 断言 v3
- [x] assertion-v3 修正 retain=false误丢弃及实体ID原文解析 {#hist-assertion-v3-retain}
  from: roadmap
  increment: 断言 v3
- [x] assertion-v3 区分事件日期、当前观察和迁移约束 {#hist-assertion-v3-time}
  from: roadmap
  increment: 断言 v3

component: legacy-evaluation
- [x] 保留断言v2的405项离线验收与37请求真实部分成功报告 {#hist-assertion-v2-validation}
  from: roadmap
  increment: 断言 v2
- [x] 重放16份旧响应完成断言v3分层验证，不覆盖旧预测 {#hist-assertion-v3-replay}
  from: roadmap
  increment: 断言 v3
- [x] 保存51请求真实结果和B0 7/11、版本化9/11及图路径0的边界 {#hist-assertion-v3-live}
  from: roadmap
  increment: 断言 v3

## 共享时间语义三阶段

component: legacy-core
- [x] 建立无存储依赖的共享时间判定与版本化时间注释 {#hist-time-shared-kernel}
  from: roadmap
  increment: 时间阶段一
- [x] 旁路重放现有断言，分离观察时间与真实有效时间 {#hist-time-sidecar-replay}
  from: roadmap
  increment: 时间阶段一
- [x] 将共享裁定接入主状态视图，保存独立状态裁定及证据 {#hist-time-state-integration}
  from: roadmap
  increment: 时间阶段二
- [x] 回归迟到证据、历史认知切片与旧观察退出最新资格 {#hist-time-state-regression}
  from: roadmap
  increment: 时间阶段二

component: legacy-graph
- [x] 建立state-graph-v1入口复用状态裁定，保留旧P4入口 {#hist-time-graph-integration}
  from: roadmap
  increment: 时间阶段三
- [x] 校验图边资格、两边相容性与3事实3断言8000字符预算 {#hist-time-graph-budget}
  from: roadmap
  increment: 时间阶段三
- [x] 保存图快照与9查询7探针对照，不重写既有实验成绩 {#hist-time-graph-replay}
  from: roadmap
  increment: 时间阶段三

## 工作台回放与在线接口

component: ui-workbench
- [x] 实现浅色React工作台和可展开的真实写入查询回放 {#hist-ui-replay-flow}
  from: roadmap
  increment: 工作台第二批
- [x] 联动运行、事件、获知截止、冻结图谱、证据和四方案审查 {#hist-ui-replay-review}
  from: roadmap
  increment: 工作台第二批
- [x] 完成605项历史回归和21项浏览器回放验收，缺少耗时标未记录 {#hist-ui-replay-validation}
  from: roadmap
  increment: 工作台第二批
- [x] 按前端设计实现Light Narrative Canvas纯模拟界面和三种画布 {#hist-ui-narrative-canvas}
  from: roadmap
  increment: 前端模拟
- [x] 调整中央画布比例并减少Timeline遮挡元素 {#hist-ui-canvas-proportions}
  from: roadmap
  increment: 前端模拟

component: legacy-online
- [x] 补齐online-v1会话、消息、草稿、查询、记忆和图谱接口 {#hist-online-api}
  from: roadmap
  increment: 工作台第三批
- [x] 持久化运行事件并按序号恢复SSE，提交后才报告成功 {#hist-online-events}
  from: roadmap
  increment: 工作台第三批
- [x] 实现同键重试、部分失败、调用上限与显式真实模型开关 {#hist-online-controls}
  from: roadmap
  increment: 工作台第三批

component: ui-workbench
- [x] 接入真实数据与SSE，恢复丢失POST响应并核对历史截止 {#hist-ui-online-binding}
  from: roadmap
  increment: 工作台第三批
- [x] 完成23项在线Mock与30项模拟浏览器检查并保留结果 {#hist-ui-online-validation}
  from: roadmap
  increment: 工作台第三批
- [x] 提供原模拟数据、S1至S7手动对话、真实自由输入三模式 {#hist-ui-three-modes}
  from: roadmap
  increment: 三模式入口
- [x] 对齐真实链路可读断言、原文、阶段产物、动作统计与结果定位 {#hist-ui-readable-flow}
  from: roadmap
  increment: 展示优化
- [x] 汇总真实MERGE来源，区分普通记忆保存与严格日期资格 {#hist-ui-memory-view}
  from: roadmap
  increment: S1 S3 S4反馈
- [ ] 对三模式及后续真实展示逐项做最终用户验收 {#hist-ui-live-experience-review}
  from: backlog
  increment: 冻结旧线待查收
  原有Mock或早期构建验收不能自动覆盖后续真实模型与所有界面改动。

## 旧包内部 core 与 api/v2 重构候选

component: legacy-core
- [x] 冻结旧源码、未提交改动、数据库和运行证据并生成哈希凭据 {#hist-core-freeze-snapshot}
  from: roadmap
  increment: 旧core批次一
- [x] 建立domain/application/ports契约及模型嵌入存储事件四接口 {#hist-core-contracts}
  from: roadmap
  increment: 旧core批次一
- [x] 实现开放抽取、实体归一、来源聚合、受控纠错和时间规则 {#hist-core-write}
  from: roadmap
  increment: 旧core批次二
- [x] 实现确定性查询草稿、快照状态、两跳路径和证据约束回答 {#hist-core-query}
  from: roadmap
  increment: 旧core批次三
- [x] 保留24到64项核心离线批次验收，明确未验证真实模型质量 {#hist-core-offline-validation}
  from: roadmap
  increment: 旧core批次一至三

component: legacy-online
- [x] 增加独立api/v2会话目录、显式Mock断言和持久事件恢复 {#hist-core-v2-api}
  from: roadmap
  increment: 旧core批次四
- [x] 添加apiV2前端传输适配并保持旧页面默认协议与样式 {#hist-core-v2-ui-adapter}
  from: roadmap
  increment: 旧core批次四
- [x] 保存67项相关及672项历史全量验收，不宣称主入口已切换 {#hist-core-v2-validation}
  from: roadmap
  increment: 旧core批次四

component: legacy-evaluation
- [x] 冻结19题Graphiti共同任务、同配置约束和离线评分骨架 {#hist-graphiti-protocol}
  from: roadmap
  increment: 旧core批次五
- [x] 探测并记录Graphiti尚未安装固定，不生成对照胜负成绩 {#hist-graphiti-probe}
  from: roadmap
  increment: 旧core批次五
- [ ] 固定Graphiti版本、实现受限适配并确认公平任务及预算 {#hist-graphiti-adapter}
  from: roadmap
  increment: 后续共同任务
- [!] 通过前置审核后运行同模型同证据预算的真实Graphiti对照 {#hist-graphiti-live-comparison}
  from: roadmap
  increment: 后续共同任务
  blocked-by: Graphiti版本和适配器、共同任务适用范围及新的真实API预算尚未完成确认。

## 开放词表与实时输入

component: legacy-models
- [x] 将likes和eats等通用关系与对象类型、更新基数分开 {#hist-open-vocabulary}
  from: roadmap
  increment: 实时抽取修正
- [x] 接受有原文依据的新关系并保留表面名、关系族和限定词 {#hist-open-relations}
  from: roadmap
  increment: 实时抽取修正
- [x] 允许原文新对象、日期号表达及唯一空白差异的可追溯解析 {#hist-open-input-boundaries}
  from: roadmap
  increment: 实时抽取修正
- [x] 对虚假兼容证据保留原响应并进入不确定分析，不丢已有候选 {#hist-open-comparison-evidence}
  from: roadmap
  increment: 实时抽取修正

## 查询执行与证据回答重构

component: legacy-online
- [x] 建立query-plan-v2、evidence-bundle-v1和answer-v1统一契约 {#hist-query-contracts}
  from: roadmap
  increment: 查询服务重构
- [x] 无明确日期查询允许语义证据回答，严格历史仍保留时间限制 {#hist-query-time-qualification}
  from: roadmap
  increment: 查询资格分层
- [x] 高置信度自然问题直接执行，歧义才确认且不伪造默认谓词 {#hist-query-natural-entry}
  from: roadmap
  increment: 查询入口
- [x] R1将查询执行移入query.runtime并使用公开状态读取接口 {#hist-query-r1-boundaries}
  from: roadmap
  increment: 旧查询低耦合第一步
- [ ] 保留旧R2的HTTP DTO与查询契约分离需求，转交独立后端验收 {#hist-query-r2-carried}
  from: backlog
  increment: 旧包冻结转交
  未在旧包中完成R2；禁止把独立next实现视为旧代码已去除依赖。
- [ ] 保留旧R3图查询统一端口及入口对照需求，转交独立后端验收 {#hist-query-r3-carried}
  from: backlog
  increment: 旧包冻结转交
  旧GraphQueryPort计划不再自动在冻结包推进；当前交付以独立next任务为准。
- [x] 统一questions运行的理解、召回、状态或图路径、证据和模型回答 {#hist-query-answer-loop}
  from: roadmap
  increment: 自然语言回答闭环
- [x] 验证版本引用、来源、条件、模态、时间截止及确定性回退 {#hist-query-answer-validation}
  from: roadmap
  increment: 自然语言回答闭环
- [x] 分离小型问题意图与程序查询编译，按截止读取可见词表 {#hist-query-intent-compiler}
  from: roadmap
  increment: 查询职责第一步
- [x] 实现属性关键词及可选向量有界混合候选并保留覆盖信息 {#hist-query-hybrid-candidates}
  from: roadmap
  increment: 查询职责第二步
- [ ] 完成疑问与断言输入区分，按确认记录处理历史误写并保留修订 {#hist-query-question-write-separation}
  from: backlog
  increment: 查询职责第三步待转交
- [x] 移除模型自由拒答开关，使宽泛问题先召回后判断可回答范围 {#hist-query-open-interpretation}
  from: roadmap
  increment: 自然问题入口
- [x] 保存七题真实诊断及完整模型输出、候选选择和回答范围迭代 {#hist-query-seven-diagnostic}
  from: roadmap
  increment: 2026-10-28诊断
- [x] 区分实际证据超预算与候选截断，并选择独立充分的重复来源 {#hist-query-evidence-selection}
  from: roadmap
  increment: 充分证据选择
- [x] 完成四题真实回归，保留语言列表通过与其余partial或失败 {#hist-query-four-diagnostic}
  from: roadmap
  increment: 2026-10-30诊断
- [x] 完成八题只测不改诊断并保留25次调用及全部失败 {#hist-query-eight-diagnostic}
  from: roadmap
  increment: 2026-10-30诊断
- [x] 修正用途实体分离、唯一空白匹配、无匹配及事实计划证据范围 {#hist-query-boundary-repair}
  from: roadmap
  increment: 查询边界修复
- [x] 归档八题初测与定向复测，不把混合迭代计为单轮满分 {#hist-query-targeted-retest}
  from: roadmap
  increment: 查询边界修复
- [ ] 验收截止日纠错最终状态、完整单值输入和有界关联证据覆盖 {#hist-query-state-coverage-gap}
  from: backlog
  increment: 冻结旧线缺口转交
- [ ] 在新协议下完善完整枚举及结果分页，保留未展示项数 {#hist-query-pagination-gap}
  from: backlog
  increment: 查询覆盖后续需求
- [ ] 独立验证上游超时和新版本真实查询质量，不以UNKNOWN算成功 {#hist-query-live-quality-gap}
  from: backlog
  increment: 冻结旧线缺口转交

## 测试空间与前端展示演进

component: acceptance-data
- [x] 归档污染空间并提供复杂查询与空白插入两个独立空间 {#hist-data-two-spaces}
  from: roadmap
  increment: 查询体验数据
- [x] 建立52来源55断言52卡片的v3合成时间演化空间及30题清单 {#hist-data-v3-space}
  from: roadmap
  increment: 查询体验数据
- [x] 分散v3.1模拟获知时间到39个日期并保留原事实区间和问题 {#hist-data-v31-times}
  from: roadmap
  increment: 查询体验数据
- [x] 复制独立v3.1测试空间并保存输入失败备份和原始响应 {#hist-data-v31-copy}
  from: roadmap
  increment: 查询体验数据
- [ ] 逐题完成v3合成空间验收，不把预置断言视为真实抽取成绩 {#hist-data-v3-user-validation}
  from: backlog
  increment: 冻结旧线待查收

component: ui-workbench
- [x] 实现环绕主题分区、实体外环和分层边的图谱布局 {#hist-ui-graph-layout}
  from: roadmap
  increment: 图谱布局
- [x] 加强卡片分离，查询时突出相关卡片实体和连线 {#hist-ui-answer-focus}
  from: roadmap
  increment: 回答聚焦
- [x] 微调环绕紧凑度并保留卡片大小和防重叠约束 {#hist-ui-ring-spacing}
  from: roadmap
  increment: 图谱布局
- [x] Memory Space按话题聚簇，支持预览展开搜索和引用自动展开 {#hist-ui-topic-clusters}
  from: roadmap
  increment: 记忆空间
- [x] 淡化correction_pending旧值并准确区分待处理与已归档 {#hist-ui-correction-fade}
  from: roadmap
  increment: 记忆空间
- [x] 恢复v3.1输入故障后的读取展示，保留失败状态与原来源 {#hist-ui-v31-recovery}
  from: roadmap
  increment: 输入恢复
- [x] 将明确项目范围的Python断言归入项目簇而不新增图谱事实 {#hist-ui-project-grouping}
  from: roadmap
  increment: 记忆空间

component: legacy-core
- [ ] 完成今天搬往等已发生变化及缺少前态迁移的时间支持 {#hist-time-event-support-gap}
  from: backlog
  increment: 冻结旧线缺口转交
  哈尔滨断言可读不代表最新居住地裁定已改变；新实现需独立验证相同需求。

## 启动、文档与发行验收

component: launcher-tooling
- [x] 提供Windows启动器、三模式入口、日志和显式重建参数 {#hist-launcher-modes}
  from: roadmap
  increment: 本地展示
- [x] 恢复缺失启动脚本并保持端口检查和既有数据 {#hist-launcher-recovery}
  from: roadmap
  increment: 本地展示
- [x] 将工作虚拟环境统一为venv并保留配置示例和安装说明 {#hist-launcher-environment}
  from: roadmap
  increment: 环境整理

component: delivery-docs
- [x] 合并P5相关方案为PHASE5并同步入口、任务与决策记录 {#hist-docs-p5-consolidation}
  from: roadmap
  increment: 文档一致性
- [x] 保存已授权分批Git提交记录，不将本次计划整理视为推送授权 {#hist-docs-git-history}
  from: roadmap
  increment: 历史开发归档
- [x] 记录发行前808通过10失败以及前端构建通过的真实状态 {#hist-release-audit}
  from: roadmap
  increment: 2026-11-03发行审查
- [ ] 复核记忆视图时钟和9项旧快照指纹失败，不重写历史结果 {#hist-release-regression-gaps}
  from: backlog
  increment: 发行前置
- [ ] 完成干净环境安装、配置、模拟模式与样例启动验收 {#hist-release-clean-install}
  from: roadmap
  increment: P0 P1正式交付
- [ ] 完成至少30典型输入稳定回放及完整课程演示脚本 {#hist-release-demo-thirty}
  from: roadmap
  increment: P0正式交付
- [ ] 在审核协议与预算下完成至少120核心样例及3对照1消融 {#hist-release-study-minimum}
  from: roadmap
  increment: P1正式研究交付
- [ ] 形成正式实验图表、混淆矩阵和错误分类，分开开发诊断 {#hist-release-study-artifacts}
  from: roadmap
  increment: Phase 5正式报告
- [ ] 完成主要流程稳定性、演示录屏、讲稿和故障备份验收 {#hist-release-presentation}
  from: roadmap
  increment: Phase 6
- [!] 统一软件版本和发布说明后评估Alpha发行，不自动打tag {#hist-release-alpha}
  from: roadmap
  increment: 发行决策
  blocked-by: 全量失败及干净环境演示尚未验收；v0.2.0-alpha.1只是历史建议，未来主入口由独立后端方案决定。

## 冻结边界与旧计划处置

component: legacy-core
- [x] 将原六动作链、旧包内部core候选和独立next明确分代 {#hist-architecture-generations}
  from: roadmap
  increment: 冻结旧实现
  六动作用于历史协议；旧core并不等于temporal_memory_next。既有实验和旧库只读保留，不自动转换动作、迁移数据或重算成绩。
- [x] 以独立代码空间整体重构替代旧包逐层替换的未来主线 {#hist-architecture-freeze-decision}
  from: roadmap
  increment: 冻结旧实现
  保留旧R2/R3、旧v2切换和Gradio等早期方案的出处；前端已经采用React，未来一次性切换转由独立后端阶段验收控制。
