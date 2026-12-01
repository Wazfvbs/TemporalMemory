# 架构与模块边界（更新至 Phase 4）

> **历史归档（2026-11-23 整理）**：正文保存当时的方案与结果，仅调整文档链接；其中“当前”“最新”和“下一步”均按原时点解释。当前需求见 [PROJECT](../../PROJECT.md)，当前实现见 [模块结构](../../plan/ARCHITECTURE.md)，目录见 [归档索引](../README.md)。

本文定义模块职责与依赖方向。需求来源为 [PROJECT.md](../../PROJECT.md)；用户确认的 Phase 2 规则见 [PHASE2_POLICY.md](PHASE2_POLICY.md)。冲突的旧仓库迁移指令由独立项目要求覆盖。

## 数据流与职责

```text
episode 文本 + 来源 + 记录时间
  → extraction：候选事实和语义关系（模型可替换）
  → contracts：Pydantic 校验和规范化输入契约
  → temporal：事实生效时间解析与区间计算
  → retrieval：候选旧记忆召回
  → memory：根据校验后的候选、时间与来源提出/执行更新决策
  → storage：SQLite 事务、事实版本、来源和审计事件
  → graph：从持久化事实投影有来源的关系边
  → reasoning：限定 1–2 跳，检验时间一致性和证据路径
  → api / web：接口与演示界面
```

`contracts` 是数据契约层；`temporal` 是纯时间计算层。`providers` 提供可替换的 HTTP、Mock 和本地模型适配器；`extraction` 和 `retrieval` 使用模型契约，不能直接决定数据库写入。`memory` 负责更新策略，`storage` 负责原子写入和审计。`graph` 应能由 `storage` 中的事实和来源重建，避免图中存在无根据的边。`reasoning` 返回证据路径及来源 ID，由展示层呈现。

## 依赖方向

- `contracts` 不依赖推理框架或数据库；Pydantic 只用于边界数据校验。
- `temporal` 依赖标准库和领域契约，不访问模型或数据库。
- `extraction`、`retrieval` 的适配器依赖其抽象输入/输出契约；Mock 适配器应在 CPU 本地可运行。
- `memory` 使用检索及语义分析结果，但最终写入动作由可测试的策略决定；外部模型输出始终先校验。
- `storage` 持久化事实、来源、更新事件与关系，不把模型响应当 SQL 指令。
- `graph` 和 `reasoning` 只查询已保存的事实与来源；`api`、`web` 是最外层适配器。

## 暂定记录粒度

Phase 1 已定义 `Episode`、`MemoryFact`、`TemporalEdge`、`UpdateEvent` 与 `Decision`。Phase 2 增加 `IngestRequest`、`SemanticAnalysis`、`FactRevision` 及决策结果契约，全部位于 `contracts` 层。事实生效日期按闭区间表达，未知边界仍为空。消息记录时间、系统修订写入时间与系统失效时间分别保存。Phase 4 的 `FactEdge` 显式携带整个事实修订与来源，用于图投影；原 `TemporalEdge` 契约继续保留兼容。

`ModelMemoryPipeline.prepare` 在事务外抽取、解析日期、完成 BGE 余弦 Top-K 与属性候选合并、分析语义，并保存旧事实快照哈希和调用轨迹。`apply` 调用 `MemoryManager.ingest_batch`，在单个 SQLite 写事务中重新校验所有请求、取得最新属性候选、拒绝失效快照，由 `ConservativePolicy` 给出动作，再原子保存来源、事实修订与审计。模型或中途存储失败不会留下半条消息的更新。

`SemanticAnalysis` 没有数据库动作字段，Mock 与真实模型使用相同数据契约。新增审计字段带缺省值，兼容 Phase 2 已持久化请求及幂等重放。系统头版本查询和日期有效性查询分别暴露，未知结束日不会被当作无限未来。模型接入细节见 [PHASE3_MODELS.md](PHASE3_MODELS.md)。

## 图投影和有限路径

`GraphProjector.refresh` 在 SQLite 同一读事务中读取该用户的事实修订、已知来源和替代审计，生成不可修改的 `GraphSnapshot`。可指定带时区的 `known_at`；快照可在连接关闭后独立查询。节点按用户范围和精确规范标签生成稳定 ID，事实边按 fact_id 生成稳定 ID。显式别名不改写原始事实。`to_networkx` 返回独立 `MultiDiGraph`，保留平行事实；替代链独立保存在审计集合，不混入事实搜索。

图不另设持久化表。小数据采用全量投影刷新，SQLite 继续作为唯一数据来源，避免双写失效；新增事实、MERGE 来源和版本变化在下次刷新反映。已有快照保持原认知，当前视图必须显式刷新。数据库 schema 仍为 v1。

`EvidenceReasoner` 基于快照做最多 2 跳的有界简单路径搜索，记录每步方向、原始事实、修订与来源。时间交集明确排斥时丢弃路径；空日期边界及未满足条件保持不确定。最新认知不是现实持续有效。`validate_path` 从证据重新校验路径及状态；`PathAnswer` 保存用户、known_at、别名配置与快照哈希。搜索预算截断显式记录，不能据空结果推断不存在关联。

`graph.visualization.export_html` 用 PyVis 与随包资源生成离线 HTML，导出前校验路径和快照一致；前端文本通过安全 JSON 和 textContent 展示。`scripts/export_graph.py` 以只读连接打开已有数据库，生成 HTML 与证据 JSON。该阶段没有 API、自由问答或 Gradio；研究规则、界面验收边界见 [PHASE4_GRAPH.md](PHASE4_GRAPH.md)。

## 阶段映射

| 阶段 | 模块 | 可交付边界 |
| --- | --- | --- |
| 0 | 包结构、文档、pytest | 可安装包与离线冒烟测试 |
| 1 | `contracts`, `temporal` | 数据模型及时间单测 |
| 2 | `retrieval` 抽象、`memory`, `storage` | Mock 驱动的检索、版本更新与审计 |
| 3 | `extraction`、模型适配器、Embedding 适配器 | 可选模型接入与严格结构校验 |
| 4 | `graph`, `reasoning` | 可追溯图投影、可视化和有限路径 |
| 5 | `experiments/` | 基线、消融、指标及真实运行记录 |
| 6 | `api`, `web` | 服务、演示、运行脚本和稳定性检查 |

## 最先验证的风险

1. **结构化抽取不稳定**：Phase 3 前先确定 JSON 契约及拒绝写入行为；在 Mock 输入上验证完整路径，模型失败时不能污染存储。
2. **时间语义造成误覆盖**：Phase 1 用边界案例验证未知时间、追溯声明、未来计划及记录时间分离；具体语义需先与项目负责人确认。
3. **候选召回遗漏冲突**：Phase 2 用人工样例测候选召回率；召回缺失时策略不能假设“没有旧事实”。
4. **图证据虚假连接**：Phase 4 检查每条边有来源、历史边未被误认作当前边、路径时间区间相容。
5. **实验泄漏与时间成本**：Phase 5 冻结按场景拆分的数据集，保持基线输入与模型一致，报告延迟和显存；指标定义先讨论。

前两项是进入业务开发前最优先澄清与验证的风险。
