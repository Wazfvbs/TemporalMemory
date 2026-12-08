# TemporalMemory 项目结构与开发计划
source: architecture | docs/plan/ARCHITECTURE.md
source: tasks | docs/plan/HISTORY_TASKS.md
source: tasks | docs/plan/NEXT_TASKS.md
source: tasks | docs/plan/ROADMAP_TASKS.md
source: design | docs/plan/DESIGN.md
source: evidence | docs/plan/HISTORY_EVIDENCE.md
source: evidence | docs/plan/NEXT_EVIDENCE.md

更新于 2026-12-02。Wave 0 通过 407 项独立后端及护栏测试。Gate 1 的六项设计已获批准，Wave 1 用双时间查询、写入故障、冻结分页与澄清确认核对其实现。[Wave 0 验收](docs/validation/next/WAVE0_BASELINE.md) · [Gate 1 判定单](docs/validation/next/GATE1_DESIGN_REVIEW.md) · [Wave 1 验收](docs/validation/next/WAVE1_ACCEPTANCE.md)

## 阅读与维护方式

| 文档 | 作用 |
| --- | --- |
| [模块结构](docs/plan/ARCHITECTURE.md) | 八个新核心模块及接口、前端、观察、旧实现和工程支撑的边界、文件归属与有向调用 |
| [历史任务](docs/plan/HISTORY_TASKS.md) | Phase 0–6、旧 core/v2、P5 评测、时间三阶段、工作台和历次查询改进 |
| [独立后端任务](docs/plan/NEXT_TASKS.md) | 独立重构阶段、四批修复、真实诊断、可视化观察、未完成的验收和切换 |
| [后续增量与研究候选](docs/plan/ROADMAP_TASKS.md) | 尚未排期的增量能力、需要契约演进的研究方向；不表示本轮获准实施 |
| [设计与决策映射](docs/plan/DESIGN.md) | 需求、共享契约、模块内部职责、流程、时间规则、实验协议和取舍 |
| [历史验收依据](docs/plan/HISTORY_EVIDENCE.md) | 历史任务的原始结果、限制和定位 |
| [独立后端验收依据](docs/plan/NEXT_EVIDENCE.md) | 新实现的离线、Mock、真实结果及剩余缺口 |

`component:` 引用模块，任务 `{#id}` 永久稳定；任务改名不换 ID。模块与任务只在各自文件中定义一次，设计和验收通过 `applies-to:` 引用。`files:` 标识文件归属，`connects:` 描述调用或读写，不把模块图当作某次执行轨迹。

状态含义：`[x]` 为标题所述交付已完成；`[ ]` 为待办或待验证；`[~]` 为实际进行中；`[!]` 为已有明确外部阻塞。一次实验“运行并归档完成”不等于“业务验收通过”。历史冻结、被替代和可选研究用标题、正文及 increment 标识，不扩充解析器状态。

`from: now` 表示近期计划，不自动表示已开工；`roadmap` 是已提出的后续计划；`backlog` 是可选候选。`blocked-by:` 记录阻塞原因，不能当成可执行的任务依赖。模块先决关系才使用 `needs:`；不为所有调用重复增加先决边。

ProjectStructureMap 从根 `PLAN.md` 读取上述七份来源，并按任务定义汇总当前状态。查看 M 时选择 `m-memory`，可按 M1 至 M4 的 `increment` 筛选任务。后续只在任务定义处更新复选框，验收记录保留每次运行的日期、输入和结果。

## 当前基线与下一步

当前新核心是 `src/temporal_memory_next/`，数据库独立位于 `runs/temporal-memory-next/`；观察演示使用 `runs/observability/`。旧包及其实验保留，默认主入口的一次性切换尚未验收，不把旧 core/v2 的“新”误解为当前独立新包。

当前接口契约包为 **1.5.0**。独立评分器与四方案离线对照已运行，历史 Next 调用原始文件的补齐状态见 [Wave 4 验收记录](docs/validation/next/WAVE4_ACCEPTANCE.md)。读取视图 `next-read-view-v4`、回答证据 `next-evidence-v7` 与批量协议沿用，排队运行可显式取消。分层回放在 48 道题上逐项比较完整视图、候选、证据、引用与回答。[1.4.0 版本说明](docs/contracts/v1.4.0/RELEASE_NOTES.md) · [Wave 3 验收](docs/validation/next/WAVE3_ACCEPTANCE.md) · [Wave 2 规模对照](docs/validation/next/WAVE2_SCALE.md)

11 月 24 日 S 的五项语义任务取得 38 份结构化结果，另有 2 次失败。11 月 25 日 M 的三个固定输入场景共 4 项测试通过，同批独立后端回归 319 项通过。真实链路尝试了前两条写入，均在 S 抽取时收到 HTTP 503，M 收到 0 条提案，其余 4 条写入和 2 条查询未执行。[S 验收](docs/validation/next/SEMANTIC_TASKS_V1.md) · [M 验收](docs/validation/next/MEMORY_IDENTITY_V1.md)

