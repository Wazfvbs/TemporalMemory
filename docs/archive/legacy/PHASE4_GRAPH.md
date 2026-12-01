# Phase 4 时序图谱与证据路径

> **历史归档（2026-11-23 整理）**：正文保存当时的方案与结果，仅调整文档链接；其中“当前”“最新”和“下一步”均按原时点解释。当前需求见 [PROJECT](../../PROJECT.md)，当前实现见 [模块结构](../../plan/ARCHITECTURE.md)，目录见 [归档索引](../README.md)。

状态：2026-10-15 已实现。下列研究规则由用户逐项确认；实际验证见 [PHASE4_VERIFICATION.md](PHASE4_VERIFICATION.md)。

## 确认的规则

1. 只把已接受事实的 `subject —predicate→ object` 投影为图边，CONFIRM/IGNORE 候选不建边。以用户范围内的原文精确识别实体，仅使用显式配置的别名，不按相似度或共同提及补边。
2. “系统最新认知”和“指定日期有效”分开，均可指定 `known_at`。时间和条件采用确定、不确定、不成立的保守检查；未知截止日继续表示未知。计划保留 modality，不解释为已完成行为。
3. 最多 2 条事实边，允许反向查找并标明原始方向。结果逐步返回事实、修订、来源、时间和条件，只表示证据关联。首版使用结构化查询和 HTML 导出，不新增自由问答模型。

替代关系独立作为审计记录，不参与事实边路径遍历；每条替代审计必须引用实际 SUPERSEDE 事件、两侧事实及新来源。

## 安装与开发回放

```powershell
.\.venv\Scripts\python -m pip install -e ".[dev,graph]"
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python scripts/verify_phase4.py --output runs/phase4
```

打开 `runs/phase4/graph.html` 查看 2026-10-15 的查询与路径；`latest.html` 展示系统最新认知；`history.html` 展示 2026-09-10 的历史日期。`report.json` 包含完整证据、夹具版本、依赖版本和 10 项功能检查。

输入是人工结构化的中文合成夹具 `data/samples/phase4_graph.json`，没有调用真实模型，也不读取 `.env`。HTML 使用 PyVis 随包提供的 vis-network 资源，文件内嵌脚本和样式，不依赖 CDN。支持缩放、实体定位、边证据、路径选择与事实表；本次会话无可用浏览器，实际布局和交互仍需人工打开验收。

## 对已有数据库导出

```powershell
.\.venv\Scripts\python scripts/export_graph.py `
  --database runs/memory.sqlite3 --user your-user-id `
  --start user --mode date --day 2026-10-15 `
  --output runs/phase4-export/graph.html
```

数据库路径必须存在，CLI 使用 SQLite `mode=ro`，不创建表、不修改原数据库。输出 HTML 与同名 `.json` 证据路径；输出路径不能覆盖数据库或别名配置。`--start` 和 `--target` 使用事实中的精确实体名或显式别名。

可选项：

- `--known-at 2026-10-15T12:00:00+08:00`：当时系统已知的事实修订与来源，时间必须带时区。
- `--mode latest|date|history`：date 必须带 `--day`；其他模式不允许附带日期。
- `--max-hops 1|2`、`--target 实体名`、`--predicate reading`：限制路径；predicate 可重复指定，空列表表示不限。
- `--directed`：只沿原始事实方向遍历；默认允许反向查找，事实本身不会因此变为反向事实。
- `--condition 导师批准`：调用方明确声明已满足的条件，精确匹配；不从路径或模型自行推断条件成立。
- `--certain-only`：隐藏不确定证据；缺少条件或日期边界的路径会被过滤。
- `--config configs/phase4.example.json`：显式别名配置。该示例不是默认启用的规范化规则。

谓词筛选限制路径搜索；HTML 同时显示符合时间/条件视图的全部事实，便于检查上下文。审计面板独立展示该认知快照的替代历史，不表示这些历史事实属于当前日期视图。

## 程序接口

```python
from datetime import date
from temporal_memory.contracts.graph import PathQuery
from temporal_memory.graph import GraphProjector
from temporal_memory.reasoning import EvidenceReasoner, validate_path
from temporal_memory.graph.visualization import export_html
from temporal_memory.storage import SQLiteStore

