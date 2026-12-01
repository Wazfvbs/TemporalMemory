# 独立后端优化第一批：数据与事务边界

> **文档用途**：这是当时的验收计划或运行报告，保留其配置、成功、失败与未执行项；不随新实现回改结果。当前契约与验收见 [版本说明](../../contracts/v1.0.0/RELEASE_NOTES.md)，相关记录见 [验收索引](../README.md)。

日期：2026-11-05。范围：`temporal_memory_next`；旧在线链、前端、实验协议和原数据保持不变。

## 1. 本批结论

完成 HTTP 日期映射、SQLite 严格 JSON 往返、变更集原子提交，以及提交时的来源/会话/目标约束。
新增 42 项验收用例，加原有 11 项测试，共 **53 passed**；1 条既有 Starlette TestClient 弃用警告。
本机真实 TCP 请求的健康检查、带时间写入、带时间查询均为 HTTP 200。
所有语义执行使用 Mock 或固定领域对象，Qwen/BGE 调用均为 0。

这是存储与传输边界验收，不是 64 条消息/48 道查询的真实模型验收，也不是全部 22 项诊断问题已解决。

## 2. 职责收敛

```mermaid
flowchart TD
    HTTP[HTTP JSON] --> DTO[API：ISO 文本转带时区 datetime]
    DTO --> A[A：编排写入]
    A --> SOURCE[I：独立保存不可变原文]
    SOURCE --> SEM[S：抽取与比较，位于事务外]
    SEM --> M[M：生成 MemoryChangeSet]
    M --> CONTRACT[领域契约：变更集内部来源和会话一致]
    CONTRACT --> PORT[ChangeCommitter.commit]
    PORT --> TX[I：一个 SQLite 事务]
    TX --> CHECK[核对已存来源、引用片段和同会话目标]
    CHECK --> WRITE[写入记忆与版本]
    WRITE --> COMMIT[全部成功后提交]
    WRITE --> ROLLBACK[异常则整体回滚，原文保留]
    COMMIT --> EVENT[A：发出提交完成事件]
    READ[SQLite content_json] --> JSON[I：按领域 JSON 契约恢复对象]
```

| 责任 | 唯一主责位置 | 本批替代的旧做法 |
| --- | --- | --- |
| HTTP 时间文本解码 | `api/schemas.py` | 严格 Python 模式直接拒绝 JSON 日期字符串 |
| 持久化内容恢复 | `adapters/sqlite.py` | `json.loads` 后再手工补 tuple，日期仍无法恢复 |
| 变更集内部身份一致 | `memory/models.py` | 未检查集合与各提案的来源、会话是否一致 |
| 事务生命周期与数据库关系约束 | `adapters/sqlite.py` | `MemoryService` 循环提交单条变更，每条独立事务 |
| 提交接口 | `memory/ports.py` | 记忆服务依赖未声明的单条存储方法 |
| 完成事件的时点 | `application/write.py` | 原文尚未落库就报告完成 |

`MemoryService.apply_change` 现在仅调用一次 `ChangeCommitter.commit(change_set)`。
存储适配器内部执行整个集合，不向调用者暴露逐条提交入口或连接；原 `commit_change` 已替换，无兼容双入口。
HTTP 与 JSON 的转换各在自己的适配边界，领域模型继续严格校验，不放宽整个 Schema。

集合内的标识一致性与数据库内的实际关系检查是不同职责：前者不读库，后者只核对持久化事实。
没有在 API、应用、领域各复制一套跨会话检查，也没有新增抽取规则、关系特例或查询补偿分支。

## 3. 提交约定及兼容影响

- 原子单位为 **一个 `MemoryChangeSet`**：来源与会话唯一，集合中的变更全部成功才提交；失败时记忆表和版本表共同回滚。
- 原文在语义执行前独立保存，后续模型或记忆提交失败不删除原文。
- 一条消息包含多个提案时，现有用例仍顺序生成并提交多个集合；本批**不承诺整条消息原子性**。消息级部分成功策略留待单独决定。
- 同一 `source_id` 对应的原文、会话和时间不可变。完全一致的来源可重复留存；不同内容或身份返回 `source_identity_conflict`，不再用 `INSERT OR IGNORE` 静默吞掉差异。
- 上述来源保护不是请求幂等。重复请求仍可能再次调用模型；自动生成时间的请求重复使用同一来源 ID，也可能因时间不同发生身份冲突。请求去重与恢复仍未实现。
- 时间入参支持带时区 ISO 文本，例如 `2026-11-01T12:00:00Z` 和 `2026-11-01T20:00:00+08:00`；无时区、错误日期和数字时间戳拒绝。空值/省略字段继续沿用原 API 默认行为。
- 数据库表结构不变，不迁移、重算旧库。新的提交端口只影响新包内部调用；历史诊断脚本保留原样，以当时的源码快照复现。
- SQLite 连接在读写结束后关闭；写事务使用 `BEGIN IMMEDIATE`。这不代表已完成并发压测或跨请求幂等验收。

