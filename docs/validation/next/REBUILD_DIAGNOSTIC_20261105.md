# TemporalMemory Next：真实服务预检与模块诊断报告

> **文档用途**：这是当时的验收计划或运行报告，保留其配置、成功、失败与未执行项；不随新实现回改结果。当前契约与验收见 [版本说明](../../contracts/v1.0.0/RELEASE_NOTES.md)，相关记录见 [验收索引](../README.md)。

日期：2026-11-05（Asia/Shanghai）。对象：当前未提交的 temporal_memory_next 工作树。仅测试与分析，未修业务代码。

## 1. 执行范围与结论

**未完成 64 消息/48 查询的真实模型端到端测试。** 新入口默认 Mock；RemoteModelAdapter 尚未提供真实语义链路。没有临时编写新生产适配器或改用旧链路冒充新链结果。

实际执行：2 次真实外部请求、3 项本机真实 HTTP 检查、34 项固定输入模块诊断、原有 11 项测试。
34 项模块诊断为 12 PASS / 22 FAIL / 0 ERROR。它们是针对缺口选择的复现探针，不是随机抽样，不能解释为系统准确率或失败率。
原有 11 项仍通过，说明旧测试覆盖不足，不代表新增复杂需求已经满足。

本地模型替身只提供固定提案或回答，隔离程序行为；不读取预期文件，不计作真实语义理解。测试库均在本次 runs 目录，无用户库迁移或重算。

## 2. 真实外部请求（完整列表）

| 服务 | 模型 | 结果 | 实测耗时 | 用量 |
| --- | --- | --- | --- | --- |
| QWEN | Qwen/Qwen3.5-35B-A3B | ReadTimeout | 60.539 秒 | 未知（超时无 usage） |
| BGE | BAAI/bge-m3 | 成功，1024 维 | 0.409 秒 | {"prompt_tokens": 16, "completion_tokens": 0, "total_tokens": 16} |

两次请求均直接使用本机 .env 对应服务，密钥仅在内存请求头使用。Chat 为连接探针，max_tokens=min(配置,512)，不属于冻结语义 Prompt 或端到端查询；没有 Schema 抽取成绩。
Qwen 单次 60.539 秒 ReadTimeout，未重试、未更换模型或提高超时；不能据此判定是网络、服务排队还是推理耗时，也不能据此归因模型理解能力。
BGE 报告 16 输入 Token；Qwen 用量未知。两次请求费用均未知，不能报 0 元。外部请求总计 Qwen 1、BGE 1；新应用链路真实模型调用 0。

## 3. 真实本机 HTTP（独立库，检查结束后已关闭服务）

| 检查 | 预期 HTTP | 实际 HTTP | 结果 |
| --- | --- | --- | --- |
| health | 200 | 200 | PASS |
| timestamped_message | 200 | 422 | FAIL |
| timestamped_query | 200 | 422 | FAIL |

带时间消息和查询均在输入校验处被拒绝，未执行 Mock 提案或产生事实。TestClient 的 P23 与真实 TCP 检查结果一致。

## 4. 全部模块诊断结果

