# TemporalMemory Next 验收数据草案

版本：next-acceptance-v0.1-draft；2026-11-05。
**合成诊断与工程验收数据，未经用户批准的 gold，不是正式 Benchmark。**

先阅读 [逐题审查册](CASEBOOK.md)，再阅读 [模块覆盖与执行方案](../../../docs/NEXT_ACCEPTANCE_PLAN.md)。

## 文件

- sources.jsonl：64 条消息，8 个 session；包含 source_id、session_id、sequence、text、message_at、known_at。
- queries.jsonl：48 道问题，包含显式获知截止、提问时钟、检查点和结构化范围草案。
- expected.draft.jsonl：独立预期结果、必要事实、证据角色、待审核充分来源集合、主责模块；禁止作为在线输入。
- scenarios.json：场景索引。
- fault-cases.json：16 项故障或边界注入说明，尚未实现自动执行器。
- boundary-cases.json：12 项时间、条件、模态、契约和架构边界规范，尚未执行。
- manifest.json：数量、状态和 SHA-256；后续标注批准应另建版本。

日期区间按已确认的日闭区间。获知时钟统一用显式 +08:00，消息时间与系统获知时间独立。
NX03-E06 是迟到消息示例。数据库导入时的执行时间应另记，不覆盖上述语义时钟。

## 数据校验

在仓库根目录执行：

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts/validate_next_acceptance.py
```

校验格式、数量、唯一 ID、会话、顺序、引用、截止、协议字段和哈希。
通过仅表示数据结构自洽，不代表预期已获审核或系统回答正确。

## 回放约定

- 普通回放只输入 sources 字段；真实问答只输入问题和显式范围，不读取 expected 文件。
- 每题先按 checkpoint_after_source 执行前缀回放，再对全场景数据使用同一 known_as_of 查询。
- 来源引用必须截止前可见；未知或冲突问题的见证来源与确定答案来源分开评分。
- query 的结构化范围是独立测试入口的草案，不是现有 API 原生请求格式；需要映射/契约审核，不直接 POST 全行。
- 答案集合中的事实必须保留模态、条件和角色；不按字符串近似匹配替代语义核对。
- 事实预算足够时评价完整答案，预算变体单独评价 partial。例如 NX07-Q02 完整路径共 4 条事实，3 条预算不能声称完整回答。
- 无直接答案的问题允许 UNKNOWN，但需要说明具体缺口；不得用全 UNKNOWN 获得高覆盖。

当前未导入任何数据库，未接在线运行器，未执行真实模型，未修改旧数据及 S1–S7。
计划中的规模数据和三种问法变体尚未生成，不计入本包 64/48。
