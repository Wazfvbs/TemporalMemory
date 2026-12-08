# Wave 4　归档模型响应零调用回放

2026-12-02 的结果为 **部分完成，缺原件**。旧链 69 个有原始正文与校验哈希的调用身份已逐一执行离线兼容检查。Next 仅找到一份归一后的真实回答摘录。九个 Next 诊断批次在历史报告中共记载 98 次生成尝试，其中 8 次为无响应超时。当前工作区未找到这些批次的原始调用账本。本轮真实 LLM、Embedding 请求均为 0。`#next-recorded-response-acceptance` 保留缺原件门槛。[逐条机器报告](WAVE4_RECORDED.json) · [回放脚本](../../../scripts/replay_next_recorded.py)

## 实际回放

| 保有形式 | 生产方与身份 | 这次执行的检查及结果 |
| --- | --- | --- |
| 旧链真实助手正文 | Qwen/Qwen3.5-35B-A3B。9 个仓内文件，114 个出处，按生产 attempt/run、任务、尝试序号和 SHA-256 归并为 69 个调用身份，正文 SHA 有 63 种 | 每处均核对 trace 的 `is_mock=false` 与正文哈希。冻结旧包的字段模型接纳 52，拒绝 17；Next 当前五任务 DTO 对 69 个旧形状全部拒绝，记为 `INCOMPATIBLE_PROTOCOL`。原运行状态、旧提示名、文件 JSON 指针、验证错误与正文哈希逐项保存。 |
| 其中可关联原消息的 16 次旧抽取 | `saved_replies_v1.json` 含公开来源、模型回复与 SHA。属于上行已计入的调用 | 在临时目录用冻结脚本实际重跑旧断言处理。原处理 8 完整、8 拒绝；分层处理 13 完整、3 部分。12 条消息末次结果为 11 完整、1 部分，共 14 条断言。 |
| Next 归一回答摘录 | M2 别名分支 `operations.json` 的 `ask-fixed-need-A2/result` 随测试留存，含 v5 证据、真实 bind 结果与 answer 草稿 | 提取原摘录中的草稿和证据，调用当前 `A.compose_answer`。回答文本、状态、回答方式、记忆引用、版本引用和来源引用六项与归档一致。该摘录没有提供商原始响应包，也不含 Qwen 的请求/延迟账本。 |
| 统计和复核记录 | Phase 3 的三份运行摘要；跨平台审阅 HTML 及其同内容 ZIP；历史验收 Markdown | Phase 3 摘要含运行指标或响应哈希。解码 HTML 的 Base64 后核对审阅报告 SHA-256，其中有 8 处响应哈希、0 份原始正文。数据集 ZIP 是冻结输入和标注。以上均不计入原始回复分母。 |

69 个身份覆盖 extraction 33、relations 12、query_interpretation 14、query_binding 6、query_answer 4。旧包字段接纳数只反映本次使用的验证器；业务正误、当前模型准确率和正式研究得分须另行评价。兼容侧的旧代码只从仓外层离线脚本调用，临时数据库在本轮结束后释放。[旧断言原件](../../../experiments/fixtures/assertion_v3/saved_replies_v1.json) · [归档 A1/A2 截取及来源](../../../tests/test_next_archived_evidence.py)

另核对了容易混入分母的旧资料。`phase5_s2_request_review_v1.json` 中的 6 份 `reconstructed_request_body` 来自请求侧；`phase5_decision_review_v1.json` 中的 `relation_prompt` 保存候选与提示。旧修复回放使用持久化候选和抽取证据重构输入，其中显式记录 `original_raw_response_available=false`。这些资料可追查诊断过程，未计入 69 次原始助手响应。[旧修复回放的生成逻辑](../../../src/temporal_memory/evaluation/repair_regression.py)

## 仍需取回的 Next 原件

