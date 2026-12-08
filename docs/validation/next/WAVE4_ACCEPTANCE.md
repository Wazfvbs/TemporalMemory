# Wave 4 独立评分、四方案对照与归档回放

2026-12-02。独立评分与四方案离线对照已执行。历史 Next 批次原件待补齐，Wave 4 整体验收为 **部分完成**。本波使用本地 SQLite、确定性向量和已有模型正文，新增外部 LLM 与 Embedding 请求均为 0。实现版本为 0.2.0a1，当前契约包为 1.5.0。[评分报告协议](../../contracts/v1.5.0/RELEASE_NOTES.md)

## 任务、改动与证据

| 任务或交付 | 本波文件 | 实测结果 |
| --- | --- | --- |
| `#next-independent-scorer` | `evaluation/scorer.py`、`scorer_metrics.py`、`scorer_contracts.py`、`tests/test_next_independent_scorer.py` | 多值事实、引用充分性、时间、路径、实际存储、拒答与资源各有独立分母。六类对抗预测及缺失参考回归详见[评分报告](WAVE4_SCORER.md)。 |
| 实际库更正与相邻记忆 | `data/fixtures/next-storage-audit-v1/reference.json`、`scripts/check_next_scored_storage.py`、`tests/test_next_scored_storage.py` | 三次公开写入，重开同一 SQLite 后两次截止查询。6 月 10 日与更正后的 6 月 18 日分别可见，同期 Python 偏好及直接原文完整。两题的观测、历史、来源与措辞均通过独立评分。 |
| B0 / B2 / Ours / Ablation | `evaluation/runner.py`、`controls.py`、`scripts/run_next_comparison.py` 与专项测试 | 四方案、8 个会话、每方案 48 对前缀/全量查询。384 次实际查询，192 对全部一致，0 处未来泄漏，0 次技术失败。三种版本化读者的 96 组版本视图均相同。[分方案结果](WAVE4_COMPARISON.md) · [预测与评分原件](WAVE4_COMPARISON_OUTPUTS.zip) |
| `#next-recorded-response-acceptance` | `scripts/replay_next_recorded.py`、`evaluation/recorded_v3.py`、`tests/test_next_recorded_replay.py` | 已核对 9 个仓内文件中 114 处旧响应，去重为 69 次生产调用。按当前 Next DTO 逐次实回放后，69 次均记录为旧协议不兼容。另有 1 份已归一的 Next 应用摘录，重放的 6 个字段与原摘录一致。[逐批取证与恢复目录](WAVE4_RECORDED.md) · [逐调用记录](WAVE4_RECORDED.json) |
| `#next-graphiti-comparison` 离线准备 | `evaluation/graphiti.py`、共同输入预检及对照报告 | 本机 `graphiti-core` 为 `not_available`。64 条来源、48 个查询与共同截止已核对，外部对照为 NOT_RUN。[协议与运行记录](WAVE4_COMPARISON.md) |
| 契约与计划 | `scripts/export_next_contracts.py`、`frontend/package.json`、`docs/contracts/v1.5.0/`、根文档、接口、指南、架构、任务及证据索引 | 新增离线 EvaluationReport Schema。前端使用同版 OpenAPI 生成类型。[版本清单](../../contracts/v1.5.0/manifest.json) · [任务状态](../../plan/NEXT_TASKS.md) · [证据索引](../../plan/NEXT_EVIDENCE.md) |

## 可复现的运行

四方案命令、逐批回放命令与评分器对抗用例见上表的专项报告。SQLite 控制使用独立编写的离线参考，作者为 Codex，独立人工复核为 NOT_RUN。命令在新目录先保存原文、写回执、预测和重开后的视图，再由评分器读入参考与预测。四个写后槽均正确，三个写前正确且存在的槽中实际破坏数为零。两次查询的历史与来源各核验 5/5 条。原运行位于 `runs/wave4-storage-20261201T181319Z/`，两份按截止生成的 JSON 含实际回答与快照。[SQLite 评分原件](WAVE4_STORAGE.json)

```powershell
$storageRun = Join-Path 'runs' ('wave4-storage-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_scored_storage.py --output $storageRun
.\.venv\Scripts\python.exe -X utf8 scripts/export_next_contracts.py
npm.cmd --prefix frontend run contracts:generate
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_wave.py --wave 4 --protected runs/wave0-baseline-20261201T165716Z/protected-after.json
```

