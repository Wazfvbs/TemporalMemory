# Phase 5 评估与评分协议（v0.1）

## 1. 数据分割和评估单位

- 分割单位：完整场景及模板家族，不可随机把一段对话拆成 train/test 问答。
- 知识输入：只允许 `recorded_at <= query.known_as_of` 的证据；如果评测记忆演化，必须按事件顺序写入、保存快照。
- 操作指标单位：每条事件的**主要更新操作**，共 560 次（每组依划分占 224/112/224）。
- 问答指标单位：每个带 `query_id` 的问题，共 760 题；同场景内问题相关，任何统计置信区间应按**场景重采样**而不是按题独立抽样。
- 固定测试集评分前，应冻结模型 ID、适配器、Prompt、检索 Top-K 和后处理规则。

## 2. 操作分类与标签

`ADD` 新增证据断言；`MERGE` 对等价信息去重；`RETAIN` 保留已维护状态；`SUPERSEDE` 状态有效期演化；`REVISE` 对原先接受的事实/时间界限或推断进行修正；`DISPUTE` 在多个未裁决候选间不选边。

- `Decision Macro-F1`：六个主要操作类别的宏平均 F1，遗漏事件视为未能成功预测。
- `False Overwrite Rate`（初期**事件级代理定义**）：在标准主操作**不是** `SUPERSEDE`/`REVISE` 的事件中，预测了 `SUPERSEDE`/`REVISE` 的比例。它是误覆盖风险的代理，不等于真实图库里实际丢失/失效的事实比例。
- **真正的误覆盖率与 History Integrity**：需要在 P4 的图谱输出中标注 `active/invalidated/superseded` 关系，与 gold 快照比较，排除“选择了覆盖操作但存储并未改变”或“未选择覆盖但实际破坏历史”的情况。当前评分器**不计算**这两项。

## 3. 问答与时间

- 精确匹配：`answer_kind` 与 `value` 均一致才算回答正确；`SET` 无序去重比较；`INTERVAL` 比较闭区间 `earliest/latest`。
- `UNKNOWN`：应当拒绝确定答案。回答模糊解释不算 `UNKNOWN`，除非适配器能可靠映射为统一标签。正确拒答和错误拒答分别统计。
- `Historical Accuracy`：仅汇总 `HISTORICAL_STATE` 和 `BITEMPORAL_STATE`。
- `Bitemporal Accuracy`：单独汇总 `BITEMPORAL_STATE`。
- `Temporal Accuracy`：可汇总 `HISTORICAL_STATE`、`BITEMPORAL_STATE`、`EXACT_EVENT_TIME`、`TIME_INTERVAL`。
- `Unsupported Exact-Time Rate`（代理定义）：在标准为 `UNKNOWN/INTERVAL` 的时间类题目中，模型却提交不受支持的精确 scalar/integer 日期的比例。精确定位系统的实际错误时间区间还需解析结构化时间答案并核对支持证据。

## 4. 证据引用

以 `evidence_event_ids` 与预期证据集合匹配，统计 Precision/Recall/F1。此指标评估直接证据引用，**不能自动证明每条引用构成充分逻辑支持**。存在多条不同但等价的充分证据时，单一标准答案可能对合理答案扣分，应在人工复核后支持 alternative support sets。

## 5. 成本与性能

真实 API 验证应补充 `latency_ms`, `prompt_tokens`, `completion_tokens`, `api_cost`（实际计费可得时），输出 p50/p95 和总费用。使用真实返回的 usage，不根据假设单价制造成本。需区分超时、认证、限流、解析失败和系统错误。

## 6. 基线与消融

建议 B0 最新覆盖、B1 常规 RAG、B2 同模型直接裁决、B3 TemporalMemory。对同一个测试场景，模型与输入证据保持一致，允许组件机制不同。消融 A1 去时间约束、A2 去依赖追踪、A3 去增量历史修正；不能关闭的模块标 `NOT_AVAILABLE`，不得以不同模型代替消融。

## 7. 统计与报告

推荐输出每类 S1–S7 的平均、分母、失败类型及场景层配对差异。涉及研究主张时，补充按场景分组 Bootstrap 置信区间与错误案例讨论；140 个程序模板案例不适合支撑广泛外推的显著性结论。报告 Dev、Validation、Test 不同用途，避免通过反复使用测试集选择参数。

**当前状态**：本数据包包含结构化评分器与标注，不包含任何已运行的模型预测或真实实验数字。