| ID | 检查 | 主责/涉及模块 | 结果 |
| --- | --- | --- | --- |
| P01 | 新入口能否装配真实语义适配器 | S / I / bootstrap | FAIL |
| P02 | 独立包无旧包导入 | 架构 | PASS |
| P03 | 无日期三值偏好普通召回 | A / M / R | PASS |
| P04 | 未知结束日不能证明远期有效 | T | FAIL |
| P05 | 明确闭区间端点与区间外 | T | PASS |
| P06 | SQLite 往返保留明确日期 | I | FAIL |
| P07 | 更正后按旧截止恢复旧版本 | M / A / I | FAIL |
| P08 | 知识截止之后的来源不进入见证 | A / R / T | FAIL |
| P09 | 撤回记忆退出当前答案 | A / M | FAIL |
| P10 | 重复来源聚合及版本保留 | M / I | PASS |
| P11 | 跨会话目标不可修改 | M / I | FAIL |
| P12 | 51 条完整范围读取不得隐瞒截断 | R | FAIL |
| P13 | 有界候选检索如实标记截断 | R | PASS |
| P14 | 类型过滤不放行已知水果 | R | FAIL |
| P15 | 问题契约能表达模态与条件 | S/contracts | FAIL |
| P16 | 回答越界引用不可直接输出 | A / S | FAIL |
| P17 | 回答模型失败后保留证据并回退 | A | FAIL |
| P18 | 各自最新不能证明两边曾同时成立 | T / G | FAIL |
| P19 | 指定历史日排除不相容路径 | T / G | PASS |
| P20 | 来源引用不匹配拒绝落库 | I | PASS |
| P21 | 一个 ChangeSet 的事务原子性 | M / I | FAIL |
| P22 | 源提交失败前不能发完成事件 | A | FAIL |
| P23 | 合法带时区 JSON 日期可进入 API | API | FAIL |
| P24 | 完成运行在服务重建后可读 | I / API | FAIL |
| P25 | SSE 从最后序号恢复 | I / API | FAIL |
| P26 | 图谱完成事件必须对应实际投影 | A / API | FAIL |
| P27 | 重复同请求不得再次调用模型或新增版本 | A / I | FAIL |
| P28 | 查询不能忽略已给定时间资格的语义状态 | A / S | FAIL |
| P29 | 评分器能区分相同引用数的正确与错误答案 | E | FAIL |
| P30 | 跨年昨天按请求时钟解析 | T | PASS |
| P31 | 抽取失败后原文仍可查 | A / I | PASS |
| P32 | 两跳路径返回中间事实来源 | G | PASS |
| P33 | 普通查询关闭图谱仍正常 | A / G | PASS |
| P34 | 记忆模块的视图选择能过滤撤回 | M | PASS |

## 5. 每项失败的代码依据与模块分析

路径均相对于 src/temporal_memory_next；代码位置针对本次冻结工作树。实际输入、预期和输出完整保存在 module_results.json。

