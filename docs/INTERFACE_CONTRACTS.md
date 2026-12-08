# TemporalMemory 独立后端接口与模块契约

当前契约包 **1.5.0**，独立后端实现版本 **0.2.0a1**。本版增加 `EvaluationReport` 独立评分协议。排队取消 API 和 `cancelled` 运行终态沿用 1.4.0。1.3.0 的批量文件和回执继续使用 `next-source-batch-v1`。

本文说明 `temporal_memory_next` 当前实现的接口、责任边界与兼容范围。代码与导出快照须一致。真实服务验收和模型准确度另行记录。旧 `temporal_memory`、旧前端接口及实验协议继续冻结。[OpenAPI](contracts/v1.5.0/openapi.json) · [版本及哈希清单](contracts/v1.5.0/manifest.json) · [变更说明](contracts/v1.5.0/RELEASE_NOTES.md)

## 1. 版本范围与事实来源

`0.2.0a1` 标识独立后端的当前实现。根 `pyproject.toml` 和 `frontend/package.json` 的项目版本仍为 `0.1.0`。`1.5.0` 是本组接口快照的版本，各内部协议独立编号。

| 边界 | 当前标识 | 主要含义 |
| --- | --- | --- |
| 契约集合 | `1.5.0` | 本目录 OpenAPI、Schema 和协议组合 |
| 批量来源文件 | `next-source-batch-v1` | 来源 JSONL、公开浏览元数据和逐行导入回执 |
| 独立后端软件 | `0.2.0a1` | `temporal_memory_next.__version__` 与健康接口 |
| HTTP 外层 | `next-api-v1` | 请求、响应、错误封装 |
| 运行 | `next-runs-v2` | 按 write/query 分型的结果及结构化错误 |
| 澄清决议运行 | `next-runs-v3` | resolve 运行记录所选目标、处理时刻和结果 |
| 阶段事件 | `next-events-v2` | 真实步骤、提案关联与恢复游标 |
| 语义任务 | `next-semantic-v4` | 时间依据、结构化条件、版本目标、只读回答上下文 |
| 写入结果 | `next-write-v4` | 原文、逐提案进度、已提交与待处理项 |
| 查询证据 | `next-evidence-v7` | 直接来源、依赖链、预算与冻结证据页 |
| 读取视图 | `next-read-view-v4` | 按获知截止恢复各段采用值、直接来源和修订链 |
| 工程观察 | `next-observation-v1` | 实际调用跨度及输入输出产物 |
| 架构声明 | `next-architecture-v1` | 声明的模块及依赖，非执行记录 |
| 独立评估 | `next-independent-scoring-v1` | 指标分母、能力、执行结果和缺失观察。[评分报告 Schema](contracts/v1.5.0/EvaluationReport.schema.json) |
| 评测摘要 | `next-result-summary-v1` | 版本、记忆、来源三个单位的引用计数 |

v1 运行保留 `next-runs-v1`，没有显式协议标签的旧事件读取为 `next-events-v1`。v1 运行无论已完成还是尚未完成，均原样只读保留；查询归档不会继续执行它。读取旧记录不会将其结果解释为新协议，也不会改写归档 JSON。

## 2. 模块责任与流向

| 边界 | 主责 | 不在该边界重新执行的判断 |
| --- | --- | --- |
| HTTP / 前端 | 输入输出映射、操作和状态展示 | 不从原文重新抽取范围，不决定记忆状态 |
| A 应用 | 用例顺序、阶段事件、证据组织、最终回答资格 | 不自行生成修订规则或第二套时间算法 |
| S 语义 | 抽取、比较、问题理解、候选绑定、答案措辞 | 不提交数据库，不决定最终修订 |
| T 时间 | 时间提案归一、事实资格、路径时间相容 | 不决定纠错、撤回或最终回答措辞 |
| M 记忆 | 身份、范围、修订、来源聚合、可见版本 | 不调用模型，不依赖 HTTP |
| R 检索 | 候选、排序、范围与截断信息、绑定引用检查 | 不把候选视为最终事实 |
| G 图谱 | 已提交视图投影与有限路径 | 不持有第二份事实库，不独立纠错 |
| I 适配 | SQLite、模型传输、运行日志和观察产物 | 不追加业务提示或修正语义提案 |
| E 评估 | 通过公开用例运行及独立汇总 | 不向在线链路注入 gold 或修改预测 |

