# 增量能力与研究候选

这些是既有文档提出、尚未排期的方向。它们不与 NEXT_TASKS 中的当前缺口、正式切换及阶段7三项替换验收重复；所有空框都只是计划，不代表本次获准实施。来源为 [PROJECT 原方案](../archive/design/PROJECT_V0_3_20261123.md) §8/§11、BACKEND_MODULE_DESIGN §9、PHASE5 §4；下文 PROJECT 章节号均指该原方案。

component: r-retrieval

- [ ] 在独立链中评估词面与向量混合召回或重排序 {#road-hybrid-retrieval}
  from: backlog
  increment: 局部增量候选
  tech: Embedding、重排序
  验收：保持候选版本、范围、完整枚举和截断契约；对大候选集测召回与成本，不修改 M/T。阶段7检索替换证明与真实 BGE 接入前置任务见 NEXT_TASKS。

- [ ] 按会话 范围 截止和修订版本设计查询缓存 {#road-query-cache}
  from: backlog
  increment: 局部增量候选
  验收：更正和迟到证据后不会复用错误快照；不将不同 known_as_of 合并，不把缓存命中伪造为模型调用。

component: s-semantic

- [ ] 用新人物 游戏 项目和工具类别验证开放语义扩展 {#road-open-domain}
  from: backlog
  increment: 局部增量候选
  验收：扩展数据与语义配置，不添加由“喜欢”推断对象类型的封闭词表；新类别不改通用写入与时间规则。

component: ui-workbench

- [ ] 通过既有浏览契约增加新的图布局 筛选或导出样式 {#road-view-extension}
  from: backlog
  increment: 局部增量候选
  验收：仅改变呈现，稳定 ID、来源、时间资格和后台状态不变；现有浅色样式及键盘/减少动画验收保留。

component: api-interface

- [ ] 在格式适配稳定后评估批量导入导出 {#road-batch-import-export}
  from: backlog
  increment: 局部增量候选
  验收：复用 A.remember/browse，导入时钟与来源获知时间分开，不在输入格式中复制身份/时间业务规则。

component: e-evaluation

- [ ] 在具备对应审核标注后增加研究评分指标 {#road-metric-extension}
  from: backlog
  increment: 局部增量候选
  验收：新指标明确单位、分母、适用范围；仅改 E，不改变生产输出，不用动作代理计算实际损害。

- [ ] 选择一个外部长期记忆基准并进行独立协议适配 {#road-external-benchmark}
  from: backlog
  increment: P2 研究候选
  验收：LongMemEval、LoCoMo、Memora 等按研究需求选择；跨语言/标签/时间不兼容单列，不把论文分数当项目结果。

- [ ] 在固定共同任务上分析更新质量与成本的权衡 {#road-cost-aware-memory}
  from: backlog
  increment: P2 研究候选
  验收：研究哪些输入可用本地身份规则、哪些必须调用模型，报告准确率、拒答、调用量、Token和延迟；不同调用策略另行版本化。

component: t-temporal

- [ ] 设计跨句相对时间和多主体事件时间的最小支持范围 {#road-complex-time}
  from: backlog
  increment: P2 契约演进候选
  验收：明确参照消息、时区、日期精度和证据，不混淆事件日期、目标日期和有效区间；先设计再实现。

- [ ] 为 S5 定义可能迁移窗口与模糊时间约束 {#road-uncertain-window}
  from: roadmap
  increment: Track B 研究扩展候选
  验收：earliest/latest、precision、原文、来源和获知时间分开保存；“上旬1–10、中旬11–20、下旬21–月底”仅是待确认实验约定，不自动作为通用语言规则。

- [ ] 在确定和未知语义之外评估概率时间表达 {#road-probabilistic-time}
  from: backlog
  increment: P2 契约演进候选
  验收：先说明概率或范围的含义及标注，再改时间对象、T、查询结果和展示；不能将可能区间当确定有效期。

component: m-memory

- [ ] 完善 S3 历史纠错与状态变化的研究适配协议 {#road-s3-correction-protocol}
  from: roadmap
  increment: Track B 研究扩展候选
  验收：已有明确 correction 和旧版本保留之外，逐项审查 YEAR、过去说错/后来变化及 REVISE/DISPUTE 的单位，按获知截止复原当时认知；不做标签重命名。

- [ ] 设计多来源可信度仲裁和采用依据 {#road-source-trust}
  from: backlog
  increment: P2 契约演进候选
  验收：从“保留用户陈述”扩展为“选择相信谁”需新来源属性及 M 规则，来源冲突、未确认和回答依据明确，不凭更新时间自动获胜。

- [ ] 评估跨会话实体合并与显式身份范围 {#road-cross-session-identity}
  from: backlog
  increment: P2 契约演进候选
  验收：同名、别名、个人上下文及来源隔离成对测试；允许局部调整 M/存储/查询范围，不能只增加全局字符串字典。

- [ ] 研究用户确认反馈和自适应保留遗忘策略 {#road-feedback-retention}
  from: backlog
  increment: P2 研究候选
  验收：先定义遗忘/撤回/归档差异、反馈对未来策略的影响和可追溯性；不删除原始实验或无依据更改 gold。

- [ ] 评估学习型冲突消解与置信度校准 {#road-learned-resolution}
  from: backlog
  increment: P2 研究候选
  验收：有审核标签和公平基线后再比较轻量分类器、LoRA/QLoRA 等候选；模型仍只给提案，先确认训练方案与资源，不自动训练或下载权重。

- [ ] 研究记忆污染与错误来源更新的识别边界 {#road-memory-pollution}
  from: backlog
  increment: P2 研究候选
  验收：独立定义任务和评价，不把所有输入升级为外部事实核查，不向每个函数追加泛化防御规则。

component: g-graph

- [ ] 为 S7 建立推理假设 证据依赖与派生结论失效模型 {#road-derived-dependencies}
  from: roadmap
  increment: Track B 研究扩展候选
  验收：原始证据、事实、假设、结论分层，依赖边可追溯；上游纠错后精确维护受影响结论，保留旧 known_as_of 视图。需要 M/T/G/A 契约协作，不能仅删除可视图边。

- [ ] 将更新传播与证据一致性作为单一后续研究方向评估 {#road-propagation-study}
  from: backlog
  increment: P2 优先研究建议
  验收：在依赖模型具备后比较传播正确率、过度删除、证据恢复和更新成本；此项是研究评估，不重复实现依赖模型。

- [ ] 在确有规模需求后评估 Neo4j 或外部图存储适配 {#road-external-graph-store}
  from: backlog
  increment: 基础设施候选
  验收：先证明 SQLite 投影的实际瓶颈，再决定是否更换；图仍有明确事实来源，不把 Graphiti 公平对照误作替换本项目自主核心。

component: i-adapters

- [ ] 设计图片与音频来源的证据引用契约 {#road-multimodal-evidence}
  from: backlog
  increment: P2 契约演进候选
  验收：明确帧/区域/音频区间及来源时间，调整 S/I/展示与引用模型，不将媒体文本摘要当完整原始证据。

- [ ] 在需求明确后扩展多人并发或分布式执行 {#road-concurrent-execution}
  from: backlog
  increment: P2 契约演进候选
  验收：重审 A 提交、I 事务、任务归属及恢复语义；不能由单执行者幂等测试推导多进程恰好一次。

component: api-interface

- [ ] 在单用户验证后评估多用户隔离和权限审计 {#road-multi-user}
  from: backlog
  increment: P2 产品扩展候选
  验收：来源、会话、实体和检索范围明确隔离；这是新需求，不在当前本机演示中预建复杂权限框架。

component: e-evaluation

- [ ] 设计跨领域迁移及在线增量评估 {#road-online-evaluation}
  from: backlog
  increment: P2 研究候选
  验收：新域和持续更新的独立数据划分、模型/协议版本、反馈泄漏与失败分母先冻结，不将开发集重复调参当泛化结果。

component: composition

- [ ] 评估记忆架构自适应演化的独立研究可行性 {#road-adaptive-architecture}
  from: backlog
  increment: 长线研究候选
  验收：PROJECT §11 的长线方向，必须先有稳定可复现基线与明确研究缺陷；不与课程核心、普通增量适配或当前重构同时展开。

## 来源

[PROJECT 原方案 §8、§11](../archive/design/PROJECT_V0_3_20261123.md)、[模块设计 §9、§12、§15](../architecture/BACKEND_MODULE_DESIGN.md)、[PHASE5 最小研究扩展](../PHASE5.md#extensions)。已有 Graphiti 对照、主入口切换、三项模块替换演示与正式预算任务在 NEXT_TASKS/HISTORY_TASKS，避免在本文件重复定义同一项。
