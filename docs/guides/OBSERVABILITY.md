# 可视化观察工作台

> **使用与时点**：启动、停止和工具分工见本页；“改动位置”“验收”记录的是 2026-11-07 当次交付。当前阶段事件和前端恢复以 [接口契约](../INTERFACE_CONTRACTS.md) 为准，图谱刷新现为独立 GET。首次运行可先读 [快速开始](GETTING_STARTED.md)。

日期：2026-11-07。性质：新增可选观察能力及展示适配；不修改记忆决策、时间资格、评分协议或旧库。

## 使用

本机依赖与两个前端已安装、构建。启动独立 Mock 空间、Phoenix 和按需架构页：

```powershell
powershell -NoExit -ExecutionPolicy Bypass -File .\Start-TemporalMemory-Diagnostics.ps1
```

| 页面 | 地址 |
| --- | --- |
| 主工作台（独立后端、Mock） | http://127.0.0.1:8010/?backend=next |
| Phoenix | http://127.0.0.1:6006/ |
| Kedro-Viz 架构对照 | http://127.0.0.1:8010/diagnostics/kedro/ |

在工作台写入“我喜欢 Python”，再查询“我喜欢什么编程语言”。开发诊断区点击模块展开实际调用，点击调用查看输入、输出、错误及产物引用。复制 Trace ID，在 Phoenix 的 `TemporalMemory-next` 项目中查找同次运行。地址栏保留 run 参数，可刷新查看该次追踪；这不会重新执行输入。

```powershell
# 停止本启动器创建的服务，保留数据与追踪
.\Start-TemporalMemory-Diagnostics.ps1 -Action Stop

# 新机器首次安装：需要 uv、Node/npm 及项目 .venv
.\Start-TemporalMemory-Diagnostics.ps1 -Install -Build

# 修改界面后的构建启动
.\Start-TemporalMemory-Diagnostics.ps1 -Build
```

服务后台运行，关闭浏览器不停止服务。端口占用时启动器报错，不停止其他项目服务。Phoenix 首次导入和数据库建表可能需要几分钟。关闭服务会停止所属进程树；进行中的业务运行下次启动按既有 interrupted 机制处理，不自动重试模型。

## 职责与数据

```mermaid
flowchart TD
    B[Python 用例与模块] --> O[统一观察包装]
    O --> L[本地调用记录及产物]
    O --> P[OTLP / Phoenix]
    L --> W[React Flow 工作台]
    D[声明的模块描述] --> W
    D --> K[Kedro-Viz 独立实验页]
```

- **业务编排保持原有 Python 用例。** bootstrap 通过组合包装 S、R、M、I 的公开方法；没有替换实例方法、修改领域规则或接入 Kedro 执行引擎。
- **实际运行**：根调用、每次调用 ID、父调用、起止时间、执行状态、错误、输入输出内容哈希。重复调用各有 ID；没有调用的步骤不生成成功记录。
- **产物**：本地完整 JSON 与 SHA-256 引用。相同内容可以共用文件；引用相同不自动证明它们有业务因果关系。
- **Phoenix**：同一 trace/span ID，输出状态与产物引用，以及每份输入输出最多32,000字符的预览，截断有明确属性。完整内容在本地工作台读取。使用真实 HttpModelTransport 时附上实际 usage、请求耗时和错误；Mock 不伪造 Token 或成本。无价格时费用未知。S 步骤总耗时包括解析校验，transport latency 单独记录。
- **React Flow**：真实调用聚合到模块，点击后查看各次调用。调用连线与静态依赖均有标识，不作为完整的数据血缘图。执行 completed 不意味着语义正确；模型失败后正常回退时，内层失败与根调用完成同时保留。
- **Kedro-Viz**：显示声明的模块及契约连接，不声称是某次执行。单独 React 18/Vite 工程，主前端保持 React 19。八个模块中 E 是离线使用方。

## 改动位置与性质

