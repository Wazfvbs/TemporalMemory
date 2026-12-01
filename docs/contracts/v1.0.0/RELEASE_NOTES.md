# 接口契约包 1.0.0 变更说明

日期：2026-11-23。对应独立后端 `temporal_memory_next` **0.2.0a1**。状态：开发验收使用，**未正式发行**。

本目录固定 HTTP、运行事件、语义任务及结果的当前形状，完整说明见 [INTERFACE_CONTRACTS.md](../../INTERFACE_CONTRACTS.md)。[manifest.json](manifest.json) 保存协议组合及各快照 SHA-256，[openapi.json](openapi.json) 是 HTTP 类型生成来源。

## 本次解决的问题

1. **HTTP 与业务状态分离。** 新运行按 write/query 返回明确结果；模型或存储执行失败是 `200 + failed RunResponse`，输入错误为 `422`。新结构化错误包含阶段及可选提案 ID。
2. **运行结果保留真实进度。** 已提交变化、已留存原文及未执行提案分别记录。部分提交不再表现为空结果或完整成功；图谱刷新改为独立 GET，不再参与写入运行成功判定。
3. **事件可以对应实际步骤。** `step_id` 关联同一次开始/完成/失败，`proposal_id` 区分循环中的候选。SSE 按 sequence 恢复，重复提交恢复沿用原幂等键。
4. **时间转换收敛到 S→T 边界。** 独立 TimeClaim DTO 保存 role/value/precision/basis，日级观察使用 observed_on；未知精度保留，不补出时刻或有效区间。查询时间在该边界成为 typed 日期/时刻或澄清缺口。
5. **更新意图只有一个入口。** 删除 ComparisonResult.intent；extract 的 explicit_intent 保留，比较只提出关系、身份和目标，M 仍决定修订。
6. **回答获得完整的解释上下文。** AnswerContext 分开 facts、witnesses、路径、资格、缺口及覆盖信息。模型只返回 text/version_citations，不再复述本地已裁定 status；最终结果明确版本、记忆、来源三个引用单位。
7. **回放与计数不再暗示额外能力。** RecordedResponseAdapter 缺任务记录时不回退 Mock；归档查看要求原实现版本；评测摘要仅报告三个引用单位的数量。

## 协议组合

| 项目 | 版本 |
| --- | --- |
| 契约包 / 独立后端软件 | `1.0.0` / `0.2.0a1` |
| HTTP / 运行 / 事件 | `next-api-v1` / `next-runs-v2` / `next-events-v2` |
| 语义 / 写入 | `next-semantic-v3` / `next-write-v3` |
| 证据 / 读取视图 | `next-evidence-v5` / `next-read-view-v2` |
| 工程观察 / 架构声明 | `next-observation-v1` / `next-architecture-v1` |
| 评测描述统计 | `next-result-summary-v1` |

根 Python 项目与前端包版本仍为 `0.1.0`。本次版本声明不代表整个 TemporalMemory 已发行 `0.2` 或完成正式基准评测。

## 兼容与迁移

- 旧 run 以 `next-runs-v1` 的只读分支展示，旧事件保留原协议；已完成和未完成的旧运行均原样保留，不继续执行，不把旧结果反序列化为新结果后重存。旧 SSE 发送已保存事件后关闭。
- 未对历史库执行 ALTER、数据迁移或重新抽取。新时间字段默认可缺省，旧持久化 JSON 继续可读，读入不改写原值。
- 当前语义输出不能继续使用旧 time 对象、ComparisonResult.intent、AnswerDraft.citations/status。模型输出需要遵循新的 Schema，不自动猜测转换。
- AnswerResult 的泛称 citations 已替换为 version_citations、memory_citations、source_citations；HTTP 客户端应按 run_protocol/kind 选择结果分支。
- 冻结的 V3 评分协议、gold、批准范围及原始实验不变。契约包版本与研究评分协议版本互不替代。

## 已知限制

- 时间依据匹配只验证来源、数值和精度，不能证明模型对日期角色的语义判断正确。
- 未实现通用模糊时间推理；月份和未知表达不展开为确定边界。UNKNOWN 的见证可以解释缺口，不能直接转为确定事实。
- 引用范围和完整性检查不等于自然语言蕴含证明。
- 记忆库与运行日志没有跨库原子事务。硬中断可能留下已提交但运行结果尚未记录的变化；恢复标记 interrupted，不自动重放，因此不宣称 exactly-once。
- 当前 E 只是结果计数及归档查看，不是完整正确率或 Evidence F1 评分器。

