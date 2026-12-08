# Wave 3 模型传输、排队取消与本地运行保留

本轮于 2026-12-02 使用本机 HTTP、注入传输、独立临时 SQLite 和隔离浏览器进行检查。付费 LLM 与 Embedding 调用均为 0。此前真实服务的超时仍列为待复测，历史服务端的排队和计算时间未知。

## 传输证据

一次模型调用最多发出一个 HTTP 请求。每个传输实例在分配审计序号时原子占用一个 `max_requests` 名额。连接失败、上游失败和截断均计入尝试总数。超过预算的调用在发送前拒绝。单请求的 `max_tokens` 与总请求次数分别限制输出上限和调用次数。

审计目录含每次请求的 JSON、实际收到的响应内容以及 `calls.jsonl`。请求身份凭据和响应中回显的配置密钥会被脱敏。每一行记录 HTTP 状态、可用 Token、`finish_reason`、响应字节数、`body_state`、失败类别、客户端耗时和 `retry_count`。缺少单价时 `cost=null`。原文及接收的模型正文可能包含用户内容，应按研究运行资产保管。

| 注入条件 | 实际观察 |
| --- | --- |
| F01，抽取首次收到 503，服务已备好第二份成功回复 | 一次请求，`http_status=503`、`error_category=unavailable`。A 返回语义阶段失败，已保存来源，0 提交、0 待澄清。 |
| F02，`finish_reason=length` 并返回不完整的内容 JSON | 一次请求，`error_category=truncated`。保存响应原文，在解析被截断的答案前停止。 |
| 429 或 200 空体 | 分别记 `rate_limited` 和 `empty_body`。空体的 200 有响应头，接收字节为 0。 |
| 限时内没有响应头 | `read_timeout`、`http_status=null`、`body_state=not_received`，没有响应文件。 |
| 响应头后只给一段正文，然后停发 | `read_timeout`、`body_state=partial`，文件和字节数保留已接收部分。 |
| 注入连接超时 | `connect_timeout`，无响应头或响应体。此例使用注入传输，其他上述 HTTP 故障均使用本机服务。 |
| 4 个并发调用竞争 1 个名额 | 服务实际收到 1 次；3 次请求在预算处拒绝。固定响应含 14 个总 Token。审计文件未出现回显测试密钥。 |

`phase_ms` 通过传输事件记录 TCP 连接、TLS、请求头和体的发送、响应头和体的接收，并单列客户端解码。未观测阶段为 `null`。HTTPX 的超时按传输操作生效。响应头等待包含网络及上游处理耗时。只有服务在 `Server-Timing` 明确提供 `queue;dur=...` 或 `compute;dur=...` 时才记录对应 `server_ms`，单位毫秒。测试服务报告的 3.0 和 2.5 是固定示例值，实际服务计时仍待授权运行。

## 运行与保留

`POST /api/rebuild/runs/{run_id}/cancel` 可以取消排队中的写入、查询或澄清处理。SQLite 在一个事务里写入 `cancelled` 与唯一的 `stage=cancel/status=completed` 事件。执行者先在事务中认领 `queued→running`，成功后才进入语义或存储阶段。取消获胜时 `result=null`、`error=null`，同键提交、中途等待者、重复取消、刷新和重启都读取已保存的回执。正在执行或已经结束的非取消运行返回 409，不存在的运行返回 404。SSE 终态流读取已有事件后关闭，接在最后事件之后的游标返回空流。v1 归档继续按历史协议读取。

默认无限期保留日志。维护者可用 `scripts/prune_next_runs.py` 按会话及过去的带时区截止时刻预览候选。指定 `--apply` 后，工具取得同一日志的执行者锁，在一个事务中删除符合条件的运行及事件。纳入治理后新产生、无请求键、已终结且早于截止的记录才符合条件。带键回执、未纳入治理的旧运行、活动运行及其他会话均保留。处理范围限于运行日志库，事实、版本、来源、回答证据页和外置观察文件独立保存。[复现命令](../../guides/GETTING_STARTED.md)

## 验证

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_next_service_stability.py tests/test_next_run_governance.py tests/test_next_remote.py tests/test_next_runs.py tests/test_next_archived_evidence.py tests/test_next_semantic_optimization.py --tb=short
.\.venv\Scripts\python.exe -X utf8 scripts/export_next_contracts.py --check
npm.cmd --prefix frontend run contracts:check
npm.cmd --prefix frontend run build
$browserOut = Join-Path ([IO.Path]::GetTempPath()) ("tm-wave3-browser-" + [guid]::NewGuid().ToString("N"))
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_contract_browser.py --output $browserOut
```

定向套件 85 项通过、0 失败、0 跳过，含 12 项新传输与治理测试。额外核对了读取和预览历史运行日志前后的文件字节一致。Starlette 发出 1 项 TestClient 依赖弃用提示。契约 1.4.0 与源代码一致，前端类型与构建通过，Vite 报告第三方 React Flow 的 `use client` 指令提示。浏览器 17 项通过、0 页内错误，覆盖排队取消、刷新后读取同一回执、丢响应和 SSE 重连。该轮结果和截图保存为本机工件 `%TEMP%/tm-wave3-browser-1536b46d57e740a5962938832e2e55c6/result.json` 与 `queue-cancelled.png`。

| 故障 | pytest 节点 |
| --- | --- |
| F01 | `tests/test_next_service_stability.py::test_fault_through_public_remember[F01_503]` |
| F02 | `tests/test_next_service_stability.py::test_fault_through_public_remember[F02_length]` |
| F09 | `tests/test_next_runs.py::test_restart_recovers_result_and_idempotent_query`、`tests/test_next_runs.py::test_abrupt_process_exit_is_marked_interrupted_without_reexecution` |

真实服务的队列压力、供应商异常率、付费稳定性及正式评估尚未执行。[契约 1.4.0](../../contracts/v1.4.0/RELEASE_NOTES.md) · [Wave 3 总记录](WAVE3_ACCEPTANCE.md)
