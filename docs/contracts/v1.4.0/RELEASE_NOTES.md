# 契约 1.4.0　排队取消与运行诊断

调用 `POST /api/rebuild/runs/{run_id}/cancel` 可取消尚未开始的排队运行。返回该运行的既有回执及终态 `cancelled`，同一取消决议可重复读取。运行已开始或已完成时返回冲突。SSE 在最后一条事件后关闭，既有消息和查询请求键继续定位原运行。[OpenAPI](openapi.json) · [契约 SHA-256](manifest.json)

写查仍使用 `next-runs-v2`，澄清处理使用 `next-runs-v3`，事件使用 `next-events-v2`。冻结的 v1 记录保留原状态。语义 DTO 沿用 v4，提示升级至 `next-semantic-prompts-v4`，便于区分因提示与因程序产生的变化。输入和输出继续按严格 Schema 解码。

运行日志只在显式选择后清理指定会话及截止前符合条件的终态记录。适配器按真实传输记录失败阶段、延迟、用量与原始响应。正式服务质量由后续授权运行单列。[1.3.0 版本说明](../v1.3.0/RELEASE_NOTES.md)
