# Wave 3 双轨分层回放

2026-12-02 的离线回放覆盖 8 个会话、64 条原始消息和 48 道查询。48 个配对在候选、版本、视图、绑定、证据和回答上均一致，未出现超出会话或获知截止的来源。独立对照未批准的草案，42 题的状态相符，33 题引用了至少一组所列充分来源。这两项同时满足的 33 题中仍可发现内容偏差。付费调用为 0。[完整机器报告与逐步轨迹](WAVE3_LAYERED_TRACES.zip)

## 执行边界与分母

| 观察对象 | 单轨 | 两条轨迹合计 |
| --- | ---: | ---: |
| 来源写入 | 64 | 128 |
| 写入用例 completed / needs_clarification / partial / incomplete | 62 / 2 / 0 / 0 | 124 / 4 / 0 / 0 |
| 查询执行完成 / 技术失败 / 未执行 | 48 / 0 / 0 | 96 / 0 / 0 |
| 证据状态 supported / unknown | 35 / 13 | 70 / 26 |
| 证据状态 partial / needs_clarification / conflicting / unsupported | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |

[原文夹具](../../../data/fixtures/next-layered-v1/README.md)含 97 个独立语义提案、一次同句撤回未提出新日期的空提案和 48 个查询意图。候选比较和路径绑定只使用本次召回的记录。提案作者读取原始来源和问题，完成首次双轨预测后，独立诊断程序才读取预期草案。语义层使用离线替身，模型准确率、人工标注定稿和正式科研结论均待后续验收。

两条轨迹使用新建的独立 SQLite 文件。前缀轨按预先声明的检查点逐步写入，到达检查点立即提问。全量轨写完该会话后使用完全相同的原始问题、`reference_at`、`known_as_of` 提问。逻辑提交时钟固定为 2030-01-01T00:00:00Z。来源自己的 `known_at` 和 `message_at` 保持原值，实际执行耗时单独记录。

## 如何读取机器报告

[证据压缩包](WAVE3_LAYERED_TRACES.zip)的 SHA-256 为 `0a63d6065bf9b00a6ca76aeea4b5d7a7cd19c03b8d0755a4a3e8476bf622434c`。已核对压缩包完整性及四个成员与本机运行工件逐字节一致。本机工件位于 `runs/wave3-layered-acceptance-20261202/`。

| 文件 | 读取方式 |
| --- | --- |
| `writes.jsonl` | 128 条，按 `mode + source.source_id` 查看原文及双时间。每条记录有提案、各提案的 R 候选与覆盖、比较、决定、提交版本、待澄清原因、写后采用视图与版本链、真实阶段事件。 |
| `queries.jsonl` | 96 条，按 `mode + query_id` 查看问题与已写入消息数、解释意图、R 候选、S 绑定、逐事实与路径资格、证据、回答、引用、同截止视图和版本。沿来源标识连接同模式的写入记录。 |
| `comparison.json` | 每个问题各有两份规范化 SHA-256 和逐层差异、越界来源列表。比较剔除执行期随机分页标识，仍比较下一页、页数和资格。阶段事件的随机标识、耗时无需相同，原值保存在轨迹中。 |
| `diagnosis.json` | 全量轨 48 条草案对照，逐题保存状态、证据角色、可替代来源组、各阶段能追到的来源、最早可观察差异、实际回答及待审核的自由文本要求。 |

## 最早差异与可复核实例

机器诊断沿各阶段检查「组内共同充分、组间可替代」的来源。以下是 15 道未满足草案引用组的问题，列的是最早缺失来源的阶段。阶段归因用于定位复核点。对撤回、澄清、被排除的时间路径等情况，需要结合证据角色决定是否应向回答提供见证来源。

| 首次差异 | 题目 | 轨迹所见 |
| --- | --- | --- |
| S 提案 | NX04-Q04 | E06 在同句中撤回延期说法，未产生新日期提案。实际截止日期正确，草案还要求引用 E06。 |
| M 提交 | NX06-Q03、NX08-Q01 | 未指明是哪位陈晨的行程，以及与原纪要矛盾的邮件，写入均留待澄清。查询分别给出 unknown 和旧会议安排。草案要求 needs_clarification 和 conflicting。 |
| M 采用视图 | NX04-Q06 | 8000 元预算撤回后退出当前采用视图。查询返回 unknown，未引用原断言及撤回作为解释。 |
| S 候选绑定 | NX05-Q02、NX05-Q03、NX05-Q04、NX06-Q02、NX06-Q06、NX07-Q06、NX08-Q06 | 已召回候选中的取消计划、计划条件、个人称呼或上下文来源没有进入绑定。三跳请求显式记录超过上限，最终状态为 unknown，草案期望 unsupported。 |
| A 证据 | NX04-Q05、NX05-Q05、NX07-Q03、NX07-Q05 | 当前截止日缺少解释两次变化所需的直接引用。未满足条件的计划与时间不匹配的边也没有成为回答的见证引用。 |

NX03-Q06 另揭示状态与引用均相符时的内容偏差。题目询问最近一次明确报告的居住地，实际回答列出苏州、杭州、苏州、上海。晚获知的历史区间被作为独立记录保存，当前意图和绑定没有把「最近一次明确报告」限制成单次观察。NX02-Q05 回答了没有实施 Rust 迁移，未说明讨论和决策状态。NX01-Q04 指出 Java 是周宁的偏好，未显式说明本人的证据缺口。这些案例说明逐题蕴含核对仍有独立作用。

## 复现

在仓库根目录执行以下 PowerShell 命令。运行目录须为新路径，以便保留既有轨迹。单元测试覆盖所有原文换编号、候选缺失、各阶段来源引用、技术缺夹具、截止隔离、已有运行保护和 NOT_RUN 分母。

```powershell
$out = Join-Path 'runs' ('next-layered-' + [guid]::NewGuid().ToString('N'))
.\.venv\Scripts\python.exe -X utf8 scripts/run_next_layered_replay.py run --output $out
.\.venv\Scripts\python.exe -X utf8 scripts/run_next_layered_replay.py diagnose --run $out --draft data/acceptance/next-v0.1-draft/expected.draft.jsonl
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_next_layered_replay.py
```

本轮两个 CLI 子命令均退出 0，专项测试 3 passed。草案状态 `answered` 与输出 `supported` 对照，`unknown`、`needs_clarification`、`unsupported`、`conflicting` 各自独立对照。证据组检查仅表明引用包含相应集合，额外引用的精度、完整事实字段、语义蕴含以及能力适用分母留给独立评分与人工审核。