## 生成与验证

```powershell
.\.venv\Scripts\python.exe .\scripts\export_next_contracts.py --check
npm --prefix frontend run contracts:check
npm --prefix frontend run build

$contractTests = @(rg --files tests -g 'test_next*.py' -g 'test_temporal_memory_next.py')
& .\.venv\Scripts\python.exe -m pytest @contractTests -q
```

导出脚本用临时库装配接口，不访问现有记忆或真实模型。前端类型生成器锁定 `openapi-typescript 7.13.0`；修改契约时先执行不带 `--check` 的导出，再运行 `npm --prefix frontend run contracts:generate`。

| 验证 | 结果 |
| --- | --- |
| 独立后端全部测试 | **242 通过**，0 失败；包含 API、时间、回答、运行及旧归档只读测试 |
| Schema/OpenAPI 与 TypeScript 漂移检查 | 通过；manifest 中 8 份快照哈希一致 |
| TypeScript 与 Vite 构建 | 通过；保持既有 CSS |
| 隔离浏览器故障/展示场景 | **14 通过**；含部分提交、澄清、丢失回执、SSE 恢复、刷新、旧归档与图刷新失败 |
| 实际 HTTP/SQLite/浏览器联通 | **6 通过**，使用 Mock 语义且不拦截 API；三语言写入/查询、版本来源读取、刷新恢复及查询澄清 |
| 冻结资产核对 | **221 份**旧 Python 源码、数据与实验文件哈希未变 |
| 结构化计划 | 20 模块、280 任务、192 份源码唯一归属；0 错误/警告 |
| 真实模型调用 | **0**；未修改原真实诊断结果 |

Python 套件有一条现有 Starlette TestClient 依赖弃用提示；前端构建有 React Flow 的 `use client` 指令提示，均未导致失败。本轮未重跑全部旧包测试。浏览器临时服务已正常退出，用户服务未变。

浏览器脚本为 [check_next_contract_browser.py](../../../scripts/check_next_contract_browser.py) 与 [check_next_mock_e2e.py](../../../scripts/check_next_mock_e2e.py)。二者使用本机 Edge 与隔离的 Playwright 工具环境；后者从项目 `.venv` 启动随机端口、独立空库的后端。运行前先完成前端构建：

```powershell
uv run --isolated --no-project --with playwright python scripts/check_next_contract_browser.py
uv run --isolated --no-project --with playwright python scripts/check_next_mock_e2e.py
```

本地报告与截图在 `runs/contract-alignment-20261123/`，该目录按项目约定忽略。局部测试为完整测试的子集，不累加为更多通过项。

## 主要修改位置

| 位置 | 修改内容 |
| --- | --- |
| `api/schemas.py`、`response.py`、`routes.py`、`diagnostic_schemas.py` | 公共输入输出、运行分型、HTTP 错误、来源和版本读取、观察响应 |
| `application/write.py`、`runs.py`、`events.py`、`adapters/runs.py` | 部分进度、真实阶段事件、幂等等待、旧运行只读 |
| `temporal/normalize.py`、`semantic/remote.py`、`contracts.py`、`mock.py` | 时间提案和精度、单一意图、查询归一、严格离线回放 |
| `application/answer.py`、`evidence.py`、`query.py`、`browse.py` | 回答上下文、引用单位、查询澄清和读取视图 |
| `evaluation/scorer.py`、`replay.py` | 明确描述统计与归档查看，避免混同新实验成绩 |
| `frontend/src/canvas/nextApi.ts`、`useNextRun.ts`、`NextBackendApp.tsx`、`RunDiagnostics.tsx` | 消费生成契约、恢复运行、展示真实进度和来源 |
| `scripts/export_next_contracts.py`、`docs/contracts/v1.0.0/`、`next-contracts.generated.ts` | 机器契约、哈希和前端类型生成 |

表中 Python 相对路径均位于 `src/temporal_memory_next/`；本次属于接口边界和职责收敛，不新建业务算法框架。需求、决策、日志、任务与结构化 PLAN 已同步。

本变更说明不是 GitHub Release，也没有触发付费批量测试、主入口切换或历史数据迁移。