with SQLiteStore("runs/memory.sqlite3", read_only=True) as store:
    snapshot = GraphProjector(store).refresh("your-user-id")
query = PathQuery(start="user", mode="date", day=date(2026, 10, 15))
answer = EvidenceReasoner(snapshot).query(query)
for path in answer.certain + answer.uncertain:
    validate_path(snapshot, query, path)
export_html(snapshot, "runs/phase4-export/graph.html", answer=answer)
```

`GraphSnapshot` 保存用户、known_at、别名版本、节点、每条边的 `FactRevision` 与来源、替代审计。节点 ID 按用户和规范标签稳定生成；边 ID 按用户和 fact_id 稳定生成。事实取代、取消或 MERGE 来源后再次 `refresh`，新快照反映变化，已持有的旧快照保持不变。

图从 SQLite 同一读事务重建，不另建可写图数据库或边表。小数据下全量刷新足够简单，避免两套存储同步失效；代价为每次刷新完整读取该用户事实与来源。`to_networkx` 提供独立 `MultiDiGraph` 副本，保留相同端点的多条事实；修改副本不会改变快照或 SQLite。

## 时间、条件和路径状态

| 视图 | 入选事实 | 含义 |
| --- | --- | --- |
| latest | 认知快照中尚未系统失效的陈述 | 最新接受的陈述；不保证今天现实有效，可能包含计划、取消陈述或已结束但尚未修订的事实 |
| date | 在 day 不被已知边界排除的事实，包括历史版本 | 完整闭区间覆盖 day 才确定；缺少边界时单列不确定 |
| history | 该认知快照可见的每个事实的最新修订 | 用于历史关系检查；不是把同一事实的各次存储快照重复建边 |

指定 `known_at` 时先选择当时可见的最新修订与来源，再应用视图。事实世界日期与系统获知时刻仍独立。

路径必须在同一日期可相容：计算各条事实的起点最大值、终点最小值；已知边界互相排斥则丢弃。没有查询日期时，完整区间的非空交集仅证明存在共同适用日期，不说明今天有效。任何一条事实缺少边界，时间状态仍为不确定，不能借另一条边的完整日期补齐它。

`common_dates` 保存相容范围的已知约束；是否确定仍取决于 `temporal_state`，不能单凭这个范围把缺失边界当作已补全。未明确满足的条件使 `condition_state=uncertain`；不推断不同条件相容、互斥或已满足。计划及取消标签逐条原样保留。

结果分别包含 `certain` 与 `uncertain`；已排除的路径不作为证据返回。无符合路径时是 `insufficient_evidence`，表示不足以判断；预算耗尽且无结果时是 `search_incomplete`。默认最多 100 条返回路径、10000 次邻接扩展；截断明确设置 `truncated=true`，不能据此证明不存在其他路径。只枚举无重复节点的简单路径，不通过自环或重复边构造结论。

`PathAnswer` 保存用户、known_at、别名配置、查询与快照 SHA256。每步带完整事实修订、来源和遍历方向；`validate_path` 重新核对来源、连通性、方向、跳数、时间、条件与状态，拒绝被篡改的证据。HTML 导出前也校验结果与快照一致。

## 限制

- 别名须由调用方明确提供，不允许链或循环；原始事实和来源不被改写。同名不同实体仍需在输入中明确区分；未实现模型实体消歧。
- 结构化关联查询不等于自然语言问答，更不证明因果、现实真实性或计划已经完成。
- 图谱提升、路径指标和性能规模效果需要 Phase 5 的独立实验；本阶段只验证功能与可追溯性。
- 导出包含所选用户的来源原文，应按本地数据管理；默认产物在已忽略的 `runs/`，不自动发布或上传。
- HTML 模板使用 PyVis 的随包资源路径，升级 PyVis 时需检查离线资源与模板兼容性。

接口参考：[NetworkX MultiDiGraph](https://networkx.org/documentation/stable/reference/classes/multidigraph.html)、[PyVis 文档](https://pyvis.readthedocs.io/en/latest/documentation.html)。
