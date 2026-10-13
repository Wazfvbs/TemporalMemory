# 开发记录

## 2026-10-13 — Phase 0

- 已检查工作区：初始仅有未跟踪的 `docs/PROJECT.md`；Python 3.12.13；全局环境未安装 pytest。
- 已依据需求文档建立独立包结构、依赖声明、基础测试、架构文档及任务验收标准。
- 未实现记忆提取、存储、图谱、模型适配或实验结果；未下载模型或训练。
- 发现 Git `HEAD` 指向无效引用，作为初始化缺陷单独修复并验证状态；未创建提交、未推送。
- 测试结果：在新建 `.venv` 中执行 `pip install -e ".[dev]"` 成功；`python -m pytest` 为 1 passed。`.venv` 已由 `.gitignore` 排除。
- 待讨论：时间语义、冲突/更新规则、评价指标，见 [DECISIONS.md](DECISIONS.md)。
- 下一步：经用户确认后进入 Phase 1，先冻结数据契约和时间语义。

## 2026-10-13 — Phase 1

- 用户已确认进入 Phase 1，并授权提交与推送。Phase 0 已以 `e6078c8` 提交并成功推送至 `origin/main`。
- 已建立 `Episode`、`MemoryFact`、`TemporalEdge`、`Decision`、`UpdateEvent` 严格契约及日期解析模块。契约对象不可原地修改，事实生效日期与记录时间分离。
- 用户确认按日包含截止日、相对日期锚定 `recorded_at` 并保留原文、空 `valid_to` 不代表持续有效。计划/取消状态语义待回复；未实现相关更新规则。
- Phase 1 交付范围为校验契约、日期解析和保守区间判断。计划/取消的更新效果归入 Phase 2。
- 工作区曾意外变为空目录，已从已推送的 Phase 0 提交重新克隆并重建 Phase 1 改动。
- 新环境重新安装开发依赖后执行 `python -m pytest`：27 passed；`git diff --check` 通过。
- 下一步：经用户确认后进入 Phase 2，先讨论计划/取消、冲突判据和版本化更新策略。