下表路径均相对原运行机器的 `runs/`。次数来自各历史报告。所有生成模型为 Qwen/Qwen3.5-35B-A3B，S 两轮的“v1/v2”指当时的提示批次。原生语义调用的载体包括 `calls/calls.jsonl`、`NNN-任务.request.json`、已有的 `NNN-任务.response.txt`、逐例记录和冻结配置。S 写入器还将调用元数据随用例保存在 `cases/{case_id}.json` 和 `results.json`。最小服务探针在历史报告中另有同级 `service-probe.json`；其写入器和该文件的原始结构尚未取得。历史超时在核对调用记录后记为无响应体。[S 原始写入器](../../../scripts/run_next_semantic_acceptance.py) · [第五批工件说明](NEXT_BATCH5_ACCEPTANCE.md)

| 原目录 | 报告记载与缺口 |
| --- | --- |
| `semantic-live-v1-20261124/`、`semantic-live-v2-20261124/` | 五任务原轮 30 次，固定复测 10 次；两次转换失败为 v1 SX02 引文、v2 SX07 的 context 形状。40 次均有过模型响应。需要两套 calls、`results.json` 和 `frozen-config.json`。30 例输入与人工参考随库保留，不能凭参考响应恢复实测输出。复测编号为 SX01/02/03/06/07/08、SC02/05、SI02、SA03。[S 报告](SEMANTIC_TASKS_V1.md) |
| `m-memory-diagnostic-20261125/live/` | M1 计划 6 写 2 查，仅前 2 写进行了 extract，均收到 HTTP 503；另 4 写 2 查为 NOT_RUN。缺调用账本、错误响应、`operations.json`。M1 的既有 7 份比较回放来自前述 S 批次的 5 个输入，不重复计入 98 次。[M1 诊断](MEMORY_IDENTITY_V1.md) |
| `project-scope-paired-live-20261125/live-v1/`、`project-alias-a1-live-20261125/live/` | M2 原名分支 6 次含一次 interpret 超时；别名 v3 分支 3 次。合计 8 份响应内容、1 次超时。模型参与的原名完整查询及别名的 bind/answer 均有当时记录。现有 A1/A2 摘录只覆盖应用结果。[M2 诊断](PROJECT_SCOPE_RECALL_V1.md) |
| `next-batch5-20261105T115351Z/`、其中 `minimal-probe/` 与 `no-thinking/` | 原配置 2 次超时、最小探针 1 次成功、关闭思考后 26 次含 3 次超时。需原轮/对照的 calls、`service-probe.json`、17 个操作的输入/回执等。原 8 题在关闭思考的旧四任务链尝试过，6 个完成查询结果均为 UNKNOWN，2 个技术失败；未实施当前完整 bind 链。[第五批报告](NEXT_BATCH5_ACCEPTANCE.md) |
| `next-boundaries-live-20261105T153508Z/` | 18 次尝试，16 份响应、2 次超时。原 8 题仅首题进入 interpret 后超时，另外 7 题 NOT_RUN，bind/answer 调用为 0。M3 所用 5 份抽取序号 **001/004/006/008/009**、6 份比较 **002/003/005/007/010/011** 均来自本轮；还需 P-E1/P-E2/P-E3/J-E1/J-E2 的原始操作回执、来源和候选顺序。改前/改后派生输出和 `m3-source-revisions-20261125/replay.py` 可辅助核对，不能替代原响应。[边界诊断](NEXT_BOUNDARY_LIVE_20261105.md) · [M3 回放依据](SOURCE_REVISIONS_V1.md) |

`next-diagnostic-20261105T092058Z/live_preflight.json` 单列为早期联通探针。历史文档记录 1 次 Qwen ReadTimeout、1 次 BGE-M3 返回 1024 维，用量 16 Token。本机未取回该记录，无法验证原向量字节。非空两跳、时间或条件不符和三跳拒绝的真实成对验收，以及 NX01–NX08 的 64 消息/48 查询正式运行，历史状态均为未执行，不列作遗失响应。[探针记录](REBUILD_DIAGNOSTIC_20261105.md) · [验收计划](NEXT_ACCEPTANCE_PLAN.md)

## 原件查找范围

