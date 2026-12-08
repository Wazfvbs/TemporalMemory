# Wave 3 分层回放、变形、故障与运行治理

2026-12-02。对话公开来源和提问用于驱动 A，独立编写的语义夹具提供提案、意图与候选绑定。执行先保存完整轨迹，再由独立诊断读取草案预期。语义提案来自离线输入，当前结果用于定位最早可见偏差。

| 验收对象 | 实际检查 |
| --- | --- |
| 前缀与全量 | 8 个场景、64 条来源和 48 个问题分别执行两轨。两轨的 128 次写入有 124 次 completed、4 次 needs_clarification；96 次查询有 70 次 supported、26 次 unknown。48 组可见视图、引用和回答一致，越获知截止来源 0。 |
| 草案归因 | 按 48 题核对，42 题的结果状态与草案一致，33 题的引用包含至少一个拟定充分组。来源齐全仍可能曲解内容，见 NX03-Q06 多地并列和 NX08-Q01 待澄清冲突的实例。 |
| 时间与故障边界 | 补测跨年、四个闭区间边界、模糊搬家陈述与迟到观察。先获知四月的苏州住所，再收到一月的杭州观察时，M 保留待澄清原文并维持当前住所。使用同一个目标的后续新观察仍可正常提交。 |
| 预算和评分器负例 | NX07-Q02 完整证据有两条获准路径和四个事实，在三版本预算内每次仅呈现依赖齐备的路径。对人工构造的错值、跨模态、未来引用、缺引用、全 UNKNOWN、技术错误和缺失预测，分别核对答案、证据、覆盖与分母。 |

## 复现入口

故障/边界总矩阵实际执行 63 项 Python 用例与 17 项隔离浏览器检查。16 项故障通过，12 项边界中 11 项通过，B12 为部分完成：HTTP 双时间读、归档和浏览器契约已测，完整三画布联动仍在 Wave 6。机器记录中每项映射到实际测试名。[逐项矩阵](WAVE3_FAULT_BOUNDARIES.json)

六种变形、五种成对组合、两项领域边界与 12 条五任务参考检查共 25 项通过。独立 hash seed 下报告字节相同。运行治理另有真实本机 HTTP 故障注入及取消、清理、重开测试。模型与 Embedding 外部调用均为 0。[变形报告](WAVE3_METAMORPHIC.md) · [双轨诊断](WAVE3_LAYERED.md) · [运行治理](WAVE3_STABILITY.md)

总体验收 **535 项通过，0 失败、0 错误、0 跳过**，1 条 Starlette 弃用告警。1.4.0 源导出及前端类型生成通过，契约与类型漂移、构建、文档及 Git 空白检查均返回 0。manifest SHA-256 为 `23d37182f5ed5a243f9c2ba1d8868c8ef8a4a0dc69b4b8937aeb377053032080`，OpenAPI 为 `ecbb788e01a2465ac6a85272e221cda4602465988d1e14240a6ba29d645b0313`。五版 44 个定义均匹配各自清单，前四版 manifest 与 Wave 2 收尾相同。保护清单 295 份差异 0，旧包跨导入 0。本机证据位于 `runs/wave3-20261201T175622Z-v9i9xo7_/` 和 `runs/wave3-faults-20261201T175437Z/`。

已完成 `next-acceptance-layered-replay`、`next-acceptance-metamorphic`、`next-run-retention-budget`。实现位于新包的 `evaluation/layered_*.py`、`evaluation/query_checks.py`、语义提示、A 查询与协调器、I 模型传输与运行日志、HTTP 与前端运行状态。B05 修复改动 `temporal/qualify.py` 和 `memory/changes.py`。独立 fixture 与五任务参考在 data 下另设目录。真实语义质量及上游服务稳定性随实际服务调用复核。

```powershell
$layer = "runs/wave3-layered-$([guid]::NewGuid().ToString('N'))"
.\.venv\Scripts\python.exe -X utf8 scripts/run_next_layered_replay.py run --output $layer
.\.venv\Scripts\python.exe -X utf8 scripts/run_next_layered_replay.py diagnose --run $layer --draft data/acceptance/next-v0.1-draft/expected.draft.jsonl
$matrix = "runs/wave3-faults-$([guid]::NewGuid().ToString('N'))"
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_fault_matrix.py --output $matrix
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_metamorphic.py --out "$matrix/metamorphic.json"
.\.venv\Scripts\python.exe -X utf8 scripts/export_next_contracts.py --check
npm.cmd --prefix frontend run contracts:check
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_wave.py --wave 3 --protected runs/wave0-baseline-20261201T165716Z/protected-after.json
```