```mermaid
flowchart TD
    UI[现有前端] --> HTTP[HTTP 输入与响应契约]
    HTTP --> A[A 应用用例]
    A --> SAVE[I 原文留存]
    SAVE --> EX[S 抽取 / T 时间归一]
    EX --> R[R 候选召回]
    R --> M[M 身份与比较必要性]
    M --> COMP[A 调度 S 必要时比较]
    COMP --> DECIDE[M 修订裁定]
    DECIDE --> COMMIT[I 事务提交]
    COMMIT --> RESULT[写入结果与阶段事件]
    A --> Q[S 问题理解 / T 查询时间归一]
    Q --> CLARIFY{参数是否明确}
    CLARIFY -->|否| GAP[需要澄清 / 不检索不回答调用]
    CLARIFY -->|是| VIEW[M 截止前可见版本]
    VIEW --> RECALL[R 召回 / S 绑定版本]
    RECALL --> EVIDENCE[A 适用性 / T 时间资格]
    RECALL -->|绑定需要关联| G[G 有限路径]
    G --> EVIDENCE
    EVIDENCE --> ANSWER[S 根据 AnswerContext 表述]
    ANSWER --> CHECK[A 引用检查或确定性回退]
    RESULT --> UI
    GAP --> UI
    CHECK --> UI
    UI -->|独立 GET| BROWSE[A 浏览 / M 视图 / G 投影]
```

模型 JSON 的结构验证位于 S；时间提案归一位于 T；最终修订约束位于 M；提交时引用与事务完整性位于 I。这些检查解决不同问题。图刷新是独立读取，写入运行不再包含 `graph_projection` 成功或失败。

## 3. HTTP 路由

基础路径为 `/api/rebuild`，用于本机独立后端。正式主入口切换不由本契约版本自动触发。

### 3.1 请求约定

- JSON 对象不接受未知字段；文本和问题不能为空。
- 标识符不能为空，不能包含空白以及 `/`、`\`、`?`、`#`、`%`。
- HTTP 时间戳使用带时区的 ISO 8601，例如 `2026-04-02T12:00:00Z`。无时区时间、数字时间戳和非法日期为 `422`。
- `valid_on` 是事实查询日期；`known_as_of` 是获知截止时刻。二者不能互换。
- 消息的 `message_at`、`known_at` 及问题的 `reference_at` 省略时使用该运行的创建时间；省略 `known_as_of` 表示未额外限定获知截止。

### 3.2 会话与运行

| 方法与路径 | 请求 | 成功响应 | 其他状态 |
| --- | --- | --- | --- |
| `GET /health` | 无 | `200 HealthResponse`：版本、后端、模型模式、观察开关 | 服务外层错误 `500` |
| `POST /sessions` | `SessionCreate`：可选 `session_id` | `200 SessionResponse`，省略 ID 则生成 | 输入错误 `422` |
| `GET /sessions` | 无 | `200 SessionListResponse` | `500` |
| `GET /sessions/{id}` | 会话 ID | `200 SessionResponse` | 不存在 `404` |
| `POST /sessions/{id}/messages` | `MessageCreate` | 终态 `200 RunResponse`；仍执行 `202 RunResponse` | 输入 `422`、幂等冲突 `409` |
| `POST /sessions/{id}/queries` | `QueryCreate` | 终态 `200 RunResponse`；仍执行 `202 RunResponse` | 输入 `422`、幂等冲突 `409` |
| `GET /sessions/{id}/clarifications` | 已登记的会话 ID | `200 ClarificationListResponse`，含待处理与已处理条目 | 会话不存在 `404` |
| `POST /sessions/{id}/clarifications/{proposal_id}/resolve` | `Resolution`，必填 `Idempotency-Key` | 终态 `200`、执行中 `202`，返回 resolve 运行 | 条目不存在 `404`、输入 `422`、冲突 `409` |
| `GET /sessions/{id}/evidence-pages/{cursor}` | 当前证据页的 `next_cursor` | `200 EvidencePackage`，保存的后续页 | 无此会话或续页 `404` |
| `GET /runs/{run_id}` | 运行 ID | `200 RunResponse`，含现有事件与结果 | 不存在 `404` |
| `POST /runs/{run_id}/cancel` | 排队运行的 ID | `200 RunResponse`，同一取消回执可重复取得 | 不存在 `404`、已运行或已结束 `409` |
| `GET /runs/{run_id}/events` | `after` 或 `Last-Event-ID` | `200 text/event-stream` | 不存在 `404`、非法游标 `422` |

写入和查询支持查询参数 `wait`，默认 `true`。`wait=false` 不等待任务完成，但如果请求返回时运行已经终结，仍可返回 `200`。提交会登记会话；只读浏览要求会话已登记。通过 Python 直接构造的测试库不会自动成为 HTTP 会话目录，测试应显式注册会话。

消息请求示例：

```http
POST /api/rebuild/sessions/demo/messages?wait=false
Content-Type: application/json
Idempotency-Key: message-demo-001

{
  "source_id": "source-demo-001",
  "text": "2026-04-01，我观察到自己住在杭州。",
  "message_at": "2026-04-02T12:00:00Z",
  "known_at": "2026-04-02T12:00:00Z"
}
```

一个排队中的响应示例：

