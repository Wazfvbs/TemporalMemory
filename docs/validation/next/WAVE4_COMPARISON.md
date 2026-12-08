# Wave 4 四方案离线对照

8 个会话、64 条原始消息和 48 个问题全部经公开 A 用例执行。四个方案共形成 192 对“前缀回放 / 全量写入后按同一获知截止查询”的独立预测。192 对一致；候选、证据和回答中越界的来源及版本均为 0。实际执行 384 次查询，技术失败 0，未执行 0。正式研究实验、真实模型和 Graphiti 对照均为 `NOT_RUN`。[机器摘要](WAVE4_COMPARISON.json) · [完整预测、评分与清单](WAVE4_COMPARISON_OUTPUTS.zip)

## 方案与公平条件

| 方案 | 写入 | 查询 |
| --- | --- | --- |
| B0 | 同一抽取器提出的每个断言单独追加到 SQLite。保留原文。不同来源的相同断言单独存储，纠错和撤回不替换原有记录。 | 在同会话、同获知截止内对全部追加断言计算向量相似度，仅按余弦排序。使用共同的语义绑定、直接证据资格、措辞和证据预算。 |
| B2 | M 正常执行身份、聚合、修订、撤回与待澄清。 | 使用 R 属性及词面、向量混合检索和 T 的直接时间资格。G 关闭，依赖路径时记录证据缺口。 |
| Ours | 直接使用 B2 同一个已提交 SQLite 库和 writer。 | 在 B2 的公开查询链增加 1–2 跳有向事实路径和逐边时间资格。 |
| Ablation | 和 B2、Ours 使用同一个 writer 与库。 | 仅对路径的逐边及整体时间资格注入负对照。直接证据依然使用 T。两跳上限、来源可见性、对象类型、条件及其他属性检查仍执行。 |

每个方案使用相同文章和问题文本、获知截止、64 维确定性 Embedding 和离线 S 提案/比较/绑定夹具。候选上限为 50。每次回答最多 128 个版本、256 条来源、32,768 来源字符、131,072 模型 Token 预算，路径中间事实与来源均计入。两轨分别创建干净数据库，三个版本化读者的 96 组同题视图和版本链逐组相同。B0 和版本化链各执行 64 次完整轨写入，前缀轨另行执行。[对照运行器](../../../src/temporal_memory_next/evaluation/runner.py) · [实验控制](../../../src/temporal_memory_next/evaluation/controls.py)

B0 实际追加 97 个断言，全部 64 次写用例完成。共享版本化 writer 实际新增 82、合并 7、状态变化 3、更正 2、撤回 1，62 次写用例完成、2 次待澄清。全量轨 B0 查询执行 36 批离线向量运算，三个版本化读者各 29 批，共享版本化 writer 66 批，追加 writer 无比较调用。真实服务调用为 0，计价为空，货币成本记为未知。

## 实际结果与可区分行为

| 方案 | supported / unknown | 状态符合草案 | 命中草案所列来源组 | 确定 FAIL / 待其他标注 | 本机 ask p50 / p95（ms） |
| --- | --- | --- | --- | --- | --- |
| B0 | 33 / 15 | 37/48 | 32/48 | 11 / 37 | 1.40 / 2.65 |
| B2 | 31 / 17 | 38/48 | 29/48 | 10 / 38 | 1.60 / 2.40 |
| Ours | 35 / 13 | 42/48 | 33/48 | 6 / 42 | 1.53 / 2.26 |
| Ablation | 37 / 11 | 42/48 | 35/48 | 6 / 42 | 1.64 / 2.30 |

四方案的回答状态或直接引用在 16/48 题上存在差异。NX07-Q01 有真实构成两跳的已提交事实，Ours 只接受覆盖被询日期的路径。NX07-Q03、NX07-Q05 的路径含日期不适用的边，Ours 返回 `unknown`；消融将同样的边判为可用并返回 `supported`。NX07-Q06 仍受两跳上限约束。附加的独立换名用例还验证，消融后不符合对象类型的边和过期的直接事实不能作为答案证据。

表中每行分母为 48。此次无 `partial`、`needs_clarification` 或 `conflicting` 查询结果。评分从封存预测独立读取未批准草案。草案含逐题预期状态、可替代的充分来源组与自然语言要求，尚无独立逐回答断言、完整存储历史或图路径充分性标注。其余已观察维度一致时，总体 `outcome=null`、`NOT_SCORED`，四方案均没有获得已完成全部维度的 PASS。表中的引用组满足率不等同于回答内容正确；NX07 的消融示例直接显示未经时间校验仍可能命中引用组。[独立评分器](../../../src/temporal_memory_next/evaluation/scorer.py)

草案的替代证据组尚未穷举。上表“命中”使用 `listed_group.match`；未命中时仍可能存在未列出的充分组合。证据总体 P/R/F1 保留未评分。逐题能力标签采用保守的离线工程口径。B0 的版本化能力为部分支持，B2 的关联请求与消融的严格共时关联也标为部分支持。此数据的所有严格历史问题同时给出获知截止，评分切片归入双时间。完整指标中的零分母独立保留。

## Graphiti 与重放

本机查询 `graphiti-core` 分发包元数据返回 `not_available`。预检验证 64 条来源和 48 个公共问题的检查点归属，保留逐题截止、配置与 `NOT_RUN`。安装版本、适用能力评审和分数为空。实际运行需要匹配固定版本、可接入的后端及相应模型调用授权。[受限适配预检](../../../src/temporal_memory_next/evaluation/graphiti.py)

```powershell
$comparisonRun = Join-Path 'runs' ('next-comparison-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -X utf8 scripts/run_next_comparison.py run --output $comparisonRun
.\.venv\Scripts\python.exe -X utf8 scripts/run_next_comparison.py score --run $comparisonRun --draft data/acceptance/next-v0.1-draft/expected.draft.jsonl
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_next_comparison.py tests/test_next_metamorphic.py tests/test_next_hybrid_retrieval.py
```

运行子命令只接受公开来源、原始问题、语义夹具与配置。新建目录的 `writes.jsonl` 保存两个 writer 的操作、状态与澄清；`predictions.jsonl` 保存四方案两轨的候选、直接/路径证据、预算、实际回答、视图和版本。分页时原样保存快照标识与真实后继游标。比较仅规范化内存副本的不透明标识，核对页号、总页数、遗漏版本与有无后继页。两文件封存后，`manifest.json` 记录 SHA-256 和逐题一致性检查。评分子命令核对输入与预测摘要，另行读取草案，生成 `scores.json` 和 `comparison.md`。专项回归 40 项通过，0 失败、0 跳过；覆盖真实游标重开 SQLite 取第二页、两轨同时注入同一未来来源或版本仍能检出、篡改预测拒绝评分、同截止非空两跳与严格时间反例。

验收文件已经逐一从压缩包解出并比对原始字节，压缩包 SHA-256 为 `bd89e6cefdbb7e6f646a21f7e4bdbff8c8aea006467a49cd7f37e7e7e52082f7`。预测文件 SHA-256 为 `451021f4c23ac3daad555a83fa22a01b52c2c75fa1923c0bead6ad7279869078`。评分前后封存预测字节一致。运行耗时作为观测值保存在预测文件中，重新执行后该文件的 SHA 可随本机负载变化；确定性核对剔除耗时后比较状态、候选、证据和版本。[命令行入口](../../../scripts/run_next_comparison.py) · [回归用例](../../../tests/test_next_comparison.py)