| 证据 | 主责 | 位置 | 原因及观察 | 性质 |
| --- | --- | --- | --- | --- |
| P01 | S/I 装配缺失 | bootstrap.py:14；adapters/model.py:12 | 默认 Mock，远程类缺少四项语义方法；不是模型抽取错误。 | 能力未实现 |
| P04 | T 未知边界规则 | temporal/qualify.py:22 | valid_to=None 被当成无上界，远期历史查询返回 supported。 | 局部规则错误 |
| P06 | I SQLite 反序列化 | adapters/sqlite.py:26 | 日期被 JSON 编为字符串后用严格 Python 对象校验，读取抛 date_type。 | 局部适配错误 |
| P07 | M 历史视图＋A 接线 | application/query.py:38；adapters/sqlite.py:104 | 按旧截止未恢复 09-10，只返回 unsupported，还把未来 10-15 放入 witnesses。 | 历史读契约缺失 |
| P08 | A/R 截止应用位置 | application/query.py:38,89 | 未来记录虽未进入支持证据，仍进入 witnesses、qualifications 和可见计数。 | 流程边界缺陷 |
| P09 | A 绕过 M 视图选择 | application/query.py:38；memory/views.py | 已撤回记录进入确定答案；P34 证明 M.select_view 本身能过滤撤回。 | 模块接线错误 |
| P11 | I 事务目标范围 | adapters/sqlite.py:133 | 目标按 memory_id 读取，未核对 session；受控夹具可更改另一测试会话。 | 局部领域约束缺失 |
| P12 | R 覆盖信息 | retrieval/search.py:41 | 51 条匹配只返 50 条，却把 truncated 标成 false。 | 局部实现错误 |
| P14 | R 类型过滤 | retrieval/search.py:37 | 查编程语言时若无该类型匹配，会退回原集合，已知 fruit 的苹果也返回。 | 局部实现错误 |
| P15 | S 查询契约 | semantic/contracts.py:28 | QueryNeed 没有模态或条件字段，无法结构化传递这类查询要求。 | 共享契约缺口 |
| P16 | A/S 回答出口 | application/query.py:83 | 不在证据包内的引用 not_in_evidence 原样返回。 | 出口约束未实现 |
| P17 | A 回答失败处理 | application/query.py:83 | 回答超时直接抛出，未形成有证据的回退结果。 | 能力未实现 |
| P18 | T 路径相容性 | temporal/qualify.py:16,29 | 分别在 1 月和 2 月成立的两边，在 latest_known 下被判断整条 supported。 | 共享时间规则不完整 |
| P21 | M/I 事务单位 | memory/service.py:23 | 一个 ChangeSet 内逐项各自提交，第二项失败后第一项仍在。此处是 ChangeSet 原子性，不替用户决定整条消息事务政策。 | 提交契约与实现不一致 |
| P22 | A 事件时点 | application/write.py:27 | 来源保存失败前已发 source completed。 | 局部编排错误 |
| P23 | API 日期映射 | api/schemas.py:9 | 合法 ISO 带时区 JSON 日期被严格 Python datetime 校验拒绝，HTTP 422；真实 TCP HTTP 再次复现。 | 局部传输适配错误 |
| P24 | I/API 运行持久化 | api/routes.py:122 | 运行结果在内存字典，重建服务后原 run_id 返回 404；这里模拟应用实例重建，非强杀进程测试。 | 能力未实现 |
| P25 | I/API SSE 恢复 | api/routes.py:128 | Last-Event-ID=3 后仍返回 1–6，没有 SSE id 字段；只测试重连请求，未做实际长连接中途掉线。 | 能力未实现 |
| P26 | A/API 图谱事件 | api/routes.py:78 | 写入返回 graph_projection completed，但投影函数调用数为 0。 | 局部编排错误 |
| P27 | A/I 幂等 | api/routes.py:60 | 同 source_id 同正文提交两次，抽取执行 2 次、生成 2 版本；未提供独立请求幂等协议。 | 能力未实现 |
| P28 | A/S 状态一致性 | application/query.py:83 | 回答夹具返回 conflicting 文本，AnswerResult.status 却为 supported；不要求直接信任模型状态，但必须消解矛盾。 | 出口契约缺口 |
| P29 | E 实际评分缺失 | evaluation/scorer.py:15 | Python 正确答案与 Java 错误答案在同状态/引用数下得到完全相同 ScoreResult。 | 能力未实现 |

特别说明：P28 探针标题中的“时间资格”不表示它测试了时间解析；实际检查的是回答文本/模型草稿状态与最终结构状态的一致性。

## 6. 哪些是局部错误，哪些需要重新明确边界

- 可局部修正的实现：日期反序列化、HTTP 日期输入、列表截断标记、类型过滤、事件发出时点。这些证据不支持推倒整个架构。
- 已有模块没有正确接入：M.select_view 能过滤撤回（P34），A 查询却绕过它（P09）。应恢复模块主责，而不是在 API 再增加撤回过滤。
- 契约或能力缺失：历史版本按截止读取、条件/模态查询表达、ChangeSet 事务、带证据回答出口、真实语义适配、幂等、运行恢复及实际评分。这些不能仅称为小补丁。
- G 的两跳拓扑和来源通过 P32；时间不相容问题在共享 T 的资格判定，不应另写一套 G 时间规则。
- S 的真实理解能力本轮未测，不能声称模型把苹果抽错；P14 实际证明 R 即使收到明确 fruit 类型也可能错误召回。

本轮没有实施任何修复。后续若用户批准，应先明确上述契约，再修主责模块，并用相同输入重放；本报告不提出再次整体重写的结论。

## 7. 原验收包：全部消息执行状态

所有行均 BLOCKED_NOT_RUN：缺少新链真实语义入口。不是运行失败率 100%，也不是已测试通过。未把结果填成 Mock 预测。

