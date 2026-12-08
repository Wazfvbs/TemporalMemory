# Wave 4 独立评分协议与对抗验收

`next-independent-scoring-v1` 从已分配题目、独立参考和实际观测计算指标。一次输出包括逐题检查、各指标的分子分母、能力标签、技术失败和未执行计数，以及资源使用。预期与预测在完成运行后按 `case_id` 对齐，评分器无法访问在线应用、存储连接或语义适配器。旧 `score(case_id, result)` 继续提供归档协议 `next-result-summary-v1` 的三种引用计数。[评分入口](../../../src/temporal_memory_next/evaluation/scorer.py) · [报告结构](../../../src/temporal_memory_next/evaluation/scorer_contracts.py)

## 输入与判定

调用 `score_suite(references, predictions, system="Ours", audit=...)` 返回可直接写入 JSON 的报告。两组输入都是以 `case_id` 标识的记录列表。重复编号和未分配的预测会被拒绝。省略观测或传入 `None` 表示缺测，空列表或空映射表示已观察到为空。

| 数据 | 独立参考 | 实际观测 | 核对方法 |
| --- | --- | --- | --- |
| 作答状态与能力 | `expected_status`，可选 `time_mode`、`capability` | `execution`、`status`、`capability` | `answered` 对应 `supported`。partial、unknown、needs_clarification、conflicting、unsupported 分开。有缺失能力标签时单独计数。 |
| 回答断言 | `claims` 中的主体、关系、值、模态、极性及经审查的附加字段 | 从实际回答独立编码的同结构断言 | 按字段相同数最大化一对一配对，分别计算字段、整组断言、值集合 P/R/F1。对象类型、项目、条件和时间等可独立标注。未限定字段不参与评分；参考中显式填 null 可核对已知缺省。 |
| 已观察事实 | 可选 `facts` | 可复核的提案或实际存储事实，须在调用方说明观察阶段 | 单独输出 `observed.fact_fields`、逐字段与值集合指标；实际回答断言仍按 `claims` 独立核对。 |
| 来源引用 | `sufficient_source_groups`、`visible_source_ids`、`evidence_reference_scope` | `source_citations` | 组内共同充分，组间可替代。先核对截止可见性，再按参考范围判定充分性与相关性。越出可见集的标识单列并判失败。 |
| 采用状态 | `storage.keys` 内各槽的 `before`、`after` 映射 | 通过公开用例观测的 `storage.before`、`storage.after` | 单独给出写后状态符合率、实际损坏率。后者以写前正确且存在的槽为分母，要求实际值已偏离写前正确字段，又偏离预期写后状态。漏写能造成写后错误，同时保留零次实际破坏。 |
| 历史与原文 | `history`、`sources`，以约定的稳定键索引版本或来源字段 | 按同样键从实际版本链、来源读取的字段 | 独立检查每个条目及已审查字段。来源原文被改或历史版本缺失均降低完整性。 |
| 查询时间 | `time_mode` 取 current、strict_history、bitemporal。可独立标记 `stale_source_ids`、`stale_version_ids`、`stale_claims` | 实际回答断言和引用的来源、版本 | 分别给出三类查询正确率。每类正确率只纳入该题所要求的查询维度均已标注的执行。针对本查询标为过期的正向使用计入误用，历史溯源本身不构成误用。 |
| 证据路径 | `graph.edges`、`admissible_version_ids`、可选起终点、`sufficient_paths` 或 `sufficient_path_groups` | `paths` 仅传系统实际采用的路径，含 `node_ids/edge_ids/memory_ids/version_ids` | 独立检查端点连接、方向、1–2 跳、节点不重复、事实边角色、记忆及版本对应、可见来源和该日／条件下允许的版本。充分路径可按组要求同时存在多条路。浏览辅助边无法充当合法路径。 |
| 费用与延迟 | 同一币种的每百万输入／输出 Token 价格和 `currency` | `audit.calls` 中的输入／输出 Token、失败标志、`elapsed_ms`，逐题另有用例级 `elapsed_ms` | 调用级和用例级分别计算线性插值 p50/p95，注明采样数。缺少单价或所需 Token 时费用为 unknown。明确零调用与缺调用审计分开。 |

基础断言字段为 `subject/relation/value/modality/polarity`。文字形式的参考说明只有经独立编码后才能作为这些字段使用。事实存在于候选或证据包不足以证明回答正确表达了它。写前、写后、历史、原文必须是观测值；预测动作字段没有参与评分。未提供历史／来源／存储标注时对应指标为 `NOT_SCORED`。