- 本仓 `runs/` 按批次、日期、响应命名与 SQLite 后缀盘点。现有数据库属于这轮离线工程任务。当前 Git 共 47 个可达提交、1,270 个可达对象。116 个历史 JSON blob 中有原始响应的正文哈希并集仍为相同的 63 种；未检出上述 Next 调用目录。检查了暂存、工作树及未引用的 16 个树、17 个 blob。仓内历史 ZIP、HTML、Git 夹具、历史报告和测试中的源摘录均核对了资料类型。
- 本机仅按项目名称和明确批次名检查常用下载、归档、备份、项目和文档目录、临时目录。文档区同名 TemporalMemory 目录仅含空 Git，0 个提交。另有静态审阅页、介绍文档与演示稿，没有命中缺失批次名。VS Code 的两个对应 workspaceStorage 和编辑器 History 未命中运行工件。两个本地磁盘的回收站记录分别为 6/0 个项目，均无本项目。11 月工具会话只核对工作目录元数据，14 份未压缩与 206 份压缩会话没有命中该项目。
- 远端只读核对取得 `main=bc4ede5c` 和 `wip/m4-historical-target=2ca38ab5`，无 tag，分支树中无对应目录。GitHub Release 列表为空，Actions 工件及缓存均为 0；现有 1 个 issue/PR 未引用原件正文。

## 复现及恢复验证

```powershell
$recordedOut = Join-Path ([IO.Path]::GetTempPath()) ("tm-recorded-" + [guid]::NewGuid().ToString("N") + ".json")
.\.venv\Scripts\python.exe -X utf8 scripts/replay_next_recorded.py --archive-root .\runs --output $recordedOut
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_next_recorded_replay.py
```

脚本通过 Python 审计钩子禁止网络连接，输出要求新路径。原件可放入单独目录，保持上表目录名与层次，再将 `--archive-root` 指向该目录。历史 `HttpModelTransport` 的每个实例从 1 编号。识别出该写入器的原生批次时，逐次检查序号、原请求、有正文响应及无响应超时，并与报告的计数核对。任务由请求输入、调用记录及可取得的案例顺序交叉验证。缺少请求、序号重复、模型不符或副本冲突时，保留文件哈希和待复核原因。

S 写入器的两个案例载体可分别提供输入、调用序号和随案例保存的元数据。当主账本缺项时，可用副本定位并实解码原请求与响应，保留副本文件、JSON 指针与哈希。最小探针附件中的统计摘要、请求示例和实际助手响应分别识别。载体里能解析出匹配的响应时，内容核对和生产调用身份分别记录。

使用 Git 提交 `9435a15` 中的原写入器与模型适配器另做了一次格式实测。其目标是独立的回环 HTTP 模拟服务，SX01 收到预置的空提案回复。用这轮刚生成的文件验证三种恢复情形：完整原生输出可以回放；单例文件加请求和响应可以回放并标记调用元数据取自副本；单例文件加原账本可以完整定位该调用。三种情形的解码均成功。产物位于 `runs/wave4-recovery-format-20261201T182756537371Z/control.json`，外部模型调用为 0，此次格式实测未计入 11 月生产记录。

对恢复的文件逐一计算 SHA-256。仅有本次指纹的文件标记 `NO_ARCHIVED_HASH`。若恢复的账本带原始文件 SHA-256，读取器比对双方哈希并拒绝不符项。原始超时、HTTP 503、历史协议不兼容、原始文件缺失和此次转换失败分别留存。S 的案例记录按原 `call_sequences` 关联 `input`，只有当前任务实际输入与原请求一致时才把原始正文交给公开 S 方法。回放不读取人工参考。取回原始载体后，还要用保有的操作回执、候选和配置复核结果。

9 项回归全部通过，0 失败、0 跳过。除原生账本、序号、模型、哈希、超时和损坏正文外，本轮新增案例副本、冲突副本和探针附件的来源核对。当前机器报告 SHA-256 为 `00d48280ecad8d4c162ef3bc33c503c9db89ba16f378888f4032b0faf1a3c185`，补充核对前的报告留存于 `runs/wave4-recovery-before-source-layout-review.json`。