| 位置 | 改动 | 性质 |
| --- | --- | --- |
| `adapters/observation.py` | 本地追踪、产物、可选 OTLP、组合包装 | 新增观察适配能力 |
| `bootstrap.py` | 装配可观察的接口包装 | 小范围装配重构 |
| `application/runs.py` | 根运行上下文、实际图谱投影观察 | 新增观察接点 |
| `application/query.py` | 注入既有 evidence builder，默认行为不变 | 依赖显式化 |
| `adapters/model.py` | 将已有调用统计附到当前追踪 | 新增观测出口 |
| `api/diagnostics.py`、`api/routes.py` | 只读架构、追踪、产物接口；挂载独立页面 | 新增接口适配 |
| `frontend/src/canvas/RunDiagnostics.tsx` | 模块图、调用列表、详情、Phoenix 关联 | 新增局部面板 |
| `NextBackendApp.tsx` | 异步提交与运行轮询、实际状态、run 深链接 | 调整展示接入 |
| `tools/kedro-view/` | 独立依赖、锁文件和静态构建 | 新增实验展示 |
| `Start-TemporalMemory-Diagnostics.ps1` | 安装、构建、后台启停与端口检查 | 新增启动工具 |

## 存储与可选接入

所有本次演示数据位于 `runs/observability/`：

- `workbench/memory.sqlite3` / `memory.runs.sqlite3`：独立 Mock 会话与运行。
- `workbench/memory.observations/`：调用 JSONL 与 artifacts。
- `phoenix-data/`：Phoenix 自己的追踪库。
- `phoenix-env/`：隔离的 Python 环境。
- `processes.json`、服务日志：本启动器所属进程信息。

Phoenix 保存的是观察数据，事实库仍只有应用 SQLite。旧会话、旧实验不导入 Phoenix，不补造缺失的调用记录。

Python 核心默认不启用追踪；API 可用 `create_app(path, observe=True)` 仅启用本地记录。环境变量 `TM_OBSERVE=1` 启用 API 追踪，`TM_OTLP_ENDPOINT=http://127.0.0.1:6006/v1/traces` 启用导出，`TM_PHOENIX_URL` 用于页面链接。只在启动器子进程设置变量，退出脚本后恢复当前进程环境。不开 Phoenix 时可省略 OTLP 配置，或在导出不可达时继续本地运行。

Phoenix 21.0.0 与 OTLP SDK 1.45.1 已固定直接依赖，Kedro-Viz 12.4.0 已固定并生成 npm 锁文件。Phoenix 完整依赖体积较大，因此隔离安装；其自动助手关闭，启动器不会读取 .env 模型凭据或调用付费模型。

## 当前边界

- T 内部逐次资格判断、G 查询内部路径未独立计时；结果可从 `A.build_evidence` 的输出审查。浏览投影 `G.project` 有独立记录。不能将“没有独立记录”解释为“没有执行”。
- 这是调用观察与结构比较，不是拖拽执行器、完整数据血缘系统或逐函数调试器。模块说明由显式描述提供，不从源码猜测。
- 当前面板接在 `?backend=next`。冻结的旧前端链不改接新接口。
- Kedro-Viz 保留其自身界面，构建主块约7 MB（gzip约2.36 MB）；独立打开，主工作台不加载该依赖。它的传递依赖存在 React peer/deprecation 警告，浏览器实测作为兼容性验收。
- 生产调用失败与 UNKNOWN/partial 等业务结果分开，观测失败也不改变已提交事实。进程突然退出只标记记录不完整，不编造耗时。

## 验收

- 207 项离线测试通过：原200项及7项观察测试；一条既有 Starlette 弃用警告。
- 主前端 TypeScript/Vite 与独立 Kedro-Viz 构建通过。
- 本地 Phoenix 已接收首轮 Mock 写入与查询的21个 span，REST 查询可复核；最后一轮查询的8个本地 span 与 Phoenix 的 trace/span ID 全部一致，证据为 `browser-check/phoenix-verification.json`。实际生成模型调用0次。
- 浏览器验收记录位于 `runs/observability/browser-check/`，包括截图与 JSON。初次截图复核发现 Kedro 缺少根模块描述，已修正；React Flow 节点刷新时测量尺寸丢失导致偶发隐藏，使用显式节点尺寸修正。最终验收包含节点可见、调用详情、刷新回看与 Phoenix 标识一致性，不以 SVG 图标存在代替节点成功展示。启停脚本已验证所属服务停止、端口释放、重新启动及重复启动拒绝。

## 上游资料

- [Phoenix](https://github.com/Arize-ai/phoenix)
- [OpenTelemetry tracing](https://opentelemetry.io/docs/concepts/signals/traces/)
- [Kedro-Viz React 接入](https://github.com/kedro-org/kedro-viz/blob/main/README.npm.md)
- [React Flow](https://reactflow.dev/learn)
