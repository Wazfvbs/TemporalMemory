# Wave 1 领域与接口验收

2026-12-02。用户已批准 Gate 1 六项判定。验收以公开的写入、查询、浏览与澄清接口为边界，使用隔离数据库、受控模型回复和故障注入。[判定表](GATE1_DESIGN_REVIEW.md) · [契约 1.2.0](../../contracts/v1.2.0/RELEASE_NOTES.md)

| 任务 | 复核场景 |
| --- | --- |
| `next-historical-revision-target` | 甲地、乙地与甲段更正用同一记忆的三个获知时刻验证；旧来源、段目标与当前段分别可查。 |
| `next-message-transaction-policy` | 一条消息内第二项提交失败，保留第一项的版本与失败项的进度。整批提案解析失败时记录零提交。 |
| `next-time-role-evidence` | 对照观察、事件、目标和有效时间，核对引用的角色依据与诊断。 |
| `next-association-time-semantics` | 对同一组边分别检查普通关联与指定日期共时，浏览上下文边单独标识。 |
| `next-condition-contract-review` | 区分缺少条件、明示无条件、条件陈述及满足条件的事实，核对 NX05 的模态与来源。 |
| `next-evidence-budget-policy` | 51 项分为 50+1；冻结游标跨重开读取并隔离会话与后续写入。两条不相交的两跳路径在三版本预算内按完整路径拆页。 |
| `next-clarification-api` | 确认或忽略须提供幂等键，过期选择保留待确认，实际选择产生独立用户来源；复查历史段和运行事件。 |

## 自动化与保全

独立后端与护栏 **454 项通过，0 失败、0 错误、0 跳过**，1 条 Starlette 测试客户端弃用告警。契约导出、生成前端类型分别成功，随后 Python 漂移、前端类型漂移、TypeScript/Vite 构建、文档完整性和 Git 空白检查均返回 0。三版契约共 24 个文件逐一匹配 SHA-256，1.2.0 manifest 为 `e0581a293ee04be77f9d73defadd4d6497a1f48d922ba41b4de386e63fe8c04e`，OpenAPI 为 `d38c15dd2d0f5cb44d659181ebd7a46ff3b0cfdca3e713b520ff1521fc245f3b`。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts/export_next_contracts.py
npm.cmd --prefix frontend run contracts:generate
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_wave.py --wave 1 --protected runs/wave0-baseline-20261201T165716Z/protected-after.json
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_contract_browser.py
```

本机 `runs/wave1-20261201T172547Z-t3s5854h/verification.json` 保存各条命令、退出码、JUnit 计数与哈希。相对于 Wave 0 收尾清单的 295 个保护文件差异为 0，旧包跨导入为 0。隔离 Edge 的 16 项显示与运行恢复检查通过，页面异常 0，四张截图与 JSON 位于 `runs/wave1-browser-ffa3301b4be840038a7e59e50585ea7e/`。全波新增真实服务调用 0。

失败记录同样保留。早期截止夹具使用墙钟，修订为明确分开的源时刻后，重开查询在旧截止返回甲。跨句引用时间的检查在定向回归中发现两个错误的夹具锚点。另以成对负例验证冲突双方无法呈现时，第三条独立记录显示为部分结果，无法容纳完整依赖组的路径不得显示。

## 改动入口与验收范围

工程改动位于新包的 `memory/{models,changes,identity,views,service,conditions,clarifications}.py`、`temporal/{models,normalize,qualify}.py`、`graph/{contracts,projection,paths}.py`、`semantic/{contracts,model_io,prompts,remote,mock,answer_size}.py`、`retrieval/contracts.py`、`application/{contracts,write,query,answer,evidence,budget,clarifications,runs}.py`、`adapters/{sqlite,model,runs,clarifications}.py`、`api/{schemas,response,routes}.py`、`bootstrap.py` 及 `evaluation/recorded_v3.py`。前端修改涉及 next 合约类型、API 和 NextBackendApp，导出、浏览器和总体验收脚本位于 scripts。测试分别覆盖历史段、消息事务、澄清、预算、条件与时间、归档及既有调用者。

公开说明与计划入口已同步到 1.2.0。归档 v5 回答来自现有测试保存的实际答复，v6 的缺字段用例是构造样本。正式实验、真实模型语义质量和完整三画布按后续波次验收。