## 4. 修复前后与证据

基线：[原诊断报告](REBUILD_DIAGNOSTIC_20261105.md)。本批新增测试见 [test_next_storage_boundary.py](../../../tests/test_next_storage_boundary.py)。

| 对应原问题 | 修复前 | 本批验收 |
| --- | --- | --- |
| P06 日期持久化往返 | 日期字符串不能恢复为严格领域日期 | 重开数据库后，快照和版本保留日期、观察时间、范围、条件、模态；反转区间仍拒绝 |
| P11 跨会话目标 | 可修改其他会话的记忆 | merge/correction/state_change/withdraw 均拒绝其他会话目标；同集合先前操作回滚 |
| P21 变更集原子性 | 后项失败，前项已提交 | 注入第二次版本插入失败；新增、纠错、撤回均回滚，原版本/来源集合不变，后续事务可正常提交 |
| P22 过早完成事件 | 来源提交失败前已报告完成 | 来源成功事件可读到已落库原文；来源失败不发完成，提交失败不发提交完成 |
| P23 HTTP 日期 | 合法 ISO 日期被拒绝，422 | 四个时间字段支持带时区对象映射；无时区/错误日期/数字/布尔值仍为 422 |

上述对应关系由新增用例验证；没有改写原 34 项探针结果，也没有将原诊断报告改为通过。

其他验证：来源不存在、目标不存在、引用与原文不符均不能留下局部记忆；完全重复来源不覆盖，冲突来源拒绝；模型抽取与比较期间可由另一连接取得写事务，证明没有持有业务写事务调用模型。

本机 TCP 复用原 HTTP 探针的请求，使用本批独立数据库：

| 请求 | 原结果 | 本批结果 | 解释 |
| --- | --- | --- | --- |
| health | 200 | 200 | 服务正常 |
| timestamped_message | 422 | 200 | 时间文本进入用例并写入 |
| timestamped_query | 422 | 200 | 时间文本进入查询；业务结果仍为 `unsupported` |

**HTTP 200 不代表历史回答正确。** 此次查询保留的结果包含 `memory_recorded_after_known_as_of`，当前快照、获知时间与见证处理仍需下一批治理；本批没有改变其时间语义。

测试命令：

```powershell
.venv\Scripts\python.exe -m pytest tests/test_next_storage_boundary.py tests/test_temporal_memory_next.py -q
```

工件：`runs/next-batch1-20261105T095756Z/`，包含修改前新包快照 `before/`、`pytest.xml`、本机 HTTP 请求脚本和 `http_results.json`、源码前后哈希 `code_changes.json`、`preserved_hashes.json` 与 `integrity.json`。
204 个纳入保留核验的旧包源码、前端源码、验收数据、旁路标注及原诊断工件哈希未变；AST 检查未发现新包导入旧包。
本批没有重跑旧包全量测试；原有 11 项新包测试全部通过，不据此宣称旧链全量已通过。

## 5. 修改文件与遗留问题

业务源码共 6 个文件：`api/schemas.py`、`memory/models.py`、新增 `memory/ports.py`、`memory/service.py`、`adapters/sqlite.py`、`application/write.py`。
另新增边界测试和本验收文档，同步 PROJECT、PHASE5、DECISIONS、DEVLOG、TASKS。

后续仍需处理历史版本选择、未知时间边界、获知截止与未来见证、撤回读视图、检索完整性、引用与回答约束、运行恢复、真实语义适配及评分器。图谱完成事件、请求幂等也不在本批完成范围。
建议下一批先统一历史视图与时间资格的职责和契约，再接回查询与图谱；不要在答案末端过滤来掩盖历史读模型问题。

本批没有修改前端或研究标签，没有真实付费调用，没有 Git 提交或推送；后续批次待验收后继续。
