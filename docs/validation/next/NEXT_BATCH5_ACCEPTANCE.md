# 独立后端第五批：真实环境诊断

> **文档用途**：这是当时的验收计划或运行报告，保留其配置、成功、失败与未执行项；不随新实现回改结果。当前契约与验收见 [版本说明](../../contracts/v1.0.0/RELEASE_NOTES.md)，相关记录见 [验收索引](../README.md)。

日期：2026-11-05。前序：[第四批](NEXT_BATCH4_ACCEPTANCE.md)。

**结论：已执行真实 Qwen + 本机 HTTP/SQLite/SSE 测试，尚未通过业务验收，不能切换主入口。** 离线 161 项通过不代表真实语义任务通过。本轮补齐真实适配入口后冻结代码运行，发现问题仅归因、记录，没有根据结果修改预测、gold 或业务算法。

## 1. 本次改动及性质

此前新后端只有 RemoteModelTransport 契约和 Mock，没有实现真实的四类语义任务。为执行用户授权的真实测试，补齐以下入口；现有前端和默认 Mock 装配未切换。

| 位置 | 内容 | 性质 |
| --- | --- | --- |
| `src/temporal_memory_next/adapters/model.py` | JSON 请求、次数上限、原始请求/响应、Token、耗时、超时及错误记录 | **适配能力补齐**；不判断记忆状态，不自动重试 |
| `src/temporal_memory_next/semantic/remote.py` | extract/compare/interpret/answer，Schema 校验及原文引用绑定 | **语义适配能力补齐**；没有规则 Mock 回退或输出纠正 |
| `scripts/run_next_live_batch5.py` | 显式开启真实调用、独立空库、本机 HTTP/SSE、固定案例、结果留存 | **测试工具新增** |
| `data/acceptance/next-live-batch5-v1.json` | 3 会话、9 条原文、8 个查询 | **独立诊断输入新增**；不是正式 Benchmark 或 gold |
| `tests/test_next_remote.py` | 12 项契约、来源、预算、错误与审计测试 | **适配器验收新增** |
| `pyproject.toml` | services 可选依赖加入现有已使用的 httpx | **依赖声明补齐** |

同步 PROJECT、PHASE5、DECISIONS、DEVLOG、TASKS。本轮没有修改 M/T/R/G 的判断逻辑、SQLite 事实机制或旧评测协议；没有导入旧包、迁移用户库、修改前端或推送 Git。

## 2. 执行范围及配置

模型为 `.env` 中的 `Qwen/Qwen3.5-35B-A3B`，服务 `api.siliconflow.cn`。温度 0，输出上限 4096 Token，读取超时 60 秒。环境文件不修改，密钥不进入工件。

| 轮次 | 配置与目的 | 实际结果 |
| --- | --- | --- |
| 原配置 | 不额外传 enable_thinking；原样测试 | P-E1、P-E2 两次抽取均 ReadTimeout，后续 7 写入/8 查询标为 NOT_RUN |
| 最小服务探针 | 同模型，enable_thinking=false，128 Token，只返回 `{"ok":true}` | 模型目录 HTTP 200 且包含配置模型；生成请求成功，0.906 秒 |
| 关闭思考对照 | 同数据、同任务提示词、同模型、4096 Token，仅显式设置 enable_thinking=false | 完整尝试 9 写入、8 查询；26 次模型调用，无自动重试 |

原轮最多 40 次，对照轮上限设为剩余额度 37；三轮实际合计 29 次生成请求。模型目录另有一次 GET，不计生成调用。两轮结果分开保存，没有拿新结果覆盖超时记录。

最小探针同时改变了输入和 Token 上限，不能单凭它归因。完整抽取对照中 P-E1 从超时变为收到响应，但关闭思考后仍有 3 次超时。**只能确认服务可达且响应不稳定，不能确定服务端超时根因，也不能宣称关闭思考解决了问题。**

当前 R 仍是范围精确匹配，**BGE 调用 0 次**，不是 Embedding 检索端到端验收。没有运行正式 validation/test、Graphiti 对照或原 64 消息/48 查询全量评测。

## 3. 写入全部结果

以下是关闭思考对照轮。请求执行成功和语义正确分别判断。