完整穷举的来源组须声明 `evidence_reference_scope=complete`。此时精度按引用落在全部充分组成员并集中的比例计算，召回只对齐一个共同充分组。若有完整命中先选完整组，否则选择单组 F1 最高者。总体 F1 由微平均精度和召回计算。多引另一替代组中的相关来源不会降低精度，从两个组各取一部分也无法凑成充分组。

未明确穷举时按 `partial` 处理。已列组中的全部成员仍可证明该组充分。未匹配到已列组且引用了其他可见来源时，充分性保留未知；正向作答完全没有引用、或引用越过可见截止，仍能判出错误。`listed_group.match` 和 `listed_group.precision/recall/f1` 记录与已有参考的重叠。开放参考的 `evidence.precision/recall/f1` 均为 NOT_SCORED。四方案的逐题草案采用此范围。

## 缺失和聚合

- 结果与能力分开输出。即使方法能力标为 PARTIAL，也可能在某一适用个案 PASS。技术失败为 ERROR，缺预测或明确未运行均为 NOT_RUN。已执行、已知检查无错误但仍缺关键评分输入时，行保留 execution=COMPLETED、outcome=null 和 NOT_SCORED。若已观测到错误，其他缺测项不掩盖 FAIL。
- 正确 UNKNOWN 的分母是有独立作答断言标注的预期 unknown 题。拒答错误率以预期可作答且实际产生状态的题为分母。全 UNKNOWN 的反例中，真正未知题可以通过，可作答题仍被判错，实际回答覆盖率为零。
- 输出两种覆盖率，分别以完整分配和实际产生回答状态的已执行题为分母。技术失败率以尝试过的题为分母，未执行比例以全部分配题为分母。字段、值和证据指标按原始分子分母微平均，零分母保留 null。
- 已执行查询若缺独立断言标注，则原始状态一致、引用可见性和来源组充分性仍各自可审查。正式研究结论还取决于所用参考版本、批准范围和真实预测。

实际四方案另做一次封存文件接口核对。本机工件 `runs/wave4-comparison-20261202-acceptance/` 的预测文件和清单 SHA-256 已逐一验证。384 条双轨预测均包含状态、原始答句、实际引用和能力标签。逐方案仅取全量轨的 48 题，将开放草案和未编码的断言交给 E。B0、B2、Ours、Ablation 分别得到 11、10、6、6 个已证失败，其余 37、38、42、42 个已执行待评。所列来源组的命中数分别为 32、29、33、35。四种方案的完整证据 P/R/F1 均无可报告分母。另在这次独立复核中省略调用审计，四组调用次数、Token 和费用均返回未知。

## 已执行的对抗验收

| 对抗情形 | 实际结果 |
| --- | --- |
| 全对及替代充分组 | `[s3]` 或 `[s1,s2]` 均 PASS，双时间正确率 1，实际存储损坏率 0。 |
| 答对、共同充分组缺一个引用 | 只引 `s1` 时 FAIL，精度 1、召回 0.5、F1 为 2/3；从两个不完整组各取一个来源仍失败。 |
| 引用合法、回答曲解 | 甲地被答成乙地，引用充分但结论 FAIL，值 F1 为 0。两人住址交换时值集合 F1 仍为 1，配对事实检查捕获错误。 |
| 存储实际损害 | 预测动作声称无变化，观测显示原正确值被覆盖；损坏率为 1。只有动作、缺少前后视图时损坏率为 NOT_SCORED。原文改写与缺历史版本各自被检出。 |
| 全 UNKNOWN | 两题中真正未知 1、错误拒答 1、覆盖率 0、双时间正确率 0.5。 |
| 缺预测、技术失败、缺断言标注 | 5 个分配中 PASS 1、ERROR 1、NOT_RUN 2、已执行但缺标注 1。技术失败分母 3，未执行分母 5，双时间准确性分母 1。 |
| 路径和费用 | 断连路径、浏览辅助边、非法时间版本、伪造版本、合法但不足的路径都被检出；参考边缺字段时资格待评。两次示例调用延迟 10 / 30 ms，p50 为 20 ms，p95 为 29 ms。缺价时费用保持未知。 |
| 参考组尚未穷举 | 只引另一条可见来源时，部分参考给出 NOT_SCORED，完整参考判 FAIL；引用越截止来源的结果均为 FAIL。合法证据和原始回答文本齐全，但缺少独立语义标注时，整题待评。 |

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_next_independent_scorer.py
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_next_independent_scorer.py tests/test_next_evidence_answer.py
```

专项 10 项通过，连同既有回答与旧评分入口回归共 45 项通过，付费调用为 0。对抗验收使用人工构造数据，只验证评分器是否识别预设错误。[可执行对抗样例](../../../tests/test_next_independent_scorer.py)
