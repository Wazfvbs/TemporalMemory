# 契约 1.3.0　批量来源客户端

新批量文件协议为 `next-source-batch-v1`。UTF-8 JSONL 接受原始 SourceMessage 行及导出时产生的视图元数据行。导入按获知时刻稳定排序，逐行输出提交结果、错误、来源冲突或已存在的来源。导入时钟、消息时刻与原始获知时刻独立。记录已保存的来源时，回执保留上次业务结果的未知性。[文件行 Schema](BatchFileLine.schema.json) · [导入回执 Schema](BatchImportReport.schema.json)

可注入的向量传输及有界写入召回复用 1.2.0 的 HTTP、S、写查运行与回答证据字段。HTTP 客户端可继续使用原有读取协议。完整列表与有界普通查询的覆盖、实际比较成本和离线替换结果见 [Wave 2 验收](../../validation/next/WAVE2_SCALE.md)。[1.2.0 版本说明](../v1.2.0/RELEASE_NOTES.md) · [本版 SHA-256](manifest.json)