```json
{
  "api_protocol": "next-api-v1",
  "run_protocol": "next-runs-v2",
  "kind": "write",
  "run_id": "run-example",
  "session_id": "demo",
  "run_state": "queued",
  "created_at": "2026-04-02T12:00:00Z",
  "updated_at": "2026-04-02T12:00:00Z",
  "events": [],
  "result": null,
  "error": null
}
```

自然语言查询请求示例：

```json
{
  "question": "截至2026年4月2日已知的信息，能确定我在2026年4月1日住在哪里吗？",
  "reference_at": "2026-04-02T12:00:00Z",
  "known_as_of": "2026-04-02T12:00:00Z"
}
```

自然语言不需要预先改写为结构化语法。S 产生查询需求，T 完成日期归一；缺少历史日期等参数时返回 `needs_clarification`，不自行填入一个日期。查询意图缺参数时，用户补充问题后提交新的查询。写入时保留的待处理提案有独立确认流程。

### 写入提案确认与忽略

`GET /sessions/{id}/clarifications` 返回 `deferred.proposal`、原文片段、`deferred.reason`、`candidates` 和 `status`。初始状态为 `pending`。客户端从候选读取 `memory_id`、`version_id`、`expected_version_id`（该记忆决策时的最新追加版本），确认时按下面的字段名提交。

```json
{"action":"confirm","target_memory_id":"memory-example","target_version_id":"version-segment-head","expected_version_id":"version-log-head"}
```

忽略使用 `{"action":"ignore","reason":"用户选择放弃此提案"}`。两种操作均须提供请求键。使用原键和原内容可取回同一次决议运行；同键不同内容返回 409。目标失效、竞争确认或已经处理的条目产生 `clarification_conflict`，已结束的决议冲突返回 409，并由 `Location` 指向可复核的运行。成功响应的状态为 `confirmed` 或 `ignored`。

### 3.3 记忆、来源与图谱读取

| 方法与路径 | 查询参数 | `200` 响应 | 不可用情况 |
| --- | --- | --- | --- |
| `GET /sessions/{id}/memories` | 可选 `known_as_of`、`valid_on` | `BrowseResponse`：records、qualifications、读取范围 | 会话不存在 `404`；参数非法 `422` |
| `GET /sessions/{id}/graph` | 同上 | `GraphResponse`：graph、qualifications、读取范围 | 同上 |
| `GET /sessions/{id}/sources/{source_id}` | 可选 `known_as_of` | `SourceResponse`：完整原文和来源时间 | 不在该会话或截止前不可见 `404` |
| `GET /sessions/{id}/memories/{memory_id}/versions` | 可选 `known_as_of` | `VersionsResponse`：截止前可见版本链 | 没有可见版本或不在会话 `404` |

例如：`GET /api/rebuild/sessions/demo/graph?valid_on=2026-04-01&known_as_of=2026-04-02T12%3A00%3A00Z`。

浏览返回视图及资格说明，不意味着每张卡片都已通过严格历史资格。前端必须同时读取 `qualifications`。查询选择、记忆浏览和图谱浏览使用同一记忆视图与时间规则，图谱请求失败只影响该次图刷新，不将已经成功提交的消息改判为失败。

### 3.4 工程观察

| 方法与路径 | 响应与意义 |
| --- | --- |
| `GET /diagnostics/architecture` | 模块、声明依赖、`kind=declared_architecture`；不是执行轨迹 |
| `GET /diagnostics/kedro` | Kedro-Viz 对比用展示数据；不是生产工作流调度 |
| `GET /runs/{id}/observations` | 实际跨度、父子关系、状态、产物引用及模型调用信息 |
| `GET /runs/{id}/artifacts/{sha256}` | 属于该运行跨度的原始 JSON 产物；结构随任务变化，不自动升级 |

观察接口中 `running` 的跨度在终态运行下展示为 `incomplete`，不补造结束时间。未启用观察时返回空跨度；空记录不等于未执行。产物不存在或不属于该运行返回 `404`。

`/openapi.json`、`/docs` 是 FastAPI 的接口说明入口；前端 `/` 和 `/diagnostics/kedro` 的静态页面仅在相应构建目录存在时挂载。

## 4. 运行状态、业务结果与错误

`RunResponse` 按 `run_protocol` 与 `kind` 判别：v1 保存旧 write/query 记录，v2 承载 write/query，v3 承载 resolve。前端不能把所有结果当成一个包含任意字段的对象。

| 维度 | 值 | 解读 |
| --- | --- | --- |
| `run_state` | queued / running / completed / failed / interrupted / cancelled | 整个运行是否执行和终结 |
| 写入 `result.status` | completed / partial / needs_clarification / incomplete | 原文、提案和提交的业务进度 |
| 查询 `result.status` | supported / partial / unknown / conflicting / unsupported / needs_clarification | 证据裁定，不是 HTTP 状态 |
| `answer_mode` | model / fallback / clarification | 模型表述、确定性回退、无需回答调用的澄清 |

