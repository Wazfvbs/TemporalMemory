# Phase 3 模型接入与验证

> **历史归档（2026-11-23 整理）**：正文保存当时的方案与结果，仅调整文档链接；其中“当前”“最新”和“下一步”均按原时点解释。当前需求见 [PROJECT](../../PROJECT.md)，当前实现见 [模块结构](../../plan/ARCHITECTURE.md)，目录见 [归档索引](../README.md)。

当前已实现适配器、严格抽取与关系分析、Embedding 排序、事务外准备和批量写入。2026-10-15 真实验证已通过，原始本地报告为 `runs/phase3-live-verified.json`，脱敏摘要见 [PHASE3_VERIFICATION.md](PHASE3_VERIFICATION.md)；Mock 报告不能作为模型质量结果。

## 使用 .env

```powershell
.\.venv\Scripts\python -m pip install -e ".[dev,services]"
# 首次使用才复制；已有 .env 时直接编辑
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# 填写 .env
.\.venv\Scripts\python scripts/verify_phase3.py --env-file .env --output runs/phase3-live-report.json
```

必填配置为两类服务的 BASE_URL 与 MODEL；密钥、版本可选。BASE_URL 是兼容 API 前缀（通常以 `/v1` 结尾），不要填完整 `/chat/completions` 或 `/embeddings` 路径。服务返回模型 ID 需与 MODEL 相同。Qwen 和 BGE 可使用同一服务平台的不同模型 ID。

`.env` 使用 python-dotenv 解析，显式进程环境变量优先；不执行变量插值、不修改进程环境。密钥通过 SecretStr 保存，配置报告排除密钥值。`.env` 和 `runs/` 已忽略；报告只保存合成验证输入、已校验记录、版本与哈希。

本次实际服务为 SiliconFlow 的 `Qwen/Qwen3.5-35B-A3B` 与 `BAAI/bge-m3`，由用户在 `.env` 指定。为避免该 Qwen3.5 服务的思考耗时影响 JSON 任务，本次成功验证使用以下进程覆盖，不修改用户 `.env`：

```powershell
$env:TEMPORAL_MEMORY_ENABLE_THINKING='false'
$env:TEMPORAL_MEMORY_TIMEOUT_SECONDS='90'
.\.venv\Scripts\python scripts/verify_phase3.py --env-file .env --output runs/phase3-live-verified.json
```

也可将这两项填写进 `.env` 后使用普通命令。`ENABLE_THINKING` 留空则不发送该服务扩展字段。查询指令默认 `auto`：BGE-M3 不加前缀，BGE v1.5 加中文查询指令；可用 `none` 或自定义文本覆盖。服务模型 ID 已检查，权重 revision 未提供，因此不声称权重版本已固定。

## 离线验证与本地权重

```powershell
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python scripts/verify_phase3.py --mock
```

Mock 是固定回复和向量夹具；报告明确标记 `execution_mode=mock` 和 `model_quality_verified=false`。不会在真实服务失败时自动切换到 Mock。

也可使用 `--config configs/phase3.example.json`。JSON 配置可指定 `backend=local`、已有 `model_path` 及 `device`；本地 Qwen 需 `generation.response_mode=prompt_only`。本地适配器始终 `local_files_only=True`、`trust_remote_code=False`，不下载权重。对应依赖分别为 `.[local-llm]` 和 `.[local-embedding]`，仅在选择本地执行时安装。

## 数据流和边界

1. `LLMExtractor` 用 `extraction-zh-v2` 提取来源片段、对象原文、条件与原始时间短语。词表由配置显式给出；模型不能生成事实 ID、记录时间或写入动作。已生效的计划与未来生效计划需结合消息日期区分，不能仅凭“计划”二字判断。
2. 支持的时间短语由既有时间模块解析。日期不明确时保留可能范围；“上周开始”不擅自当作周一。未说明的日期仍为空。
3. `DenseSemanticRetriever` 对查询与文档计算余弦 Top-K，再与完整属性扫描合并。向量必须维度一致、有限且非零；相似度不作为真实性概率或自动覆盖阈值。
4. `LLMSemanticAnalyzer` 用 `relations-zh-v1` 覆盖全部候选 ID，不能输出数据库动作。来源片段、目标 ID 与关系 ID 均校验，含糊陈述只能进入 CONFIRM。
5. `ModelMemoryPipeline.prepare` 在事务外完成所有模型调用；`apply` 批量写入同一事务。任一记忆的模型分析失败则整条消息不写入；中途存储失败整体回滚。
6. 准备阶段记录旧事实哈希，写入前拒绝已变化的分析快照。新增的同属性事实即使不在旧模型快照中，也在写入时重新扫描；缺少语义分析的冲突保持待确认。

每条已处理请求保存模型 ID、配置版本信息、提示词/Schema 哈希、生成设置、尝试次数、token 用量（服务有返回时）、校验状态和检索配置。原始模型回复不自动保存。已有 Phase 2 请求缺省这些字段仍可读取与重放。

## 错误和重试

只接受完整 JSON 对象；重复 JSON 键、Markdown、额外字段、虚构来源/ID、截断回复与模型身份不匹配均拒绝。最多 1–3 次尝试，默认 2 次；鉴权等永久错误不重试。可以显式选择 `json_schema`、`json_object` 或 `prompt_only`，三种模式都经过同样的本地校验。

一次消息最多提取 8 条候选。多条记忆基于同一旧快照分析；若前一条新增了同属性事实，后续条目缺少其语义关系时会保守待确认。实体别名、复杂否定和条件归一化仍有边界，结构校验不能证明语义正确。

## 开发检索样例

`data/samples/phase3_retrieval.json` 仅有 5 个合成文档和 3 条查询。验证脚本记录样例版本、SHA256、逐项命中及 Recall@K（逐查询相关 ID 召回率的平均值），不设通过阈值。这不是 Phase 5 的冻结评测集，也不构成系统效果结论。

## 官方接口依据

- [Qwen3-4B-Instruct-2507 模型说明](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)：Transformers 与兼容 HTTP 服务用法。
- [BGE 中文 v1.5 模型说明](https://huggingface.co/BAAI/bge-small-zh-v1.5)：查询指令与归一化向量。
- [BGE-M3 模型说明](https://huggingface.co/BAAI/bge-m3)：M3 不需要查询指令。
- [SentenceTransformer 接口](https://www.sbert.net/docs/package_reference/sentence_transformer/model.html)：本地加载与 encode 选项。
- [SiliconFlow Chat Completions](https://docs.siliconflow.cn/docs/api/chat-completions-post)：服务端结构化输出和思考选项。