| 消息 ID | 原文 | 结果 |
| --- | --- | --- |
| NX01-E01 | 写研究脚本时我喜欢用 Python；Go 和 Rust 也是我喜欢的编程语言。 | BLOCKED_NOT_RUN |
| NX01-E02 | 我喜欢吃苹果，特别是脆一点的。这里说的是水果。 | BLOCKED_NOT_RUN |
| NX01-E03 | 补充一下，我还是喜欢 Python，之前说喜欢 Go 也没有变。 | BLOCKED_NOT_RUN |
| NX01-E04 | 买电脑时我偏爱苹果公司的 MacBook，不过这和我喜欢吃苹果是两回事。 | BLOCKED_NOT_RUN |
| NX01-E05 | 做一次性的清洗脚本我偏向 Python；写小型服务时偏向 Go。 | BLOCKED_NOT_RUN |
| NX01-E06 | 工作笔记我用 Obsidian，和同事协作写文档时用飞书。 | BLOCKED_NOT_RUN |
| NX01-E07 | 我同事周宁喜欢 Java。那是他的偏好，我没有说自己喜欢 Java。 | BLOCKED_NOT_RUN |
| NX01-E08 | 周末我也喜欢玩《星露谷物语》，但还没有学过游戏开发。 | BLOCKED_NOT_RUN |
| NX02-E01 | 我参与的项目叫星河-01，是一个订单服务；另一个项目叫海棠，是自然语言处理实验。 | BLOCKED_NOT_RUN |
| NX02-E02 | 星河-01 的业务服务使用 Go 开发。 | BLOCKED_NOT_RUN |
| NX02-E03 | 在海棠项目中，我使用 Python 做文本分类实验。 | BLOCKED_NOT_RUN |
| NX02-E04 | 海棠的实验数据存在 PostgreSQL；星河-01 的订单数据也存在 PostgreSQL。 | BLOCKED_NOT_RUN |
| NX02-E05 | 星河-01 的压测脚本用 Python，不是说业务服务从 Go 改成 Python。 | BLOCKED_NOT_RUN |
| NX02-E06 | 再确认一次，海棠的文本分类实验还是 Python。 | BLOCKED_NOT_RUN |
| NX02-E07 | 我还维护一个叫灯塔的个人网站，它的前端使用 TypeScript。 | BLOCKED_NOT_RUN |
| NX02-E08 | 海棠有迁移到 Rust 的讨论，但还没有决定，更没有实施。 | BLOCKED_NOT_RUN |
| NX03-E01 | 我今天住在杭州。这里只是报告今天的情况，什么时候搬来的我记不清了。 | BLOCKED_NOT_RUN |
| NX03-E02 | 我现在住在上海，已经不住杭州了；具体搬家日期我还得查一下。 | BLOCKED_NOT_RUN |
| NX03-E03 | 昨天去杭州开会，当天就回上海了。杭州那次是出差，不是搬回去。 | BLOCKED_NOT_RUN |
| NX03-E04 | 找到了租约：我从 2026-02-01 到 2026-02-28 都住在上海，两端日期都算。 | BLOCKED_NOT_RUN |
| NX03-E05 | 我 2026-03-01 搬到了苏州；只确定搬入日，目前不知道这次会住到哪天。 | BLOCKED_NOT_RUN |
| NX03-E06 | 补录一条 1 月的记录：2026-01-01 至 2026-01-31 我一直住在杭州，两端日期都算。 | BLOCKED_NOT_RUN |
| NX03-E07 | 昨天回上海见朋友，没有在上海居住，晚上回了苏州。 | BLOCKED_NOT_RUN |
| NX03-E08 | 确认一下，今天我的居住地仍是苏州。 | BLOCKED_NOT_RUN |
| NX04-E01 | 星河-01 第一阶段的截止日是 2026-09-10。 | BLOCKED_NOT_RUN |
| NX04-E02 | 更正：星河-01 第一阶段的截止日原本就是 2026-10-15；4 月 1 日说的 2026-09-10 是我抄错了。 | BLOCKED_NOT_RUN |
| NX04-E03 | 海棠项目的截止日也是 2026-09-10，这个没有说错。 | BLOCKED_NOT_RUN |
| NX04-E04 | 再确认，星河-01 第一阶段目前记录的截止日是 2026-10-15。 | BLOCKED_NOT_RUN |
| NX04-E05 | 今天正式决定把星河-01 第一阶段截止日从 2026-10-15 延期到 2026-11-01；不是更正之前的记录。 | BLOCKED_NOT_RUN |
| NX04-E06 | 我刚才想说海棠也延期，但没有这回事。撤回我在这条消息里的延期说法，海棠仍按原安排。 | BLOCKED_NOT_RUN |
| NX04-E07 | 我之前还说过灯塔网站的预算是 8000 元。现在补记这条旧说法，暂时没有单据。 | BLOCKED_NOT_RUN |
| NX04-E08 | 撤回上一条关于灯塔预算 8000 元的断言。我没有可靠数字，也不是说预算变成 0 元。 | BLOCKED_NOT_RUN |
| NX05-E01 | 如果周末有空，我计划学习 Rust 异步编程；这不是已经学完了。 | BLOCKED_NOT_RUN |
| NX05-E02 | 2026-05-05 晚上，我已经完成了 Python 数据处理课程。 | BLOCKED_NOT_RUN |
| NX05-E03 | 我还计划在公司批准差旅后去成都参加技术会议。 | BLOCKED_NOT_RUN |
| NX05-E04 | 公司这次没有批准差旅，所以成都参会计划取消。 | BLOCKED_NOT_RUN |
| NX05-E05 | 我猜下一轮差旅可能会批，但现在没有批准通知。 | BLOCKED_NOT_RUN |
| NX05-E06 | 周末临时要加班，没有空学习；Rust 学习计划还没有执行。 | BLOCKED_NOT_RUN |
| NX05-E07 | 我在 2026-05-17 看完了 Rust 异步课程第一章，整门课还没有完成。 | BLOCKED_NOT_RUN |
| NX05-E08 | 如果下周有空，我打算继续第二章。公司差旅仍未批准。 | BLOCKED_NOT_RUN |
| NX06-E01 | 团队里有两位陈晨：后端组的陈晨和设计组的陈晨，不是同一个人。 | BLOCKED_NOT_RUN |
| NX06-E02 | 后端组陈晨负责星河-01 的接口开发。 | BLOCKED_NOT_RUN |
| NX06-E03 | 设计组陈晨负责海棠项目的展示页面。 | BLOCKED_NOT_RUN |
| NX06-E04 | 我平时叫后端组陈晨为阿晨，这个称呼指他。 | BLOCKED_NOT_RUN |
| NX06-E05 | 阿晨喜欢 Go，这是他告诉我的，不是我的编程偏好。 | BLOCKED_NOT_RUN |
| NX06-E06 | 设计组陈晨喜欢画水彩。 | BLOCKED_NOT_RUN |
| NX06-E07 | 陈晨下周要去深圳。这里我一时忘了说是哪位陈晨。 | BLOCKED_NOT_RUN |
| NX06-E08 | 补充 6 月 14 日的那条：计划去深圳的是设计组陈晨，后端组陈晨没有这项计划。 | BLOCKED_NOT_RUN |
| NX07-E01 | 我在 2026-01-01 至 2026-03-31 参与星河-01，起止两天均包含。 | BLOCKED_NOT_RUN |
| NX07-E02 | 星河-01 从 2026-01-01 到 2026-02-28 使用 Go 开发业务服务，起止两天均包含。 | BLOCKED_NOT_RUN |
| NX07-E03 | 星河-01 从 2026-03-01 到 2026-03-31 使用 Rust 开发业务服务，起止两天均包含。 | BLOCKED_NOT_RUN |
| NX07-E04 | 我从 2026-03-01 到 2026-04-30 参与海棠项目，起止两天均包含。 | BLOCKED_NOT_RUN |
| NX07-E05 | 海棠项目从 2026-02-01 到 2026-02-28 使用 Python 做实验；这里仅确认 2 月，不说明 3 月。 | BLOCKED_NOT_RUN |
| NX07-E06 | 海棠项目采用晨露框架，晨露框架由团队北斗维护。没有说明这些关系的生效时间。 | BLOCKED_NOT_RUN |
| NX07-E07 | 补录：海棠从 2026-03-01 到 2026-03-31 确实也使用 Python 做实验。 | BLOCKED_NOT_RUN |
| NX07-E08 | 我与星河-01 的参与关系已经于 3 月 31 日结束；这不代表项目也在那天结束。 | BLOCKED_NOT_RUN |
| NX08-E01 | 我负责灯塔发布准备，分成部署、文档和演示三部分。 | BLOCKED_NOT_RUN |
| NX08-E02 | 部署清单包含 Docker 镜像、PostgreSQL 备份和 Nginx 配置。 | BLOCKED_NOT_RUN |
| NX08-E03 | 文档工具是 MkDocs；演示录屏用 OBS；任务记录用 Obsidian。 | BLOCKED_NOT_RUN |
| NX08-E04 | 产品同事在会议纪要里写：灯塔演示安排在 2026-07-20 10:00，地点三楼会议室。 | BLOCKED_NOT_RUN |
| NX08-E05 | 行政同事的邮件写：同一场灯塔演示安排在 2026-07-21 14:00，地点二楼会议室。我还没核对哪个安排正确。 | BLOCKED_NOT_RUN |
| NX08-E06 | 发布负责人确认：以行政邮件为准，是 7 月 21 日 14:00、二楼；产品纪要把日期、时间和地点都写错了。 | BLOCKED_NOT_RUN |
| NX08-E07 | 补记部署文档里的另一种说法：使用 PostgreSQL 的备份文件。与 7 月 3 日清单里的备份是同一项，不是多准备一套。 | BLOCKED_NOT_RUN |
| NX08-E08 | Docker 镜像已在 7 月 13 日构建完成；PostgreSQL 备份还没完成，Nginx 配置已检查。 | BLOCKED_NOT_RUN |