合法请求进入运行后，即使模型超时或提交失败，终态 POST 仍返回 **200 + failed RunResponse**。`422` 只表示 HTTP 输入不符合契约；不能把模型输出校验失败伪装为用户的 HTTP 输入错误。

写入结果保留 `source`、`source_saved`、原始 `proposals`、`comparisons`、已采用 `changes`、成功 `commits`、`deferred` 和 `pending_proposal_ids`。`proposal_progress` 按原提案顺序区分 committed、failed、pending、needs_clarification 和 already_supported。旧 v3 写入只提供其原有字段。例如第一条提案提交成功、第二条提交失败时：

- `run_state=failed`，`error.stage=commit`，`error.proposal_id` 指向第二条。
- `result.status=partial`，成功提交仍在 `commits` 中；第二条和未执行提案保留在 `pending_proposal_ids`。
- 未产生任何成功提交的执行失败使用 `incomplete`；已留存原文仍可复核。
- 正常完成但有业务歧义的写入可以是 `completed + needs_clarification`；业务澄清不是模型或程序异常。

错误统一使用 `OperationError`：`code`、`stage`、`message`、可选 `proposal_id`。HTTP 输入错误额外包含 `issues`。例：

```json
{
  "api_protocol": "next-api-v1",
  "error": {
    "code": "request_invalid",
    "stage": "request",
    "message": "Request fields are invalid.",
    "proposal_id": null
  },
  "issues": [{
    "location": ["body", "known_at"],
    "code": "timezone_aware",
    "message": "Input should have timezone info"
  }]
}
```

模型回答失败可以产生 `completed` 的运行以及 `answer_mode=fallback` 的查询结果；其 `answer_error` 和真实失败阶段事件仍保留。未知答案与执行错误分开统计。

## 5. SSE、步骤身份与重复提交恢复

事件包含 `event_protocol`、`run_id`、单调 `sequence`、`step_id`、`proposal_id`、`stage`、`status`、`occurred_at`、`artifact_ids`、`error`。[RunEvent Schema](contracts/v1.5.0/RunEvent.schema.json)

同一次步骤开始和结束共享 `step_id`；同一阶段对不同提案执行时具有不同步骤 ID，通过 `proposal_id` 关联。运行总事件及旧记录可能没有步骤 ID。阶段开始在实际工作前发出，完成在工作成功之后发出；未调用的模型比较和无需执行的查询步骤使用 `skipped`。

```text
id: 12
data: {"event_protocol":"next-events-v2","run_id":"run-example","sequence":12,"step_id":"step-example","proposal_id":"source-demo-001:p1","stage":"commit","status":"started","occurred_at":"2026-04-02T12:00:01Z","artifact_ids":[],"error":null}

```

SSE 使用默认 `message` 事件，`id` 等于 `sequence`，没有另加 `event:` 名称。客户端按序号去重，只在收到事件后推进对应步骤。

1. 首次订阅可传 `after=0`，恢复时传最后已处理的序号。
2. `Last-Event-ID` 存在时优先于 `after`；只返回严格大于游标的事件。
3. `: waiting` 是保活注释，不是业务步骤。新协议终态运行推送完现有事件后关闭连接；旧协议归档只发送已保存事件并关闭，即使旧状态仍是 queued/running，也不会等待或重新执行。
4. 得到运行 ID 后，刷新和断线只使用 GET 结果与 SSE 恢复；不得再次 POST 相同消息。
5. 如果提交已到后端但响应丢失，应使用**原请求体和原幂等键**重试提交以取回同一运行；不得生成新键。

`Idempotency-Key` 的作用域为 `(session_id, kind, key)`。写入未传请求键时可使用 `source_id` 作为键；两者均没有时不承诺跨请求去重。相同键、不同规范化请求体返回 `409 request_key_payload_mismatch`。失败或中断运行也不会因重试同一个键自动重新执行。

排队中的 write/query/resolve 运行可以取消。原子状态更新决定由执行者开始还是由请求者取消。`cancelled` 表示用例未开始，`result/error` 均为空。取消提交唯一的 `stage=cancel, status=completed` 事件。SSE 在该终态关闭，并继续支持最后事件游标。正在执行、已完成、已失败或已中断的运行收到取消请求时返回 `409 run_not_queued`。v1 归档保留原状态词表。[队列与保留规则](validation/next/WAVE3_STABILITY.md)

**硬中断限制：**记忆 SQLite 与运行日志是不同事务边界。本实现不宣称跨两库 exactly-once。如果记忆提交后、进度落盘前进程退出，启动时只将未终结运行标记为 `interrupted`，不自动重放模型、不补造完整结果。此时应读取实际记忆、来源和版本核对；换新键重发之前需要明确其业务目的。

## 6. 五个语义任务

