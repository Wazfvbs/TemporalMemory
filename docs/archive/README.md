# 历史文档归档

这些文件保留当时的方案、操作方式或验收结果，不是当前独立后端的使用入口。当前信息请回到 [文档导航](../README.md)。

## 设计演化

| 文档 | 保存的内容 |
| --- | --- |
| [项目方案 v0.2 原件](design/PROJECT_V0_2_20261013.md) | 2026-10-13 方案升级稿，按原始字节保留 |
| [项目方案 v0.3 完整快照](design/PROJECT_V0_3_20261123.md) | 整理前 PROJECT 全文，包括文献、早期日程、候选技术、进度追加和原有损坏文本 |
| [2026-11-03 后端重构审查](design/BACKEND_REFACTOR_PLAN_20261103.md) | 从旧核心到八模块的需求和替代方案推演 |

原 PROJECT 中的 v0.3 是方案文档版本，不是软件发行版本。部分早期建议已由后续决策替代；当前需求见 [PROJECT](../PROJECT.md)，当前模块见 [结构化架构](../plan/ARCHITECTURE.md)。

## 旧包与旧在线链

| 文档 | 保存的内容 |
| --- | --- |
| [整理前根 README](legacy/README_20261123.md) | 原启动说明、阶段操作和旧结果摘要 |
| [早期架构](legacy/ARCHITECTURE.md) | Phase 0–4 的模块和数据边界 |
| [Phase 2 策略](legacy/PHASE2_POLICY.md) | 六动作策略和当时确认的研究规则 |
| [Phase 3 模型接入](legacy/PHASE3_MODELS.md)、[验证记录](legacy/PHASE3_VERIFICATION.md) | 旧 Qwen/BGE 入口及真实开发验证 |
| [Phase 4 图谱](legacy/PHASE4_GRAPH.md)、[验证记录](legacy/PHASE4_VERIFICATION.md) | 旧 P4 图谱、命令和证据路径 |
| [2026-10-30 查询诊断](legacy/QUERY_DIAGNOSTIC_20261030.md)、[修复](legacy/QUERY_REPAIR_20261030.md) | 旧在线查询的失败和对应修复 |
| [旧发行评估](legacy/RELEASE_READINESS.md) | 旧链当时的测试、未完成项和预览版建议；不是当前发行结论 |

原文中的模型配置、付费命令和“下一步”仅描述当时操作；不会因文档归档而自动再次执行。方案原文保留，仅调整链接和增加归档标识，不改实验数字、gold、数据库或模型输出。

## 原路径如何查找

`ARCHITECTURE`、`PHASE2_POLICY`、`PHASE3_*`、`PHASE4_*`、`QUERY_*`、`RELEASE_READINESS` 原在 docs 根目录，现位于 `archive/legacy/`；`BACKEND_REFACTOR_PLAN_20261103` 位于 `archive/design/`。

当前 `NEXT_*` 报告和重构前诊断移入 [validation/next](../validation/README.md)，模块设计和边界重构移入 [architecture](../architecture/README.md)，观察指南移入 [guides](../guides/OBSERVABILITY.md)。这只是按用途分类，不把当前新后端验收误归成旧包实现。

`docs/PHASE4_GRAPH.md` 与 `docs/NEXT_ACCEPTANCE_PLAN.md` 保留为兼容导航，分别用于旧脚本帮助和冻结数据包链接。其他仓库内 Markdown 链接已经随移动更新。