## 本波复验

独立后端和护栏完整套件 **558 通过、0 失败、0 错误、0 跳过**，耗时 33.65 秒。Starlette 测试客户端产生 1 条弃用警告。源导出、前端类型生成与漂移检查、TypeScript/Vite 构建、文档完整性和 Git 空白检查均通过。完整命令、日志与 JUnit 位于 `runs/wave4-20261201T181843Z-fxhhlxhw/`。六版契约共 55 份定义与各自哈希一致，前五版 manifest 与 Wave 3 收尾相同。1.5.0 manifest SHA-256 为 `9c0f6ea8f58cc1c029b5757e7752c14a5fe3165177be7a4db279a8a1fd84a32a`，OpenAPI 为 `ecbb788e01a2465ac6a85272e221cda4602465988d1e14240a6ba29d645b0313`。

Edge 的 17 项隔离界面契约回归全部通过。对真实本地 HTTP/SQLite 和 Mock 应用另执行 6 项联通检查，均通过，页面异常 0。复验时发现旧冒烟脚本仍断言 v6，已对照现行 v7 与界面标签修正，并让每轮输出到新目录。证据分别保存为 `runs/wave4-browser-274d6aec438441b68d901fe16bae6413/result.json` 与 `runs/wave4-http-browser-verified/mock-e2e-result.json`。这两组检查覆盖现有交互，完整三画布验收列在 Wave 6。

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_contract_browser.py --output ("runs/wave4-ui-" + [guid]::NewGuid().ToString("N"))
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_mock_e2e.py --output ("runs/wave4-http-" + [guid]::NewGuid().ToString("N"))
```

Wave 0 保护清单中 295 份资产的字节差异为 0。冻结旧包、实验、旧基准及 1.0.0/1.1.0 快照经 Git 路径检查均为 0 改动。新后端到旧包的跨导入为 0。Wave 0 单独准入的 v0.2 文档归档及索引可追溯到[原验收记录](WAVE0_BASELINE.md)。草案与旧正式研究成绩均保留原件。新机器报告和固定输入在 Git 中固定 LF，便于复查 SHA-256。

补充恢复读取后，同一波次的完整验收再运行一次，**560 通过、0 失败、0 错误、0 跳过**，耗时 32.83 秒，仍有 1 条 Starlette 弃用告警。契约、类型、构建、文档及空白检查均通过。295 份受保护资产的哈希差异为 0。机器结果位于 `runs/wave4-20261201T182901Z-n4grxgrz/verification.json`。新增的两项回归覆盖 S 案例副本和最小服务探针的多种保存情形。[归档回放及三种实测文件组合](WAVE4_RECORDED.md)

## 历史缺件与后续波次

九个外置 Next 批次的历史报告共记载 98 次生成尝试，含 8 次超时。当前工作区从这九批取回的原始调用记录为 0 条。S 五任务写入器还保存逐例文件和汇总副本；最小服务探针单列目录及同级附件，其写入格式须凭原件核对。每批路径、原请求、已有响应、超时记录和配置见[恢复清单](WAVE4_RECORDED.md)。恢复后可对独立目录运行零网络回放，按原序号、来源、协议和输入验证。原件补齐前，本波该任务保持阻塞。

四方案预测只与草案中可独立核对的项目比较，完整研究标注与正式实验仍待执行。Wave 5 真实验收、Wave 6 三画布完整验收和 Wave 7 安装、默认入口切换按既定顺序保留为 NOT_RUN。

另按确切批次名检索本机数据盘、桌面、下载、文档与项目根目录，遍历 7,567 个目录、读取 2 个相关 ZIP 的成员名称，均无命中。开发依赖、Git 对象目录及链接目录在这轮路径搜索中跳过，Git 对象另行核对。远端本仓的 1 条 issue 评论、PR 评论、Actions 工作流运行、缓存与 Git notes 均未提供对应工件。

本机 Ubuntu-24.04 的 `/home`、`/opt` 和 `/srv` 按项目及关键批次名只读搜索，命中目录为 0。Docker Desktop 引擎未运行，卷内容未核验。