S 与模型传输分离。I 记录 HTTP、响应结束原因、JSON、调用次数、Token 和耗时；S 解释任务 DTO。当前语义协议为 `next-semantic-v4`，运行时默认提示为 `next-semantic-prompts-v4.2`。契约包 1.5.0 的清单记录了该快照使用的 v4 提示，回放时可按版本选择。当前传输不自动重试，缺单价时费用为未知。

| 任务 | 输入边界 | 输出与后续主责 |
| --- | --- | --- |
| extract | 原文 `text`、参考消息时间 `message_at` | `ExtractionResponse`；本地绑定来源 ID、引用偏移，T 归一时间，形成 `MemoryProposalBatch` |
| compare | 一个提案与已召回候选 | `ComparisonResult`：relation、target_memory_id、可选 target_version_id、same_identity、reason；M 决定操作 |
| interpret | 用户问题、reference_at | 模型 `ModelQuery`，经 T 转为 typed `QueryNeed` 或澄清缺口 |
| bind | 问题、QueryNeed、截止前可见候选版本与内容 | `QueryBinding`：直接版本、1–2 条事实的路径提案、gaps；R/G/A/T 后续核验 |
| answer | 问题、只读 `AnswerContext` | `AnswerDraft`：text、version_citations；不输出或裁定 status |

`interpret` 仅在问句用单一具体类别名词限定所问对象时填写 `object_type`，证据层按该值精确匹配。仅用动作限定范围时，`object_type` 为 `null`，动作保存在 `relation` 中。`bind` 逐项结合动作与候选对象的含义，选出跨类型的相关记忆。

`bind` 只在 `gaps` 中记录妨碍回答的证据缺口。相关候选已选全且能回答所问内容时返回 `[]`。`answer` 对 `supported` 且没有适用限制的事实或偏好直接作答。有缺口、冲突、条件、模态或时间限制时，简述其对答案的影响。

`explicit_intent` 是更新意图的唯一入口，取 add/correct/change/withdraw 或空。比较任务不再有第二个 `intent` 字段；关系标签和意图都不是已执行的数据库操作。模型可以提议目标，但身份、范围、条件、模态和修订约束仍由 M 裁定。

抽取输入不包含实验 gold。程序绑定来源 ID 和会话 ID。S 绑定只能选择 R 返回的候选。R 默认按结构范围和词面得分排序，可用 `embedding.embed(texts)` 对词面短名单做向量重排。写入与点查分别受 `write_limit` 和 `candidate_limit` 限制，均默认 50。自然语言列表请求枚举可见范围的全部候选，A 另按证据预算组织回答页。

`visible_count` 记录传入检索的可见版本数，`returned_count` 记录本阶段交出的候选数。开放召回发生截断时 `matched_count=null`，此时 `truncated=true`、`enumeration_complete=false`。完整召回经 S 绑定后，`matched_count` 可说明做适用性检查前的直接绑定数。结构化精确读取能计算已匹配总数，受限读取也保留该数。候选得分由 R 使用，身份判定归 M，时间资格归 T。[Wave 2 规模与替换验收](validation/next/WAVE2_SCALE.md)

M 按结构化字段比较提案和候选。`context` 中的 `usage`、`purpose`、`用途` 表达同一个用途角色，字段值、项目名称和其他角色按原值比较。完整身份比较要求两侧全部限定一致，范围查询只检查所要求的角色。正常新增的兼容候选可以作为比较依据，撤回则须定位原命题。适用范围只有条件缺失与否这一项差异时，兼容建议保留待澄清。该阶段发布的公开类型见契约包 1.0.0。[M 行为与验收](validation/next/MEMORY_IDENTITY_V1.md)

M2 使用现有断言字段保存同一会话用户的直接项目身份声明，关系为 `project_alias`，极性分别表达同名与明确不同。双方原名、引用及获知时刻随版本保留。R 将明确的查询范围用于候选预算；跨名检索采用当时可见且有直接来源支持的身份。M2 当时使用提示 `next-semantic-prompts-v3`。[别名判定与验收](validation/next/PROJECT_SCOPE_RECALL_V1.md)

M3 在已经判定可以归并后，检查这条消息是否已经直接支持被采用的值。命中时保留提案、比较、版本 ID 和跳过提交事件。独立消息的确认仍可提交。针对既有记忆的变化携带 `expected_version_id`，并发更新导致目标改变时，本次 ChangeSet 回滚，提交步骤报告 `commit_failed` 并记录 `target_version_changed`。同一消息此前已经提交的 ChangeSet 仍可追溯。[案例与验收](validation/next/SOURCE_REVISIONS_V1.md)