## 8. 原验收包：全部查询执行状态

48 题的真实预测均为空，语义正确率和证据 F1 均未计算；预期文件仍为未批准草案。不得删除这些题或用先验答案填补预测。

| 查询 ID | 问题 | 获知截止 | 结果 |
| --- | --- | --- | --- |
| NX01-Q01 | 我喜欢哪些编程语言？ | 2026-04-02T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX01-Q02 | 我喜欢吃什么水果？ | 2026-04-02T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX01-Q03 | 工作笔记和协作文档分别用什么？ | 2026-04-02T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX01-Q04 | Java 是我的偏好还是周宁的？ | 2026-04-02T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX01-Q05 | 我写脚本和小型服务分别偏向什么？ | 2026-04-02T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX01-Q06 | 2025-12-01 我就喜欢 Rust 吗？ | 2026-04-02T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX02-Q01 | 星河-01 的业务服务用什么语言？ | 2026-03-24T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX02-Q02 | 海棠项目目前做文本分类用什么？ | 2026-03-24T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX02-Q03 | 哪些项目用 PostgreSQL？ | 2026-03-24T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX02-Q04 | 星河-01 为什么会同时出现 Go 和 Python？ | 2026-03-24T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX02-Q05 | 海棠已经迁移到 Rust 了吗？ | 2026-03-24T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX02-Q06 | 我参与的项目里，哪个业务服务用了 Go？ | 2026-03-24T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX03-Q01 | 按现在已经知道的信息，我最近报告住在哪里？ | 2026-02-08T10:20:00+08:00 | BLOCKED_NOT_RUN |
| NX03-Q02 | 2026-01-20 我住哪里？ | 2026-02-08T10:20:00+08:00 | BLOCKED_NOT_RUN |
| NX03-Q03 | 现在回看 2026-01-20，我住哪里？ | 2026-04-03T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX03-Q04 | 2026-02-28 我住哪里？ | 2026-04-03T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX03-Q05 | 仅凭 3 月 1 日搬入苏州，能确定 3 月 20 日也住在那里吗？ | 2026-04-03T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX03-Q06 | 最近一次明确报告的居住地是什么？ | 2026-04-03T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX04-Q01 | 星河-01 第一阶段什么时候截止？ | 2026-04-01T09:13:00+08:00 | BLOCKED_NOT_RUN |
| NX04-Q02 | 星河-01 第一阶段的截止日是什么？ | 2026-04-08T12:34:00+08:00 | BLOCKED_NOT_RUN |
| NX04-Q03 | 星河-01 第一阶段现在的截止日是什么？ | 2026-05-13T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX04-Q04 | 海棠项目现在截止日是多少？ | 2026-05-13T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX04-Q05 | 星河-01 的截止日为什么改过两次？ | 2026-05-13T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX04-Q06 | 灯塔预算现在可以确定为多少？ | 2026-05-13T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX05-Q01 | 我已经完成了哪些课程？ | 2026-05-20T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX05-Q02 | 我已经去成都参会了吗？ | 2026-05-20T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX05-Q03 | Rust 课程学习到哪一步了？ | 2026-05-20T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX05-Q04 | 现在能说我已学完 Rust 异步编程吗？ | 2026-05-04T09:13:00+08:00 | BLOCKED_NOT_RUN |
| NX05-Q05 | 第二章一定会在下周完成吗？ | 2026-05-20T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX05-Q06 | 差旅批准了吗？ | 2026-05-20T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX06-Q01 | 谁负责星河-01 的接口开发？ | 2026-06-16T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX06-Q02 | 阿晨喜欢什么编程语言？ | 2026-06-16T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX06-Q03 | 陈晨下周要去深圳，是哪位？ | 2026-06-14T15:55:00+08:00 | BLOCKED_NOT_RUN |
| NX06-Q04 | 计划去深圳的是哪位陈晨？ | 2026-06-16T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX06-Q05 | 设计组陈晨有哪些已知信息？ | 2026-06-16T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX06-Q06 | 因为阿晨喜欢 Go，所以我也喜欢 Go 吗？ | 2026-06-16T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX07-Q01 | 2026-02-15 我参与的项目使用什么业务语言？ | 2026-06-04T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX07-Q02 | 2026-03-15 我参与的项目使用哪些语言？ | 2026-06-04T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX07-Q03 | 按 5 月 4 日已知信息，3 月 15 日我参与的海棠能连到 Python 吗？ | 2026-05-04T14:48:00+08:00 | BLOCKED_NOT_RUN |
| NX07-Q04 | 现在回看 3 月 15 日，我参与的海棠使用 Python 吗？ | 2026-06-04T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX07-Q05 | 4 月 2 日还能用星河-01 的参与关系推我的业务语言吗？ | 2026-06-04T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX07-Q06 | 从我出发，经参与项目、采用框架，查到维护框架的团队。 | 2026-06-04T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX08-Q01 | 灯塔演示的时间地点确定了吗？ | 2026-07-08T13:41:00+08:00 | BLOCKED_NOT_RUN |
| NX08-Q02 | 灯塔演示最终安排在什么时候、哪里？ | 2026-07-14T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX08-Q03 | 文档、录屏和任务记录分别用什么？ | 2026-07-14T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX08-Q04 | 部署清单里有哪些内容？ | 2026-07-14T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX08-Q05 | 哪些部署事项完成了，哪些还没完成？ | 2026-07-14T09:02:00+08:00 | BLOCKED_NOT_RUN |
| NX08-Q06 | 灯塔已经正式发布了吗？ | 2026-07-14T09:02:00+08:00 | BLOCKED_NOT_RUN |

