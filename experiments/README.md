# Experiments

## Phase 5：首轮离线审计与框架

统一文档：[PHASE5.md](../docs/PHASE5.md)。能力矩阵、评分协议、扩展设计、实施计划、审计结果和完整复现命令均在该文件维护。

当前实现独立审计、无 gold 查询输入、最小 adapter 接口和结果级评分。B0/B2/Ours、消融、状态型完整评分和真实 API 预跑尚未完成；不会把 plumbing probe 记为模型实验。

需要 Python >=3.11，虚拟环境统一使用 `.venv`。按 [环境与命令](../docs/PHASE5.md#usage) 执行离线检查，按 [实施计划](../docs/PHASE5.md#plan) 推进后续实验。

### 文件与完整性

- `data/source_lock.json`：原 ZIP 与所有成员哈希，原数据不改写。
- `annotations/dev_review_draft.json`：有版本、来源哈希和理由的旁路工程审核草案。
- `runs/phase5/`（仓库根目录）：实际机器报告与临时预测，已忽略。

自动审计通过不能代替独立人工语义审核；精确文本重复、占位符问题和能力缺口均保留在报告中。正式 validation/test 的付费运行预算未确认，当前 CLI 无 live 批量入口。