| ID | 原文内容 | 执行 | 观察到的问题 / 已覆盖能力 |
| --- | --- | --- | --- |
| P-E1 | 喜欢 Python、Go、Rust | 422，失败 | 三种语言及类型抽取正确，但三条 `time:null` 不符合 TimeAnnotation 对象契约；整批未入库 |
| P-E2 | 喜欢吃水果苹果 | 422，失败 | 抽取请求 ReadTimeout，没有模型响应，无法评价苹果分类 |
| P-E3 | 依然喜欢三种语言 | 422，失败 | `time:null` 同类校验失败；不能评价重复归并能力 |
| J-E1 | 星河-01截止日09-10 | 422，失败 | `context:["project","星河-01项目"]` 少一层数组，不符合领域二元组列表 |
| J-E2 | 更正截止日为10-15 | 422，失败 | context 返回对象列表；另外语义抽成“我更正了关于/撤回关于截止日期”，把新日期放进有效开始日，未形成正确的截止日事实 |
| J-E3 | 我参与项目，项目用Go开发 | 422，失败 | 主体与关联方向可辨，但 context 返回 key/value 对象列表，time 为 null；两条关系都未入库 |
| T-E1 | 01-01至03-31居住杭州 | 200，完成 | 一条居住事实，日期闭区间正确，来源/提交/图谱投影有记录 |
| T-E2 | 迟到补充04-01至06-30上海居住 | 422，失败 | 把 session_id `temporal` 当项目；context 结构不符。把居住状态拆成“搬到了上海”和“居住到某日”，未形成预期状态变化 |
| T-E3 | 条件成立才计划12月搬北京，尚未搬 | 200，完成 | 保存计划与当前未搬陈述，条件/模态保留；但计划目标月份被填成确定 valid_from/to，不能据此判定时间语义正确 |

合计：**2 次写入完成，7 次失败（6 次结构校验失败、1 次传输超时）**。独立库保留全部 9 条原文、3 条记忆、3 个初始版本；没有成功的 merge/correction/state_change，本轮不能为这些能力给出真实模型通过结论。

## 4. 查询全部结果

| ID | 问题 | 执行 / 回答 | 归因与评价 |
| --- | --- | --- | --- |
| P-Q1 | 我喜欢哪些编程语言？ | 200，模型 UNKNOWN，无证据 | 上游两次语言抽取均未入库；用户目标未达到，不能算正确拒答或直接归责 R |
| P-Q2 | 我喜欢吃什么水果？ | 422，失败 | interpret 超时；苹果写入也已失败，类型与查询结果均未验证 |
| J-Q1 | 星河-01什么时候截止？ | 200，模型 UNKNOWN，无证据 | 上游未入库；另有独立解析错误：subject=我、relation=查询、object=项目，而不是项目的截止日期 |
| J-Q2 | 我参与的项目用什么语言开发？ | 422，失败 | wants_association=true，但 context 格式非法，图路径尚未执行；上游关系亦未保存 |
| T-Q1 | 02-15住在哪里？ | 200，模型 UNKNOWN，无证据 | **本应有杭州证据**。写入关系“居住在”，解析关系“居住”，精确匹配未召回；不是时间资格不足 |
| T-Q2 | 05-15住在哪里？获知截止07-15 | 200，模型 UNKNOWN，无证据 | 与预期未知表面一致；迟到上海事实根本没写入，不能用此宣称未来证据隔离通过 |
| T-Q3 | 同问05-15，获知截止10-01 | 200，模型 UNKNOWN，无证据 | 迟到证据写入失败，且仍有“居住/居住在”匹配缺口；未通过双时间结果验证 |
| T-Q4 | 计划搬哪、什么条件？ | 200，UNKNOWN，确定性回退 | 已存关系“计划”，解析“计划搬到”，无候选；answer 又超时，独立标为 answer_timeout，不算模型回答成功 |

合计：**6 次查询执行完成、2 次失败；完成的 6 次均为 UNKNOWN，5 次由模型返回、1 次回退，均没有答案证据。** 不能把 HTTP 200 当查询正确率，也不能据此计算“高正确拒答率”。本轮没有成功的带引用答案或多跳答案。

### T-Q1 的只读边界核对

读取真实提交的数据库快照，用原 QueryNeed 重跑本地候选匹配，候选数仍为 0。对可见杭州事实直接调用既有 T.qualify，结果为：

```text
stored relation = 居住在
interpreted relation = 居住
candidate_count = 0
valid_on = 2026-02-15
qualification = supported / explicit_valid_time_covers_day
```

这项检查没有替换模型预测或改写实验答案，只确认失效边界在 **S 关系表达 → R 精确匹配**。记录见 `no-thinking/T-Q1-boundary-analysis.json`。

## 5. 模块归因与下一步方案

| 主责边界 | 精确位置 | 证据与建议 |
| --- | --- | --- |
| I 服务传输 | `adapters/model.py:44` | 共5次超时；保留错误类型和未知用量，单独验证服务稳定性，不往业务层追加重试 |
| S 模型输出契约 | `semantic/remote.py:18`、`:37` | 直接暴露领域 tuple/context、TimeAnnotation 形状，真实输出屡次不符。建议 S 拥有简单的模型输入输出 DTO，并在此唯一边界转换成领域对象；保留领域不变量，不全面放宽 Schema |
| S 输入信息 | `semantic/remote.py:47` | source 整体传给模型，会话 ID 被误用为项目。建议只提供抽取所需文本与时钟，来源/会话标识本地绑定，不能成为业务语义依据 |
| S 事实表达与时间角色 | `semantic/remote.py:23` | 更正行为替代了被更正事实；截止日/计划目标时间混入有效时间。需要把事实内容、变化意图、时间角色在任务契约中分清；不是修改已有 gold |
| S/R 语义匹配 | `retrieval/search.py:15`、`:21`；`semantic/remote.py:69` | 开放自然语言关系与严格字符串过滤不兼容。建议归一实体/关系身份，语义相似度只召回候选，项目/模态/条件/时间仍由各自模块负责；不要仅硬编码“居住=居住在” |
| A/T 获知截止接口 | `application/query.py:30` | 当前使用 request.known_as_of，未采用模型 QueryNeed.known_as_of；本轮明确传入结构化截止。只在自然语言中提出截止的行为仍需单独约定/验收 |
| M/G | 既有模块未修改 | 仅真实覆盖新增和投影，重复/纠错/两跳因上游失败没有非空结果，不据此判定这些模块正确或错误 |