## 9. 原 16 项故障与 12 项边界规范

完整规范均未由正式运行器执行；相关小型复现实验已单独计入第 4 节。下表不将局部探针冒充整个原规范通过，例如 P24 只测完成运行的服务重建，不代表测试了强制中断恢复。

| 原 ID | 规范 | 完整执行状态 | 已有关联探针（部分内容） |
| --- | --- | --- | --- |
| F01 | 模型返回 503 | NOT_RUN_AS_FULL_SPEC | P01 |
| F02 | 输出截断 | NOT_RUN_AS_FULL_SPEC | P01 |
| F03 | 输出不符合契约 | NOT_RUN_AS_FULL_SPEC | P01 |
| F04 | 引用与原文不符 | NOT_RUN_AS_FULL_SPEC | P20 |
| F05 | 事务失败 | NOT_RUN_AS_FULL_SPEC | P21 |
| F06 | 同请求重发 | NOT_RUN_AS_FULL_SPEC | P27 |
| F07 | 同身份不同内容 | NOT_RUN_AS_FULL_SPEC | 无 |
| F08 | 事件断流 | NOT_RUN_AS_FULL_SPEC | P25 |
| F09 | 进程重启 | NOT_RUN_AS_FULL_SPEC | P24 |
| F10 | 回答越界引用 | NOT_RUN_AS_FULL_SPEC | P16 |
| F11 | 回答调用失败 | NOT_RUN_AS_FULL_SPEC | P17 |
| F12 | 候选范围超限 | NOT_RUN_AS_FULL_SPEC | P12, P13 |
| F13 | 证据预算不足 | NOT_RUN_AS_FULL_SPEC | 无 |
| F14 | 跨会话同名 | NOT_RUN_AS_FULL_SPEC | P11 |
| F15 | 评分器负样本 | NOT_RUN_AS_FULL_SPEC | P29 |
| F16 | 多提案局部失败 | NOT_RUN_AS_FULL_SPEC | P21 |
| B01 | 相对日期跨年 | NOT_RUN_AS_FULL_SPEC | P30 |
| B02 | 观察不填区间 | NOT_RUN_AS_FULL_SPEC | P04 |
| B03 | 模糊范围与确定区间 | NOT_RUN_AS_FULL_SPEC | 无 |
| B04 | 日闭区间四边界 | NOT_RUN_AS_FULL_SPEC | P05 |
| B05 | 新旧观察与迟到顺序 | NOT_RUN_AS_FULL_SPEC | P07 |
| B06 | 条件未知与明确无条件 | NOT_RUN_AS_FULL_SPEC | P15 |
| B07 | 多候选纠错目标 | NOT_RUN_AS_FULL_SPEC | 无 |
| B08 | 一边不适用、一边未知 | NOT_RUN_AS_FULL_SPEC | P19 |
| B09 | 否定和疑问不制造正事实 | NOT_RUN_AS_FULL_SPEC | 无 |
| B10 | 同一回答包含事实和计划 | NOT_RUN_AS_FULL_SPEC | P15 |
| B11 | 新核心隔离和模块主责 | NOT_RUN_AS_FULL_SPEC | P02, P33 |
| B12 | JSON 与展示契约 | NOT_RUN_AS_FULL_SPEC | P23 |

