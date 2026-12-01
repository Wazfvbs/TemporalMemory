# 发行评估（2026-11-03）

> **历史归档（2026-11-23 整理）**：正文保存当时的方案与结果，仅调整文档链接；其中“当前”“最新”和“下一步”均按原时点解释。当前需求见 [PROJECT](../../PROJECT.md)，当前实现见 [模块结构](../../plan/ARCHITECTURE.md)，目录见 [归档索引](../README.md)。

当前 Python 包及前端 package.json 版本均为 `0.1.0`。建议下一次对外预览版本为 **v0.2.0-alpha.1**，用于本地演示与开发评审；这是候选版本，本次没有改版本号、创建 tag 或发布 GitHub Release。数据集 v3.1、接口 v2、查询协议版本与软件发行版本分别管理。

## 当前验收

- 全量 `.venv/Scripts/python.exe -m pytest -q`：**808 passed / 10 failed**，耗时 139.04 秒。
- `npm.cmd --prefix frontend run build`：TypeScript 检查与生产构建通过。保留现有 React Flow `use client` 构建提示。
- 本轮没有真实模型调用。10 月 30 日的真实诊断与局部回归记录不替代本次全量结果。

10 个失败集中在两类：

1. `test_memory_space.py::test_explicit_correction_is_visible_without_rewriting_history`：固定的存储时钟与视图调用所用评估时钟不一致，触发 `evaluation time cannot be in the future`。需核对测试注入点与查询时钟来源，不能直接放宽生产校验。
2. `test_workbench.py::test_frozen_graph_passes_original_contract_and_path_validation`：S2 四题及 S6 五题共 9 项，旧快照与当前引擎指纹不一致。应通过匹配的归档实现验证，保留当前入口拒绝不匹配快照的保护；不能重写旧快照指纹或答案来获得通过。

## 发行建议

**先完成开发快照提交与推送，暂不发行。** 修复上述回归并在干净环境验证启动、模拟模式和样例导入后，可以发布标明限制的 Alpha 预览版。真实模型需用户自行配置服务与密钥，预置结构化数据不能宣称为模型抽取成绩。

稳定版还需处理截止日更正裁定、候选检索/图路径预算的完整性提示、服务超时，并明确 v2 核心与当前在线入口的关系。Graphiti 适配与真实对照尚未完成，不能宣称性能已经对齐；它不是发布演示版的前提，但相关研究结论必须等待正式验证。

本次分五批保存：时间与抽取修复；版本化合成测试数据；查询与证据修复；前端分组/聚焦/布局；项目文档及发行评估。`.env`、虚拟环境、用户 SQLite、运行归档和前端构建产物继续留在本机，不进入 Git。
