# 验收与诊断索引

每份报告说明其运行时的代码、配置和范围。这里不合并不同轮次的分数，也不将“执行完成”改写为“答案正确”。

## 当前契约验收

当前契约为 **1.5.0**。完整评分报告、四方案离线结果与缺失原始批次见 [Wave 4 验收记录](next/WAVE4_ACCEPTANCE.md)。服务端排队与计算耗时取自上游明确报告的字段。取消、重开和离线清理分别核对运行状态与幂等记录。[1.4.0 版本说明](../contracts/v1.4.0/RELEASE_NOTES.md) · [传输与运行治理](next/WAVE3_STABILITY.md) · [Wave 3 验收](next/WAVE3_ACCEPTANCE.md)

1.3.0 的写查候选规模、适配器替换与批量来源交换的离线证据按测试条件记录。[1.3.0 版本说明](../contracts/v1.3.0/RELEASE_NOTES.md) · [Wave 2 规模与替换验收](next/WAVE2_SCALE.md)

1.2.0 的领域正反例、SQLite 重开、契约与前端检查见 [Wave 1 验收](next/WAVE1_ACCEPTANCE.md)。

1.1.0 的 M3 对照重放、获知时间与直接来源的详细结果见[来源与修订验收](next/SOURCE_REVISIONS_V1.md)。

[接口契约 1.0.0 版本说明](../contracts/v1.0.0/RELEASE_NOTES.md) 是该轮独立后端 `0.2.0a1` 的验收入口：包括 Python、前端构建、契约漂移、浏览器与实际 HTTP/SQLite 的 Mock 检查。它未执行付费真实模型回归，不覆盖以前的真实失败。

## 独立后端批次记录

| 文档 | 问题或交付 | 性质 |
| --- | --- | --- |
| [显式项目范围查询](next/PROJECT_SCOPE_RECALL_V1.md) | 第 51 条漏选、异项目干扰和同题两种输入路径 | 召回前后对照、SQLite 成对验收和小样本真实诊断 |
| [M 身份、范围及定向撤回](next/MEMORY_IDENTITY_V1.md) | 来源聚合、跨项目共存、定向撤回及历史查询 | SQLite 前后对照、归档比较响应回放、真实服务状态 |
| [S 五任务优化与独立验收](next/SEMANTIC_TASKS_V1.md) | 内部职责、提示版本、完全重复输出归一及五任务案例 | 离线回归与独立真实诊断分别记录 |
| [复杂场景验收计划](next/NEXT_ACCEPTANCE_PLAN.md) | 八模块、复杂场景、边界和分层测试设计 | 计划；预期与预算需按批准范围执行 |
| [重构前诊断](next/REBUILD_DIAGNOSTIC_20261105.md) | 模块及 HTTP 问题的原始定位 | 当次失败基线 |
| [第一批](next/NEXT_BATCH1_ACCEPTANCE.md) | 传输与事务边界 | 离线验收 |
| [第二批](next/NEXT_BATCH2_ACCEPTANCE.md) | 版本视图与时间资格 | 离线验收 |
| [第三批](next/NEXT_BATCH3_ACCEPTANCE.md) | 检索覆盖、证据包和回答 | 离线验收 |
| [第四批](next/NEXT_BATCH4_ACCEPTANCE.md) | 持久化运行、去重和事件恢复 | Mock 与本机 HTTP 验收 |
| [第五批](next/NEXT_BATCH5_ACCEPTANCE.md) | Qwen 与真实模型链路 | 真实开发诊断；业务验收未通过 |
| [四边界后的真实复测](next/NEXT_BOUNDARY_LIVE_20261105.md) | 更新链改动后的固定配置复测 | 真实诊断；查询超时及 NOT_RUN 保留 |

边界改动的设计和离线结果见 [S/R/M/A 重构](../architecture/NEXT_BOUNDARY_REFACTOR.md)；观察工具的单独验收见 [观察指南](../guides/OBSERVABILITY.md)。

## 研究评价与旧链

- [PHASE5](../PHASE5.md)：数据兼容、审核范围、V3 评分协议、S1–S7、对照和各轮实际结果。
- [历史任务证据](../plan/HISTORY_EVIDENCE.md)、[新后端任务证据](../plan/NEXT_EVIDENCE.md)：按模块与任务定位来源。
- [旧链文档](../archive/README.md)：P3/P4、旧查询修复和旧发行评估。

接口失败、语义不确定、缺失预测与未执行分开记录。新接口版本不自动批准旧 gold 对新链路的适用性；正式全量实验和 Graphiti 公平对照仍按原审查及预算流程安排。