[M2 判定表](docs/plan/DESIGN.md#m2-项目别名判定表)已通过工程验收，本轮真实诊断共 9 次请求。M1 的三个真实场景、11 月 5 日全链路诊断遗留的八个查询继续独立跟踪。[项目范围诊断](docs/validation/next/PROJECT_SCOPE_RECALL_V1.md) · [全链路诊断](docs/validation/next/NEXT_BOUNDARY_LIVE_20261105.md)

## 范围和原记录索引

| 原始资料 | 在结构化计划中的归宿 |
| --- | --- |
| [PROJECT](docs/PROJECT.md) 的目标、RQ1–4与范围；[原方案](docs/archive/design/PROJECT_V0_3_20261123.md)的P0/P1/P2 | DESIGN 需求/研究规则；历史任务与后续研究候选 |
| [TASKS](TASKS.md)、[DEVLOG](docs/DEVLOG.md)、[DECISIONS](docs/DECISIONS.md) | 两份任务文件及对应证据；按较新的具体验收解决历史状态冲突 |
| [ARCHITECTURE](docs/archive/legacy/ARCHITECTURE.md)、[PHASE2_POLICY](docs/archive/legacy/PHASE2_POLICY.md) | 冻结的旧核心、模型、图谱模块及历史任务 |
| [PHASE3_MODELS](docs/archive/legacy/PHASE3_MODELS.md)、[PHASE3_VERIFICATION](docs/archive/legacy/PHASE3_VERIFICATION.md)、[PHASE4_GRAPH](docs/archive/legacy/PHASE4_GRAPH.md)、[PHASE4_VERIFICATION](docs/archive/legacy/PHASE4_VERIFICATION.md) | 早期模型/图谱交付与证据 |
| [PHASE5](docs/PHASE5.md) §1–40.18 | 原评测、审批、协议、断言/时间演化、两代界面、旧 v2、查询和数据空间改进 |
| [BACKEND_REFACTOR_PLAN](docs/archive/design/BACKEND_REFACTOR_PLAN_20261103.md)、[BACKEND_MODULE_DESIGN](docs/architecture/BACKEND_MODULE_DESIGN.md) | 新八模块、共享职责与扩展边界；旧渐进替换方案保留为设计历史 |
| [NEXT_ACCEPTANCE_PLAN](docs/validation/next/NEXT_ACCEPTANCE_PLAN.md)、[NEXT_BATCH1](docs/validation/next/NEXT_BATCH1_ACCEPTANCE.md)、[NEXT_BATCH2](docs/validation/next/NEXT_BATCH2_ACCEPTANCE.md)、[NEXT_BATCH3](docs/validation/next/NEXT_BATCH3_ACCEPTANCE.md)、[NEXT_BATCH4](docs/validation/next/NEXT_BATCH4_ACCEPTANCE.md)、[NEXT_BATCH5](docs/validation/next/NEXT_BATCH5_ACCEPTANCE.md) | 独立重构阶段、修复批次与复杂测试矩阵 |
| [REBUILD_DIAGNOSTIC](docs/validation/next/REBUILD_DIAGNOSTIC_20261105.md)、[NEXT_BOUNDARY_REFACTOR](docs/architecture/NEXT_BOUNDARY_REFACTOR.md)、[NEXT_BOUNDARY_LIVE](docs/validation/next/NEXT_BOUNDARY_LIVE_20261105.md) | 真实失败归因、四边界替代设计、未完成查询验收 |
| [OBSERVABILITY](docs/guides/OBSERVABILITY.md) | 可选观察适配、Mock 实测与细粒度追踪边界 |
| [QUERY_DIAGNOSTIC](docs/archive/legacy/QUERY_DIAGNOSTIC_20261030.md)、[QUERY_REPAIR](docs/archive/legacy/QUERY_REPAIR_20261030.md)、[RELEASE_READINESS](docs/archive/legacy/RELEASE_READINESS.md) | 冻结旧链的查询修复与未完成发行条件 |
| [前端设计](frontend/前端设计.md)、[课程报告](docs/reports/TemporalMemory_课程项目报告_王有强.docx) | 既有视觉设计和展示资产；报告不是新的实验结果 |

原文中的建议目录、候选技术、早期截止日和复选框不会自动覆盖新的实现状态。历史待办若已被新架构接管，只保留其来源与承接说明；不要求同时维护两条在线主链。这个计划整理不等于新增算法、付费预算、迁移、发行或远程推送授权。

## Decisions

- 新开发以 temporal_memory_next 为核心，禁止导入旧 temporal_memory；旧库、源码、gold 和实验结果冻结，不自动迁移或重新抽取。
- 采用 A/M/T/S/R/G/I/E 八模块；API、前端、装配、观察和工程支撑是外围职责，不因结构图分组增加新的业务框架。
- M 唯一裁定记忆变化，T 唯一负责时间规则，R 返回候选及覆盖，S 提供语义提案；A 编排，I 落实存储和传输，G 只投影已提交记忆，E 独立评分。
- 来源、断言、聚合记忆、版本和推导依据分开；偏好缺少日期不妨碍保存，观察时间不自动补出有效边界，新消息不自动覆盖旧事实。
- 查询先限定 known_as_of 可见版本，再召回、绑定、检查适用性和生成证据回答；直接召回可独立运行，图谱最多一至两跳。
- 一项业务判断只设一个主责；外部边界保留必要格式、引用和事务检查，内部不重复解析或逐层添加样例规则。
- 共享 Python 用例保持真实执行权，React Flow 展示运行，Phoenix 观察调用，Kedro-Viz 展示声明架构；静态关系不冒充运行或完整数据血缘。
- 原 19 题批准范围、V3 协议和原预测保留；结构化诊断与自然语言端到端评价分开，模型错误、UNKNOWN、partial、NOT_RUN 和传输失败分别统计。
- B2 与 Ours 共用写入；无实际图路径不能声称图谱增益。Graphiti 需固定版本和公平配置后另行验收，当前不宣称准确性已经对齐。
- 修改前先明确需求和契约，优先整体收敛职责；可选 P2 能力不提前铺框架。真实批量、正式 validation/test、主入口切换和发行仍需对应验收与预算确认。
