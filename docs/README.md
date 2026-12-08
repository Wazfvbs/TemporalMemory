# TemporalMemory 文档导航

先从这里选择阅读路径。当前开发核心是独立后端 `temporal_memory_next`，实现版本 **0.2.0a1**、接口契约包 **1.5.0**。正式主入口切换与发行尚待验收。旧 `temporal_memory` 及其数据、实验继续保留。

## 我想做什么

| 目的 | 从这里开始 |
| --- | --- |
| 安装、启动和验证工作台 | [快速开始](guides/GETTING_STARTED.md) |
| 理解项目要解决什么问题 | [项目需求](PROJECT.md) |
| 理解模块、内部功能和调用边界 | [架构阅读入口](architecture/README.md) |
| 对接 API、前端、模型或 SSE | [完整接口契约](INTERFACE_CONTRACTS.md) |
| 查看独立评分、四方案对照与历史回放 | [1.5.0 版本说明](contracts/v1.5.0/RELEASE_NOTES.md) · [Wave 4 验收记录](validation/next/WAVE4_ACCEPTANCE.md) |
| 查看传输诊断和排队取消 | [契约 1.4.0 版本说明](contracts/v1.4.0/RELEASE_NOTES.md) · [Wave 3 验收](validation/next/WAVE3_ACCEPTANCE.md) · [传输与运行治理](validation/next/WAVE3_STABILITY.md) |
| 查看检索规模、向量与客户端替换证据 | [契约 1.3.0 版本说明](contracts/v1.3.0/RELEASE_NOTES.md) · [Wave 2 验收](validation/next/WAVE2_SCALE.md) |
| 查看 1.2.0 的领域及 HTTP 验收 | [契约 1.2.0 版本说明](contracts/v1.2.0/RELEASE_NOTES.md) · [Wave 1 验收](validation/next/WAVE1_ACCEPTANCE.md) |
| 决定下一步开发什么 | [结构化项目计划](../PLAN.md) → [独立后端任务](plan/NEXT_TASKS.md) |
| 查某轮测试失败的原因 | [验收与诊断索引](validation/README.md) |
| 使用 Phoenix、React Flow 和 Kedro-Viz | [可视化观察指南](guides/OBSERVABILITY.md) |
| 了解 P5 的评测规则和研究历史 | [PHASE5 统一记录](PHASE5.md) |
| 查过去为什么这样设计、做过哪些修改 | [决策记录](DECISIONS.md)、[开发日志](DEVLOG.md) |
| 找旧版本的说明或原设计 | [历史归档](archive/README.md) |
| 阅读课程报告 | [王有强的课程项目报告](reports/TemporalMemory_课程项目报告_王有强.docx) |

## 目录怎么分

```text
docs/
  README.md                 文档导航
  PROJECT.md                当前需求、研究问题与边界
  INTERFACE_CONTRACTS.md    当前接口与模块契约
  PHASE5.md                 P5 协议和完整阶段记录，保留原锚点
  DECISIONS.md              决策历史
  DEVLOG.md                 开发历史
  guides/                   使用与运行指南
  architecture/             需求设计依据与模块边界设计
  plan/                     结构化模块、任务、设计和验收索引
  contracts/v*/              固定版本的 OpenAPI、Schema、清单和变更说明
  validation/next/           独立后端的验收计划、批次报告与真实诊断
  archive/design/           原始方案与被后续决策替代的设计
  archive/legacy/           旧包、旧在线链及早期阶段说明
  reports/                  课程报告等交付资产
```

根目录另外保留 `NEXT_ACCEPTANCE_PLAN.md`、`PHASE4_GRAPH.md` 两个短导航页，兼容冻结数据包和旧脚本中的路径。它们不维护第二份正文。

## 哪一份文档说了算

| 信息 | 唯一维护位置 | 其他文档怎么引用 |
| --- | --- | --- |
| 目标、需求及已确认研究原则 | `PROJECT.md` | 链接需求；实现进度不伪装成需求 |
| 当前模块归属与职责 | `plan/ARCHITECTURE.md` | 架构设计稿说明动机，不冒充已实现代码 |
| 任务状态 | `plan/*_TASKS.md`，由根 `PLAN.md` 汇总 | `TASKS.md` 留简短交付记录，不复制整套新任务 |
| 接口字段、语义与版本 | Python 主责契约 → OpenAPI/Schema → 前端生成类型；说明见 `INTERFACE_CONTRACTS.md` | 不另写一份手工 TypeScript 字段清单 |
| 某次验收结果 | 对应日期/批次报告及原运行资产 | 新结果独立记录，不回改旧分数或失败 |
| 研究协议与批准范围 | `PHASE5.md` 与冻结的版本化评测资产 | 软件版本、接口版本与评分协议分别解释 |
| 决策与开发过程 | `DECISIONS.md`、`DEVLOG.md` | 记录简短结论和来源，不继续堆叠多个“最新状态” |

文档分为四种性质：**当前说明、目标设计、当次验收、历史归档**。Mock 通过不代表真实模型通过，代码已存在不代表正式研究验收完成；“当前”只在明确标识当前状态的入口使用。

## 后续维护

新增内容放入对应目录，先更新主责文档，再从本页或相应索引链接。保留旧实验、gold、原始输出及历史结论。修改文档路径时同步相对链接和 PLAN 来源；冻结数据或旧程序仍引用的路径使用短导航页兼容，不改数据包来迁就目录。

本次整理日期：2026-11-23。调整了目录、入口与文档角色，接口和软件版本不变；历史软件说明、原项目方案及旧 README 均可从归档找到。
