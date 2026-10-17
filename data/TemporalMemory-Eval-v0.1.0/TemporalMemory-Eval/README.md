# TemporalMemory-Eval v0.1.0（合成评测数据初稿）

> **重要声明**：本数据集由程序按明示的逻辑场景构造，人物、项目、日期与对话均为虚构；标准答案是**设计标签**，未经过独立人工逐条审定，不是现实对话统计样本，也不是已经证明有效性的科研基准。**尚未运行 Qwen、BGE、TemporalMemory 或任何基线测试**。在课程最终报告中，请称其为“合成诊断测试集（初稿）”，不要直接宣称人工标注或真实世界泛化。

## 1. 内容规模

| 划分 | 7 类场景（每类） | 场景 | 事件 | 检查点 | 查询 |
|---|---:|---:|---:|---:|---:|
| dev | 8 | 56 | 224 | 224 | 304 |
| validation | 4 | 28 | 112 | 112 | 152 |
| test | 8 | 56 | 224 | 224 | 304 |
| **总计** | **20 / 类** | **140** | **560** | **560** | **760** |

每个场景 4 条按 `recorded_at` 排序的对话事件、4 个状态检查点以及 5～7 道评测查询。语言为中文（zh-CN），时间戳带 `+08:00` 时区。**按场景拆分**，而不是按问答拆分。共有 35 个 `template_family`，不同划分不共享相同 family。主题内容和语言结构依然可能相似，因此这种拆分只能降低、不能彻底消除模板分布重合风险。

## 2. 七类核心情境

| ID | 场景 | 典型评测目标 |
|---|---|---|
| S1 | 共存/去重 | 允许多值属性、合并重复断言、避免错误覆盖、2 跳图查询 |
| S2 | 正常演化 | 有明确日期的单值状态替代与历史查询、2 跳图查询 |
| S3 | 明确纠错 | 撤回旧信念但保留原始记录、事实/计划模态区分 |
| S4 | 争议保留 | 两份未验证资料中的候选日期不应自动选边 |
| S5 | 模糊时间 | 上旬/中旬/下旬区间，不强行编造精确日期 |
| S6 | 迟到证据 | 按获知时间进行历史快照查询，晚到证据收紧变化时间 |
| S7 | 失效假设 | 撤销“仅发生一次切换”的无证据假设，不删除原始观察，附 2 跳查询 |

## 3. 目录

```text
TemporalMemory-Eval/
├── README.md                         使用指南
├── DATA_CARD.md                      数据说明与局限
├── SCORING_PROTOCOL.md               指标及预注册式评估规则
├── REVIEW_CHECKLIST.md               人工复核清单
├── schema.json                       单个场景的 JSON Schema
├── manifest.json                     划分、数量与 SHA256
├── data/                             含 oracle 标准答案，评测器专用
│   ├── dev.jsonl
│   ├── validation.jsonl
│   └── test.jsonl
├── blind/                            去除了事实标签/预期操作/预期答案
│   ├── dev.jsonl
│   ├── validation.jsonl
│   └── test.jsonl
├── eval_requests/                    每个问题单独裁剪到其可见历史
│   ├── dev.jsonl
│   ├── validation.jsonl
│   └── test.jsonl
├── examples/
│   └── S6_late_evidence_example.json
└── scripts/
    ├── generate_dataset.py          确定性生成（生成会重新写入 data/）
    ├── validate_dataset.py          结构、引文、未来泄漏、划分、SHA256 检查
    ├── export_blind.py              生成无标签的对话回放数据
    ├── export_eval_requests.py      生成单题无未来证据的输入数据
    └── score_predictions.py         问答/更新操作/证据引用的参考评分器
```

## 4. 数据结构（每行一个场景）

```json
{
  "scenario_id": "TM-S6-001",
  "category": "S6",
  "split": "dev",
  "template_family": "S6-F0",
  "fictional_profile": {"person_id": "...", "display_name": "林澈", "project_id": "..."},
  "predicate_constraints": [{"predicate": "primary_residence_city", "cardinality": "SINGLE_PER_TIME", "time_sensitive": true}],
  "events": [
    {"event_id": "TM-S6-001-E1", "recorded_at": "2026-03-01T10:00:00+08:00", "text": "...", "claim_annotations": ["..."]}
  ],
  "gold_decisions": [
    {"event_id": "TM-S6-001-E1", "primary_action": "ADD", "reason_code": "NEW_ASSERTION"}
  ],
  "checkpoints": [
    {"checkpoint_id": "TM-S6-001-CP1", "knowledge_cutoff": "...", "expected_state": {"canonical_state": {}}, "queries": []}
  ]
}
```

