# 契约 1.2.0　历史段、澄清与回答证据

独立后端实现标识为 `0.2.0a1`。本版实现 Gate 1 的领域与接口决议。机器快照列出 OpenAPI 和七份独立 Schema 的 SHA-256。[契约清单](manifest.json) · [设计判定表](../../validation/next/GATE1_DESIGN_REVIEW.md) · [Wave 1 验收](../../validation/next/WAVE1_ACCEPTANCE.md)

| 边界 | 生产协议与使用方式 |
| --- | --- |
| HTTP、运行与事件 | HTTP 外层沿用 `next-api-v1`。写入和查询使用 `next-runs-v2`，新增的 `resolve` 使用 `next-runs-v3`。三类运行共享 `next-events-v2` 的顺序、步骤身份和续读游标。 |
| 写入与读取 | `next-write-v4` 按提案返回进度；`next-read-view-v4` 可重建指定获知时刻的历史段修订。 |
| 语义 | `next-semantic-v4` 表达带依据的条件与历史目标。提示标识为 `next-semantic-prompts-v3.1`。 |
| 回答证据 | `next-evidence-v7` 增加证据预算、使用量、身份依赖与冻结分页。 |

## 写入、修订与确认

历史纠错以可见的 `target_version_id` 选中段头。M 核对会话、候选、范围和修订意图。I 追加新版本，将段目标记录为 `target_version_id`，将全记忆追加日志的前驱记录为 `previous_version_id`。提交时另核对 `expected_version_id`。例如先住甲、后住乙，更正甲段为丙后，当前住所仍为乙；较早获知截止下的历史答案仍为甲。

原文独立留存，每个 ChangeSet 原子提交。`proposal_progress` 列出各项的 `committed`、`failed`、`pending`、`needs_clarification` 或 `already_supported`。第二项提交失败时可查询第一项已生成的版本和引发失败的步骤；抽取阶段整体失败时没有已提交项。

在 `/api/rebuild/sessions/{id}/clarifications` 读取保留的提案、原因、候选及其版本。向同路径下的 `{proposal_id}/resolve` 提交确认或忽略时提供稳定的 `Idempotency-Key`。确认携带候选中的 `target_memory_id`、`target_version_id`、`expected_version_id`；忽略携带 `reason`。处理结果可从运行接口和 SSE 读取，目标已变化或竞争处理产生冲突。

## 条件、时间与证据分页

条件缺失用 `null`，明确无条件用含 `basis` 的 `unconditional`，明确前提用含 `basis` 的 `conditional`。后者的 `proposition` 可保存主体、谓词、对象、极性、时间及项目范围。归一依据不足时保留原片段。条件本身、条件已满足和计划已执行分别需要相应事实。

T 在写入时检查有效边界在引用中的角色依据。观察日和参考消息日期均不能自动补为起点。普通关联表达截止前已记录的连接；严格历史路径要求每一事实边在指定日期均适用。日期缺失或无法确定的边界在结果中保留。

查询可指定 `evidence_budget` 的 `max_versions`、`max_sources`、`max_source_chars` 和 `max_model_tokens`。回答调用前核对输入上界和输出预留。超预算时按完整证据组分页或列出无法容纳的版本。通过同一会话的 `GET /api/rebuild/sessions/{id}/evidence-pages/{cursor}` 读取保存的证据页，新写入不会改变已生成的分页。

## 归档兼容

已保存的 v1/v2 运行、v1/v2 事件、v5/v6 回答继续按其生产协议读取。v1 的旧运行可在原状态查看；v2/v3 的未结束运行在启动恢复时记为中断。旧回答保留原正文、原版本引用、原来源引用和证据标签。旧 SQLite 版本缺少显式历史目标时按当时的当前段解释；新增列随首次需要的写入事务安装，读历史不回写版本。v1.0.0 与 v1.1.0 的快照独立保留。[1.0.0 说明](../v1.0.0/RELEASE_NOTES.md) · [1.1.0 说明](../v1.1.0/RELEASE_NOTES.md)
