# Experiments

## Phase 5：开发诊断与结果审查

统一文档：[PHASE5.md](../docs/PHASE5.md)。能力矩阵、评分协议、扩展设计、实施计划、审计结果和完整复现命令均在该文件维护。

最新为 [断言 v3 单轮真实测试](../docs/PHASE5.md#layered-live-validation)：51 请求（Qwen 29、BGE 22），B0 7/11，B2/Ours/消融 9/11，后者答案和证据充分均 9/11。12/12 原文留存、12 条校验断言，10 消息候选完整通过/1 部分/1 拒绝；项目事实遗漏、实体引用、偏好子模态和独立观察视图问题仍在。S6 独立历史证明已跑通且未来隔离通过，未混入主基线；图路径 0，不宣称优势。484 测试，15 新测试，233 历史文件及 49 业务源码不变。报告/历史锁/评分源码锁为 `reports/phase5_layered_live_validation_v1.json`、`phase5_layered_live_validation_inputs_v1.json`、`phase5_layered_live_validation_scoring_v1.json`。实际轨迹及独立评分在 `runs/phase5-layered-live-v1/`、`runs/phase5-layered-live-v1-score/`，均忽略；该单轮授权不复用，累计真实请求 316、费用未知。

此前 [断言 v3 离线修复](../docs/PHASE5.md#layered-repairs)：全部 16 份保存回复逐一重放，12 消息最后回复 11 完整、1 部分保留，14 条断言；3 个误 IGNORE→CONFIRM，S6 有界历史与 UNKNOWN 可见证据通过。完整 469 测试，42 新测试，230 历史文件未变，该次新增真实 API 0。`reports/phase5_layered_repairs_v1.json` / `phase5_layered_repairs_inputs_v1.json` 保留结果和历史锁；`fixtures/assertion_v3/saved_replies_v1.json` 是带原响应哈希的真实历史回复导出，不是手写成功输出，也不含 gold。

无旧 runs 也可重放：`python scripts/verify_layered_repairs.py --output runs/layered-review-next`。有全部旧产物时，加 `--lock experiments/reports/phase5_layered_repairs_inputs_v1.json` 核验完整历史锁；没有旧产物时不能宣称已复核 230 文件。输出目录须新建，脚本不读取 `.env`。

当前已实现独立审计、无 gold 查询输入、B0/B2/Ours/路径时间消融、状态及来源独立评分；完成 7 个 dev 场景两轮真实预跑，共 184 次请求。[审查工作台](../docs/PHASE5.md#review) 保留原快照供核对。预跑保持开发诊断，正式 Track A 和原生动作 F1 未批准。

另经新授权完成 S1/S2/S6 单轮 44 次真实请求（累计 228），报告见 [PHASE5 第 16 节](../docs/PHASE5.md#live-regression)。S1 仍有共存错误、S2 原文校验失败，S6 已批准题答案/证据 3/3；全 15 题与 304 分母保留，不宣称算法优势。全量 353 测试及随后新增 5 项审计测试通过；不继续追加 API。

需要 Python >=3.11，虚拟环境统一使用 `.venv`。按 [环境与命令](../docs/PHASE5.md#usage) 执行离线检查，按 [实施计划](../docs/PHASE5.md#plan) 推进后续实验。

此前 [断言 v2 离线修复](../docs/PHASE5.md#assertion-repairs)：当时完整 405 测试、47 新测试、199 历史文件核验、6 条旧 S1 决策重放；该次新增真实 API 0。`reports/phase5_assertion_repairs_v1.json` / `phase5_assertion_repairs_inputs_v1.json` 保存报告与历史锁；`fixtures/assertion_v2/s1.json`、`s2.json`、`s6.json` 是公开消息加人工 Mock，不是历史失败回复还原或 gold。

最新 [断言 v2 真实验证](../docs/PHASE5.md#assertion-live-validation)：37 请求（Qwen 25、BGE 12），累计真实请求 265，12/12 原文但仅 8/12 消息通过抽取；S1 共存恢复，S2/S6 迁移字段、项目标识和 retain 问题仍在。B0/B2/Ours 均 7/11，版本化答案及证据充分 5/11，未获得真实历史证明。完整 427 测试，本轮新增 22 项，204 历史文件未变；报告/历史锁/评分源码锁为 `reports/phase5_assertion_live_validation_v1.json`、`phase5_assertion_live_validation_inputs_v1.json`、`phase5_assertion_live_validation_scoring_v1.json`。实际轨迹在 `runs/phase5-assertion-live-v1/`、最终评分在 `runs/phase5-assertion-live-v1-score-v3-final/`，均忽略；前两个评分候选保留，均无新 API、分数不变。

仅离线复现：`python scripts/run_assertion_memory.py --input experiments/fixtures/assertion_v2/s6.json --output runs/assertion-review-next`（从仓库根目录运行，输出为新目录）。输入、每次回复、断言、最终事实及查询依据可独立查收；页面未刷新为这些新结果。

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
- `reports/phase5_minimal_repairs_v2.json` / `phase5_minimal_repairs_inputs_v2.json`：C 最小修复最终校验/解释重放与 174 输入文件锁（172 已有历史输入另加本轮 v1 候选快照及锁）；85 保存解析包、608 冻结答案，V3/gold/19 题范围不变。37 新测试、完整 341 passed，0 新 API。不是新 Prompt 端到端成绩或算法优势，局限与预算见 [第 15 节](../docs/PHASE5.md#minimal-repairs)。v1 候选快照保留，不作为最终源码验收。
- `runs/phase5-minimal-repairs-v1-final/`：C 最终离线产物，目录已忽略。`scripts/verify_minimal_repairs.py --output runs/phase5-minimal-repairs-next` 可在新目录重放；没有旧本机轨迹时不能补造真实输出。
- `reports/phase5_live_regression_v1.json` / `phase5_live_regression_inputs_v1.json` / `phase5_live_regression_scoring_v1.json`：新授权单轮真实结果、177 历史文件锁及评分源码哈希；B0 7/11，B2/Ours/消融各 5/11，较旧同范围各少对 1 题，保留全部失败及已知用量/未知费用。
- `reports/phase5_decision_review_v1.json` / `phase5_s2_request_review_v1.json`：S1 全字段、关系 Prompt 和逐门槛，S2 4 事件/6 次抽取请求体的哈希匹配重建及只读数据库证据；S6 用户全断言留存要求和未实施设计。没有改写模型结果或原评分、没有新 API，统一说明见 [第 17 节](../docs/PHASE5.md#decision-review)。
- `runs/phase5-repair-live-v1/`、`runs/phase5-repair-live-v1-score-v2/`：本轮原执行与最终独立评分，已忽略；第一个评分候选另行保留。原工作台默认仍展示旧 live-dev-v2，不能把新报告当成已刷新网页结果。

审查启动：`.\.venv\Scripts\python scripts/review_phase5.py --open`。仅读取本地 dev 产物，不运行实验；审查笔记可从浏览器导出，不更改审批状态。

自动审计通过不能代替独立人工语义审核；精确文本重复、占位符问题和能力缺口均保留在报告中。普通真实入口限制为有调用保护的 5–10 个 dev 场景，三场景单轮使用独立严格配置；已执行授权不自动延期。正式 validation/test 的付费预算未确认，不执行批量。