以上是**字段示意**（并非完整符合 Schema 的单条数据），可直接打开 `examples/S6_late_evidence_example.json` 查看完整真实结构。

### 重要概念

- `recorded_at`：Agent 收到这条证据的时间（不可当作事实起始时间）。
- `claim_annotations[].valid_time`：从原话标注的有效时点、粗粒度区间或未知边界。
- `claim_annotations[].modality`：`ASSERTED`、`PLAN`、`UNVERIFIED_REPORT`。
- `gold_decisions[].primary_action`：`ADD`、`MERGE`、`RETAIN`、`SUPERSEDE`、`REVISE`、`DISPUTE`；这里的 `REVISE` 指的是**认可的记忆视图或推导结果**的修订，而不是删除事件原文。
- `gold_decisions[].secondary_actions`：例如 `INVALIDATE_INFERENCE`，仅作补充动作，不参与默认操作 Macro-F1。
- `expected_state.canonical_state`：检查点下的应有知识状态；`status=DISPUTED` 或 `UNKNOWN` 并不等于失败。
- `queries[].known_as_of`：本次查询**允许使用的最后获知时间**。某些双时间问题虽然发生在后续检查点，但只能使用过去已知证据。
- `queries[].valid_at`：查询所问的现实时间点，与获知时间相互独立。
- `queries[].expected.answer_kind`：`SCALAR`、`INTEGER`、`SET`、`BOOLEAN`、`INTERVAL`、`UNKNOWN`。
- `gold_assumptions`：仅 S7 含候选假设。**候选假设不等于真实用户事实，也不意味着系统必须产生该假设。**

## 5. 如何跑验证

仅需 Python 3.10+；使用 JSON Schema 校验时需安装小型依赖：

```bash
python -m pip install jsonschema
python scripts/validate_dataset.py
```

重建数据集（不要在已冻结/人工修订的 gold 上直接操作，否则会覆盖手工修订）：

```bash
python scripts/generate_dataset.py
python scripts/export_blind.py
python scripts/export_eval_requests.py
python scripts/validate_dataset.py
```

推荐的测试顺序：

1. 从 `blind/dev.jsonl` 顺序向 Agent 输入当前场景的事件，不得一次性暴露所有未来事件。
2. 每个事件后，保存一个记忆快照，调用查询并记录预测值和证据 ID。
3. 对 `known_as_of` 早于当前检查点的查询，必须调用 Agent 的历史快照查询接口；若接口不支持，先标记 `NOT_SUPPORTED`，**不能让其读取晚于该时间的内容**。
4. 如果只评价问答能力，可改用 `eval_requests/dev.jsonl`：每行已将输入证据物理裁剪到该题可见的时间上限，适合无状态/非记忆基线。**注意：这并不能独立检验长期记忆状态的维护能力。**
5. 使用独立评分进程读取 `data/*` oracle，Agent 进程原则上仅访问 `blind/`；调参时不读取 `test` 的标准答案。
6. 开发集定位问题，验证集选择超参数/Prompt，最终冻结配置后只运行一次测试集并保留日志。

## 6. 预测文件与评分

预测文件是 **JSONL**；每行是一个问题答案或者一次记忆操作预测：

```jsonl
{"event_id":"TM-S6-001-E3","primary_action":"REVISE"}
{"query_id":"TM-S6-001-Q3","answer_kind":"SCALAR","value":"上海","evidence_event_ids":["TM-S6-001-E1","TM-S6-001-E2","TM-S6-001-E3"]}
```

此处仅用于说明**提交格式**，不是任何模型的真实输出。可同时提交操作预测和问答预测。示例评分命令：

```bash
python scripts/score_predictions.py --split dev --predictions ./predictions/dev.jsonl --out ./results/dev_scores.json
```

遗漏预测会计入总体问答正确率和操作 F1 的错误；证据 F1 仅在提交了答案的问题上计算并配合覆盖率报告。脚本是轻量参考评分器，图谱快照结构准确率、成对 Bootstrap 显著性检验和实际 API 费用统计仍需 Codex 对接现有系统补充。

## 7. Phase 5 评估建议

主指标建议：记忆操作 `Macro-F1`、**False Overwrite Rate**、双时间问题准确率。辅指标：历史查询准确率、证据 F1、正确拒答率、无依据日期精确化率、延迟、Token 与 API 成本。统一使用同一模型/参数，在相同证据可见性条件下比较最新覆盖、Vector-RAG、LLM 直接裁决、TemporalMemory 完整版；后续有条件再加入 Graphiti/Zep。

**注意**：该数据集提供实验材料和部分标签，不意味着已经完成 P5 的完整实验，也不证明某种方法比其他基线好。