推荐下批先做 **S 模型契约与领域契约的解耦**，再做 **S/R 的统一关系身份与候选召回边界**。先用本次原始响应离线回放，再讨论下一轮真实调用。M/T/G 和 SQLite 不因这次失败整体推倒重写。

本报告只提出后续设计；没有在看到失败后修改本轮提示词、领域规则或恢复失败写入。

## 6. 调用量、性能和费用

| 轮次 | 生成调用 | 有 usage 的输入/输出 Token | usage 未知调用 | p50 / p95（秒） |
| --- | ---: | ---: | ---: | ---: |
| 原配置 | 2 | 未知 / 未知 | 2 | 60.249 / 60.289 |
| 最小探针 | 1 | 23 / 5 | 0 | 0.906 / 0.906 |
| 关闭思考对照 | 26 | 15,908 / 3,752 | 3 | 4.580 / 60.217 |
| 合计 | **29** | **15,931 / 3,757** | **5** | 不混合不同轮次给性能结论 |

Token 合计仅是服务返回的已知部分，共19,688，不是全部调用的完整用量。超时不意味着服务端没有消耗 Token；**费用未知，不填0**。没有确认单价或查询账单。p50 为中位数，p95 为 nearest-rank；包含超时等待，样本很小，不用于稳定性能结论。

对照轮 26 次调用为 extract 9、compare 3、interpret 8、answer 6。传输/JSON 层23次成功不等于Schema或语义成功；3次ReadTimeout，分别发生在P-E2抽取、P-Q2问题理解、T-Q4回答。

## 7. 运行机制与离线验收

- 12 项新增适配器测试 + 前四批149项 = **161 passed / 1 条既有 Starlette 弃用警告**；未重跑整个旧包。
- 实际本机 HTTP 及远端 Qwen；17个对照轮运行均留下事件，按 Last-Event-ID 续读与已保存序号一致。
- T-E1 成功请求重复提交：复用原 run_id，Qwen 调用数不增加。真实回答超时以 answer_timeout + fallback 保留，没有伪装成功模型输出。
- 原始轮两次失败同样保存原文、错误和SSE；本轮没有通过模型伪造成功故障场景。
- 166个已存在的旧包/前端源码/验收数据/旁路标注文件哈希未变。新核心已有文件只改 adapters/model.py；M/T/R/G/A/API 与第四批保持一致，新文件另行新增。
- 临时本机测试服务已关闭；用户现有服务、库和前端未重启或切换。
- 未做浏览器视觉验收、真实Embedding检索、非空多跳/修订/双时间成功对照、人工批准的准确率评分。

## 8. 查收与复现

报告之外，原始工件位于 `runs/next-batch5-20261105T115351Z/`（本地 runs 目录，不是远端发布）：

- `summary.json`：调用、Token、执行结果及全部回答摘要。
- `results.json`、`P-E1.json`、`P-E2.json`：原配置失败及15个未执行项。
- `minimal-probe/`、`service-probe.json`：最小服务探针。
- `no-thinking/results.json`：17个实际尝试的逐项结果。
- `no-thinking/<case-id>.json`：原文/问题、结果、错误、实际阶段事件；对应 `.sse.txt` 为续读。
- `calls/`、`no-thinking/calls/`：请求体、原始响应体、usage/耗时；超时没有响应文件。
- `no-thinking/memory.sqlite3`、`memory.runs.sqlite3`：独立事实库与运行日志。
- `frozen-config.json`、`no-thinking/frozen-config.json`：各轮模型参数及代码/数据哈希。
- `pytest.xml`、`preservation.json`、`source-before/`：测试、资产核验、改动前新核心快照。

离线测试：

```powershell
.venv\Scripts\python.exe -X utf8 -m pytest tests/test_next_remote.py tests/test_next_runs.py tests/test_next_evidence_answer.py tests/test_next_temporal_views.py tests/test_next_storage_boundary.py tests/test_temporal_memory_next.py -q
```

真实脚本默认不执行，必须显式传 `--execute-live`，指定新目录，可用 `--disable-thinking` 和 `--max-requests` 限制本轮。不要复用已有实验目录，不要把运行脚本当不收费的报告查看工具。
