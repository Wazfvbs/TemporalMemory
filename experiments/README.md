# Experiments

## Phase 5：开发诊断与结果审查

统一文档：[PHASE5.md](../docs/PHASE5.md)。能力矩阵、评分协议、扩展设计、实施计划、审计结果和完整复现命令均在该文件维护。

当前已实现独立审计、无 gold 查询输入、B0/B2/Ours/路径时间消融、状态及来源独立评分；完成 7 个 dev 场景两轮真实预跑，共 184 次请求。当前暂停业务开发，使用 [审查工作台](../docs/PHASE5.md#review) 核对真实轨迹。预跑保持开发诊断，正式 Track A 和原生动作 F1 未批准。

需要 Python >=3.11，虚拟环境统一使用 `.venv`。按 [环境与命令](../docs/PHASE5.md#usage) 执行离线检查，按 [实施计划](../docs/PHASE5.md#plan) 推进后续实验。

### 文件与完整性

- `data/source_lock.json`：原 ZIP 与所有成员哈希，原数据不改写。
- `annotations/dev_review_draft.json`：有版本、来源哈希和理由的旁路工程审核草案。
- `annotations/dev_review_v1.json`、`dev_inputs_v1.json`、`dev_native_units_v1.json`、`dev_state_units_v1.json`：待人工审核的查询兼容、人工结构化输入、候选动作及受保护状态单位，不覆盖源包。
- `reports/phase5_dev_pilot_v1.json`：可版本管理的预跑摘要与产物哈希，不含鉴权或原始模型回复。
- `reports/phase5_ai_review_v1.json`：81 个单位的 AI 审核建议、原文证据、已存结果及依据哈希；明确不是独立人工或盲审，不包含正式批准。可在 [审批页面](http://127.0.0.1:8765/#view=approval) 修改个人草稿并导出。
- `annotations/dev_adjudication_v1.json`、`dev_review_v2.json`：用户通过会话采纳 AI 三类建议，19 查询批准限定答案范围；并非 81 项全通过，原 v1 标注保持不变。
- `reports/phase5_ratified_dev_v1.json`：四次保存输出的事后开发复评，保留 19/38/304 的不同范围；批准范围不含证据 F1、原生动作 F1 或完整状态指标，无新模型调用。
- 根目录 `TemporalMemory-Review-v1.zip` / `.html`：同一报告的独立离线审批分发包，无服务也可双击审批；导出 JSON 可交回现有审批页面，见 [离线包说明](../docs/PHASE5.md#offline-package)。
- `annotations/dev_protocol_v3.json` / `dev_policy_cases_v3.json`：用户四规则的新评分旁路与 12 个人工固定策略上下文，旧标注不覆盖；模态/时间、三态条件和替代充分组分别核验，新诊断不是独立人工审核的正式 gold。
- `reports/phase5_protocol_v3_regression.json` / `phase5_protocol_v3_inputs.json`：先通过 54 项人工/Mock 测试，再重放四次旧输出；19 条批准审计、抽取/策略/状态/证据分别报告，170 原文件哈希不变。完整 304 项测试通过，模型调用 0，说明与修复预算统一见 [V3 验收](../docs/PHASE5.md#reliable-v3)。
- `runs/phase5/`（仓库根目录）：实际机器报告与临时预测，已忽略。
- `runs/phase5-protocol-v3-r3/`：本轮最终离线验收与完整冻结策略上下文，已忽略；协议和来源锁/完整诊断报告可在上述跟踪文件查阅。网页与 v1 离线包本轮不改。

审查启动：`.\.venv\Scripts\python scripts/review_phase5.py --open`。仅读取本地 dev 产物，不运行实验；审查笔记可从浏览器导出，不更改审批状态。

自动审计通过不能代替独立人工语义审核；精确文本重复、占位符问题和能力缺口均保留在报告中。真实运行入口限制为有调用保护的 5–10 个 dev 场景；正式 validation/test 的付费预算未确认，不执行批量。