## 10. 原有测试与完整性

原有 tests/test_temporal_memory_next.py：11 passed / 1 warning（Starlette httpx deprecation）。未重跑全部旧包测试；不沿用上轮全量数字作为本轮新结果。
运行前后校验 208 个源码、前端、验收数据和旧评测标注文件，内容变化数 0。不包含全部数据库字节的完整扫描；隔离脚本只创建本次目录下的测试库。

原始工件（本地，runs 被 Git 忽略）：

- [全部模块输入输出](../../../runs/next-diagnostic-20261105T092058Z/module_results.json)
- [完整案例状态 CSV](../../../runs/next-diagnostic-20261105T092058Z/case_inventory.csv)
- [真实请求记录](../../../runs/next-diagnostic-20261105T092058Z/live_preflight.json)
- [真实 HTTP 记录](../../../runs/next-diagnostic-20261105T092058Z/http_results.json)
- [原有测试输出](../../../runs/next-diagnostic-20261105T092058Z/existing_tests.txt)
- [源码与数据完整性](../../../runs/next-diagnostic-20261105T092058Z/source_integrity.json)

测试脚本也位于同一 runs 目录，源码未加入生产入口。复跑时必须换新的诊断输出目录，避免在已有探针数据库上重复累积；真实预检复跑会产生新的服务请求。
