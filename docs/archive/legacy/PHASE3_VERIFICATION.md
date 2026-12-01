# Phase 3 验证记录

> **历史归档（2026-11-23 整理）**：正文保存当时的方案与结果，仅调整文档链接；其中“当前”“最新”和“下一步”均按原时点解释。当前需求见 [PROJECT](../../PROJECT.md)，当前实现见 [模块结构](../../plan/ARCHITECTURE.md)，目录见 [归档索引](../README.md)。

日期：2026-10-15。范围：模型接入的开发验证；不作为 Phase 5 实验结论。

## 环境与配置

- 执行环境：Windows、Python 3.12，本地 pytest；模型通过用户已有 SiliconFlow 服务调用，未下载权重或执行训练。
- Chat：`Qwen/Qwen3.5-35B-A3B`；Embedding：`BAAI/bge-m3`。服务返回模型 ID 经校验，双方权重 revision 均未知。
- 生成：temperature=0、seed=0、max_tokens=1024、response_mode=json_schema、enable_thinking=false、timeout=90 秒、最多尝试 2 次。
- 提示词：`extraction-zh-v2`、`relations-zh-v1`。完整 Schema/提示/响应 SHA256、尝试和 token 信息见本地报告。
- 检索：归一化余弦 Top-K，K=3；BGE-M3 无查询指令前缀；开发夹具版本 `phase3-retrieval-development-v1`。

## 真实服务结果

运行 ID：`phase3-20261015T054104445156Z`。本地完整报告：`runs/phase3-live-verified.json`（Git 忽略，不含密钥）。

| 合成消息 | 校验后的关键字段 | 写入动作 |
| --- | --- | --- |
| 从2026年9月1日起，我计划主要研究NLP。 | object=NLP，valid_from=2026-09-01，modality=current_plan | ADD |
| 从2026年10月15日起，我明确把主要研究方向改为自动驾驶世界模型。 | object=自动驾驶世界模型，valid_from=2026-10-15，modality=current_plan | SUPERSEDE |

两条消息各生成一条记忆。4 次 Chat 调用均在第一次尝试通过校验，返回的 prompt tokens 合计 3153、completion tokens 合计 476；单次调用记录耗时约 3.29–7.28 秒，包含服务和网络等待。最终系统头版本有 1 条已接受事实。脚本同时检查结构与上述对象、日期、modality、动作，`integration_checks_passed=true`。

检索夹具有 5 个合成文档、3 条查询，每条查询 1 个 gold ID；3 条均在 Top-3 中命中，平均 Recall@3=1.0。数据 SHA256：

```text
e57429be5dd2dec52b0bebc2e74046a9af4d2a0c6bc030259b2c32285122c783
```

这些样例用于调试，未独立冻结，不能据此估计准确率、泛化能力或图谱增益；`model_quality_verified` 仍为 false。Recall 口径只为开发记录，正式指标、标签与计分规则仍需 Phase 5 讨论。

## 发现与修复

1. 初始用户配置 timeout=30 秒且未指定思考开关，Qwen 调用超时；BGE 服务可用。保留 `runs/phase3-live-report.json` 作为初次失败记录。
2. 关闭思考并增加超时后，结构校验通过，但第一版提示出现对象包含谓词、已生效计划误判未来计划、日期未解析的问题，第二条更新因此安全进入 CONFIRM。保留 `runs/phase3-live-report-tuned.json`；该旧报告的 integration 标记仅检查结构，不能视为语义功能通过。
3. 提示词升级为 v2，要求最小对象/日期片段并结合记录日期判断计划；时间解析补充明确日期的“从/自……起/开始”等限定形式，保留原文。脚本新增对象、日期、modality 和实际动作检查，再运行得到上述成功结果。模糊的“上周开始”仍保留范围。

## 离线与回归

完整 `python -m pytest -q`：**122 passed**。覆盖既有 Phase 1/2 功能、HTTP 协议边界、JSON/来源/候选 ID 校验、重试与永久错误、异常向量、Mock 命令、配置密钥排除、事务外调用、整条消息回滚、失效快照及旧请求幂等兼容。

本地权重适配器提供离线加载约束及替身测试，但未安装 GPU 推理依赖或进行本地 Qwen/BGE 实推。实体别名、复杂否定、条件规范化和未覆盖的日期表达仍是后续误差来源。

复现命令见 [PHASE3_MODELS.md](PHASE3_MODELS.md)。云端服务版本和输出可能变化，seed 与 temperature 无法保证跨版本逐字复现。