M4 将修订的段头与全记忆的并发锁分别记录。在同一个获知视图中，S 可提议 `target_version_id`，M 检查该版本是对应段可见的头。只有记忆 ID 的显式当前段目标仍可使用。多段歧义、过期版本和跨会话目标进入澄清。I 提交时核对 `expected_version_id`，并将 `target_version_id` 与全日志前驱 `previous_version_id` 保存在新版本上。更正早期段不会覆盖当前段，直接来源只引用该次选中值的依据。[双时间对照](validation/next/GATE1_DESIGN_REVIEW.md#历史段的双时间对照)

条件 `null` 表示未说明；`state=unconditional` 仅用于原文明确无条件；`state=conditional` 保留 `basis` 与可空的 `proposition`。明确状态的依据是原文连续片段。命题按 `subject/predicate/object/polarity/time_scope/project_scope` 比较。无法可靠归一时保留原片段。旧档的字符串条件以其已记录的形式读取。计划中陈述了前提，并不足以支撑前提已满足或计划已执行的回答。

## 7. 时间角色、精度与依据

模型 `content.time` 是可空的提案数组，不直接输出持久化的 `TimeAnnotation`。每项包括：

| 字段 | 含义 |
| --- | --- |
| role | observed / valid_from / valid_to |
| value | 提议的值，仍保留模型原始精度 |
| precision | day / instant / month / unknown |
| basis | 该断言 quote 内的连续时间原文 |
| role_basis | 可选。日期在片段中重复出现时，定位原文中赋予起止角色的具体表述。 |

例：

```json
{
  "role": "observed",
  "value": "2026-04-01",
  "precision": "day",
  "basis": "2026-04-01"
}
```

T 的单一转换入口产生 `observed_on=2026-04-01`，不生成午夜 `observed_at`，也不生成 `valid_from` 或 `valid_to`。新精确观察时刻必须带时区；事实有效边界只接纳受支持的日级依据。

目前支持 ISO 日期、中文年月日和“今天/昨天”等已实现表达。月份或未知精度保留原文、claims 和 `unknown_boundary`，不展开为月初月末。重复角色、值与依据矛盾、反向区间等非法输入失败。若 valid_from 误用了消息日期或起止角色缺乏原文依据，保留提案与诊断告警，受影响的有效边界留空。目标时间使用独立 `target_time`；“2026年12月”可以只保留 expression，不能据此创建计划断言的有效区间。

**依据匹配不等于角色语义被证明。** 程序能确认时间短语来自原文、支持的时间值匹配、精度没有被伪造；不能据此断言模型将日期归为观察、属性值或真实有效边界的判断一定正确。截止日期作为 object 与事实开始日期的区别仍需语义和实验验收。

QueryNeed 对外提供 `date` 类型的 valid_on、带时区 known_as_of 和 clarification_gaps。历史模式缺日期、含糊日期、没有时区的截止时刻、latest_known 同时指定历史日期等情况在 S→T 边界形成澄清，A 不再重新解析字符串或悄悄改换查询方式。

HTTP 请求明确提供获知截止、自然语言又解析出截止时，A 取两者较早值；模型解析不能放宽调用方限定的可见范围。该截止在候选召回和版本绑定之前生效。

时间含义保持如下：

- `SourceMessage.message_at`：消息所处时间；可用作相对表达参考。
- `SourceMessage.known_at`：系统获知这条来源的时间。
- `MemoryVersion.recorded_at`：处理并记录修订的时刻。
- `observed_on/observed_at`：明确观察日期/时刻，不等于事实区间。
- `valid_from/valid_to`：有依据的事实有效边界，沿用日级闭区间规则。

`known_as_of` 按来源 `known_at` 及版本依赖控制可见性，不按批量导入或处理的 `recorded_at` 裁掉历史来源。迟到纠错可以改变现在对过去的认识，但不能进入较早的获知截止。普通回忆允许无日期的记忆。`latest_known` 的普通关联路径返回 `known_association_only`，只说明在截止时刻可见各项关系。严格共时需要日期，并由 T 验证所有边；一条边明确不适用时，整条路径不适用。未知端点仍按未知处理。

## 8. AnswerContext、证据资格与引用单位

模型获得的是经过本地筛选的回答上下文，完整结果仍保留 `EvidencePackage`。

| 上下文字段 | 用法 |
| --- | --- |
| status | 本地裁定的答案资格，模型只据此组织语言 |
| facts | 已通过本次查询资格的记录 |
| witnesses | 已知线索、项目身份依据或冲突陈述；用途由该版本的 qualification.reason 区分 |
| paths | 有来源的关联路径；不是因果或状态连续性的自动结论 |
| qualifications | 按版本列出的资格状态与原因 |
| gaps | 时间、类型、条件、范围或覆盖不足的原因 |
| coverage | 可见/返回范围、截断与完整枚举情况 |
| known_as_of | 实际采用的获知截止 |

完整的 `path_qualifications` 留存在最终 EvidencePackage 中；AnswerContext 传入路径、逐版本资格和缺口，不另复制一份路径资格对象。

回答提案含 `text` 与 `version_citations`。允许引用 facts/witnesses 中已有的版本，必须覆盖全部已选择的事实及跨名回答依赖的 `project_alias_support` 身份版本。其他见证可解释线索或缺口。相抵的 `project_alias_conflict` 影响答案时，返回 `needs_clarification`、双方身份来源和确定性的澄清问题。越界或遗漏必需引用时保留原始提案与错误，返回带来源的回退。引用是否完整与自然语言答案是否忠实于原文分别验收。

最终结果明确分为三个单位：

- `version_citations`：精确版本，支持复核哪次修订。
- `memory_citations`：去重后的聚合记忆，用于定位卡片。
- `source_citations` 取自被引用版本的直接支持来源，按来源 ID 去重。每条 `MemoryView.direct_support` 可定位来源和片段。新值采用时重建这组依据，后续确认在组内追加来源。

浏览资格、图边和路径资格的 `source_ids` 指向相应值的直接来源，两跳路径同时纳入中间事实。审计使用 `MemoryVersion.source_ids`、`MemoryView.source_ids` 和 `EvidencePackage.provenance_sources`；使用量按实际保留的审计原文计。每次修订的 `source_quote` 是触发该变化的连续片段，`start` 包含起点、`end` 排除终点，单位为 Python 字符串索引。读取早期数据时，能识别来源但缺少片段则返回 `quote=null`；直接来源本身无法归属时，查询资格记录 `direct_source_unresolved`，可作为线索，不能独立支持确定回答。

同一条来源可以报告两次不同的明确观察。`source_observation` 保存该次提案给出的日期或时刻，`direct_support[].observation` 随片段返回，独立来源 ID 仍去重。观察时间不会转写为事实开始或结束时间。

同一记忆的两条冲突版本可能对应“2 个版本、1 张记忆卡片、2 个来源”。不能用同名 `citations` 混算这些单位。事实数、去重记忆数、来源数及原文字符量分别记录；不把这些描述统计当作固定预算已通过或证据已经充分的证明。

### 回答证据预算与续页

调用方可在 `QueryCreate.evidence_budget` 指定 `max_versions`、`max_sources`、`max_source_chars`、`max_model_tokens`。R 的 `coverage` 声明候选范围。A 的 `usage` 记录本页版本数、唯一审计来源数、来源字符数以及 `input_token_bound` 与 `reserved_output_tokens`。输入上界用于发起回答请求前的检查；实际 Token 用量以传输记录为准。

超出预算时，A 保留路径的全部事实边与跨名身份依赖。首个回答只依据本页证据，`gaps` 说明预算造成的缺口。`page` 含 `snapshot_id`、`number`、`total_pages`、`eligible_facts`、`omitted_versions`、`next_cursor`。GET 续页按会话读取同一查询已保存的快照，结果为证据包。无法在任何一页呈现的版本列入 `omitted_versions`。

### 批量来源交换

`scripts/next_batch.py` 使用 `next-source-batch-v1`。导入每行是一个公开 `SourceMessage`，含 `session_id/source_id/text/message_at/known_at`。两个时刻均须带时区。客户端先校验每一行，再按 `known_at` 稳定排序调用 A，回执按原输入行号列出结果。`imported_at` 记录导入动作的时钟。相同来源已存在时记录 `source_already_present`，即使先前只保存了原文也不会再次抽取。同 ID 不同内容记作 `source_conflict`。

导出要求一个会话和显式的 `known_as_of`，可另给 `valid_on`。首行是 `kind=browse_metadata`，包含公开 A 返回的记录及资格，后续各行是这些记录引用的不可变原文。重新导入时元数据行记作 `export_metadata`，只有来源行参与写入。逐行 `counts` 与 `write_status_counts` 分别统计传输处理结果与写入业务结果。[文件行 Schema](contracts/v1.5.0/BatchFileLine.schema.json) · [回执 Schema](contracts/v1.5.0/BatchImportReport.schema.json) · [批量用法](guides/GETTING_STARTED.md#批量来源文件) · [Wave 2 验收](validation/next/WAVE2_SCALE.md)

## 9. 归档、回放与评估边界

旧运行结果和事件按各自协议读取。保存为 `next-evidence-v5` 或 `next-evidence-v6` 的回答保留原有引用、正文与读取版本；已有 `next-write-v3` 结果保留当时的写入标签。新字段缺失不代表旧运行执行过此步骤。对 M3 前的独立后端库，浏览不修改文件，首次成功提交版本时在同一事务增加可空列 `source_quote_json` 和 `source_observation`，旧版本保留空值。M4 的可空 `target_version_id` 同样随版本写事务补齐，缺少目标的旧修订沿用当时的当前段。新时间字段有默认值，旧 JSON 可以读入；读取不会重写数据库中旧的时间精度。新输入经过新契约，不通过兼容旧输出形状无限放宽 Schema。

`RecordedResponseAdapter` 严格回放五种**已经归一化的任务结果**，键为 `(task, source_id/proposal_id/question)`；answer 也接受已有问题键。缺记录抛出错误，不继承或回退 Mock。它不是把旧原始模型 JSON 自动升级到新 DTO 的兼容器。

`evaluation.replay` 只查看归档输出，必须明确传入原生产实现版本，并标识 `mode=archived_output_inspection`；它不运行当前算法，也不能被当作修复后的实验成绩。

`evaluation.scorer.score` 保留 v1 摘要入口，统计 `version_citation_count`、`memory_citation_count`、`source_citation_count` 和结果状态。原 V3 评分协议、19 题批准范围、gold、S1–S7 与历史实验按其原协议归档。

`evaluation.scorer.score_suite(references, predictions, *, system, audit)` 接收独立参考与已落盘预测，输出 `next-independent-scoring-v1`。能力、执行和评分结局分别记录。实际存储损害取自写前与写后视图；缺观测或标注的指标保留空值与分母。来源参考可声明为完整或部分，已列充分组的命中和证据精确率分别报告。[评分字段和分母](validation/next/WAVE4_SCORER.md) · [序列化 Schema](contracts/v1.5.0/EvaluationReport.schema.json)

## 10. 工件生成与验收

导出入口为 [scripts/export_next_contracts.py](../scripts/export_next_contracts.py)。它使用临时空库和 Mock 装配，不访问用户数据库、不请求真实模型。

```powershell
# 导出新快照；只有明确修改契约时使用
.\.venv\Scripts\python.exe -X utf8 .\scripts\export_next_contracts.py

# 校验已提交快照与当前代码，出现漂移直接失败，不改文件
.\.venv\Scripts\python.exe -X utf8 .\scripts\export_next_contracts.py --check

# 从快照生成前端类型；修改契约后执行
npm.cmd --prefix frontend run contracts:generate

# 检查类型未漂移，然后编译前端
npm.cmd --prefix frontend run contracts:check
npm.cmd --prefix frontend run build
```

包内包含 `openapi.json`、ExtractionResponse、ComparisonResult、ModelQuery、QueryBinding、AnswerContext、AnswerDraft、RunEvent 的独立 Schema 和带 SHA-256 的 `manifest.json`。前端类型使用锁定的 [openapi-typescript](https://openapi-ts.dev/introduction) 7.13.0 从 OpenAPI 生成；生成产物不应手工维护另一套字段定义。

1.4.0 的故障与运行治理验收见 [Wave 3 记录](validation/next/WAVE3_STABILITY.md)。1.3.0 的规模、替换和批量客户端结果见 [Wave 2 验收](validation/next/WAVE2_SCALE.md)。1.2.0 的领域与 HTTP 验收见 [Wave 1 记录](validation/next/WAVE1_ACCEPTANCE.md)。以下为 2026-11-23 的 1.0.0 验收记录。1.1.0 的 M3 验收另见[来源与修订](validation/next/SOURCE_REVISIONS_V1.md)。当时独立后端完整 Python 套件 **242 通过**；前端类型漂移检查、TypeScript/Vite 构建通过。浏览器有 **14 项**隔离故障/展示场景通过，另有 **6 项**不拦截 API 的实际 HTTP→Mock 应用→独立 SQLite→浏览器联通检查通过。其中三语言查询返回 Python、Go、Rust 及三条版本引用，查询澄清没有执行回答阶段。局部测试包含在完整套件内，不叠加计数。

真实模型调用 **0**。临时服务正常退出，未操作用户正在运行的服务。修改前后的 **221 份**旧 Python 源码、数据和实验文件 SHA-256 一致。Python 有一条现有 Starlette TestClient 依赖弃用提示，前端构建有 React Flow 的 `use client` 指令提示；两者均未导致失败。本轮未重跑全部旧包测试。

本地验收证据位于 `runs/contract-alignment-20261123/`：`pytest.xml`、`verification.json`、`browser/result.json`、`browser/mock-e2e-result.json` 及截图。该运行目录按原规则忽略，仓库内保留本说明与可复跑脚本；完整命令见版本说明。

本轮没有发布正式版本，没有声称新链路已经在真实模型上达到 Graphiti 的准确性，也没有改变冻结实验的评价结果。

## 11. 后续契约变更方式

字段改名、删除、含义改变或新增必填字段属于破坏兼容的变更：为受影响的运行、语义或结果协议增加版本，创建新的契约目录，并说明旧记录如何读取。只有新版本完成对应验收后才更新客户端，不在旧快照目录追写已经交付后的新协议。

兼容的可选字段可以发布契约包次版本；只修正文档或生成过程且不改变数据形状时使用修订版本。软件版本与契约包版本分别记录，具体组合始终以该目录的 manifest 为准。

修改顺序为：明确字段归属和含义 → 修改主责模块的 Python 契约及消费者 → 导出 Schema/OpenAPI → 生成 TypeScript → 执行对应契约、应用及浏览器回归 → 更新版本清单和本项目计划。不要在前端、路由或适配器中额外推导缺失的领域字段。
