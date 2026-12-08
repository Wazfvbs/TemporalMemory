# Wave 3 变形验证与五任务语义参考回放

本次离线执行覆盖 13 项跨用例关系和 12 项语义参考回放，25 项通过，失败、错误和跳过均为 0。所有数据库在单次运行的临时目录中新建。真实模型请求数为 0，真实语义质量回归为 `NOT_RUN`，独立人工复核待完成。[机器报告](WAVE3_METAMORPHIC.json)

## 可复现操作

```powershell
.\.venv\Scripts\python.exe -X utf8 scripts/check_next_metamorphic.py --out runs/temporal-memory-next/wave3-metamorphic.json
Get-FileHash -Algorithm SHA256 runs/temporal-memory-next/wave3-metamorphic.json
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_next_metamorphic.py tests/test_next_semantic_optimization.py tests/test_next_evidence_budget.py
```

机器报告 SHA-256 为 `a9ce3c2ad92a210c7095ce00b7bec597812df19743035b8a4079a5ca6dc87699`。使用 `PYTHONHASHSEED=983` 在新临时目录重复执行，报告字节一致。上述定向测试共 50 项通过，0 项失败或跳过，1 条 Starlette/httpx 依赖弃用警告。[执行程序](../../../scripts/check_next_metamorphic.py) · [定向测试](../../../tests/test_next_metamorphic.py)

## 13 项公开用例关系

所有变形经 `A.remember`、`A.ask`、`A.browse` 或 `A.evidence_page` 运行，分别保留输入、查询状态、可见范围、事实版本、直接引用、累积来源和合法路径。三种问法及普通偏好经离线 Mock 解析；项目、纠错、条件和两跳等复杂场景以人工式构造的原始模型 DTO 替身驱动 S 解码，后续使用正式 M/T/R/G/A 和独立 SQLite。在线模块接收本次输入、来源和候选，执行程序独立检验前后结果。

| 关系 | 实际观察 |
| --- | --- |
| 人名、项目、设备同构换名 | 两组命名均返回 2 跳。将实体映射回同一组位置后，方向、关系和 2 条直接来源相同。 |
| 三种偏好列表问法 | “喜欢哪些东西”“爱好都是什么”“有哪些偏好”返回同一对事实和完整覆盖。 |
| 插入未来来源 | 同一获知截止下，插入前后事实、路径、覆盖与引用完全一致。向后推进截止时才出现新项。 |
| 交换独立事实写入顺序 | 正序、反序数据库的浏览记录与两个公开回答相同。 |
| UTC 与 +08:00 | 两种表示均收录截止时刻恰好可见的一项，下一日的来源保持不可见。 |
| 禁用 G | 开图返回有来源的两跳。关图返回 `unknown`、`graph_disabled`、空路径及空引用；直接查询和全部写入视图保持一致。附加测试验证混合证据仍保留直接引用并披露 `partial`。 |
| 迟到与纠错 | 迟到纠错的消息时间早于初始陈述；只有获知纠错后的查询采用新值并直接引用纠错来源。 |
| 重复与条件 | 两种“有空”表达归入同一条件计划，两条来源均保留。同来源重放未增加提交，询问是否到达返回 `unknown`。 |
| 同名与项目 | 两个项目中同一人承担不同职责；切换项目只返回对应职责与来源。 |
| 多值与预算 | 三项偏好的首屏预算为 2，回答 `partial`。第二页含另一项，两页互斥且合并后等于完整列表。 |
| 路径与获知截止 | 第二条边尚不可见时没有完整路径或直接引用。到达该边获知时刻后返回 2 跳并引用双方来源。 |
| B09 否定与疑问 | “我不喜欢 Java”保留否定。随后提问和尝试将该问句写入都未得到新的肯定偏好。 |
| B10 混合模态 | 输入 NX05 第 7、8 条原文。输出分别说明已完成第一章、尚未完成整门课、下周有空时计划继续第二章，引用两条学习来源。 |

## 语义提示与参考回放

当前任务协议为 `next-semantic-v4`，提示为 `next-semantic-prompts-v4`。抽取指令要求拆分独立谓词与宾语，保留撤回对象的模态、极性和前提，按日期所限定的命题区分属性值、观察与有效边界。旧版 v3、v3.1 提示可以显式选择，历史提示正文摘要受回归保护。[提示定义](../../../src/temporal_memory_next/semantic/prompts.py)

独立补充集共 12 条，分别为 extract 6、compare 2、interpret 2、bind 1、answer 1。覆盖独立职责、对象粒度、撤回、显式项目别名、时间角色、M4 历史段指称与歧义、条件、缺日期澄清、跨项目绑定、未知回答和非法 `context=null`。每条给出输入、供回放的原始输出、需核验的字段或错误及审阅说明。运行中严格解码，核对投影，并对非法字段保留错误位置。另有反向测试故意删掉一项职责或取消预期的 Schema 拒绝，确认两者均会使检查失败。[语义参考草案](../../../data/acceptance/semantic-v2/cases.json)

此参考集由 Codex 根据协议编写，独立人工审核待完成。重复构造的参考响应不衡量模型选中这些响应的概率，归档与新增真实模型输出的对照以及回答蕴含的人工核验需独立执行。参考草案 SHA-256 为 `af9daada43676e0c10d442d2335e643db8661225389358e3220cd6713e7b34a4`。
