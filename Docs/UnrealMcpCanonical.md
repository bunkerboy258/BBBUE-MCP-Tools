# 公开调用契约

本机服务 v7 使用 `/mcp` 或 `/projects/{key}/mcp`。服务和编辑器状态分别由 `/health` 与 `inspect` 给出。项目文件、PID、创建时间、程序路径和脚本版本共同确定可用宿主。

| 入口 | 输入 | 返回 |
| --- | --- | --- |
| `find` | `query` 或 `tool` | 搜索首项带参数，精确查询返回单项契约 |
| `run` | `tool` 与 `args`、`operations`、`workflow` 与 `args` 三选一 | 批次、进度和后续动作 |
| `inspect` | 空参数、`batch` 或 `result` | 项目占用、批次进度或指定结果 |
| `control` | `action` 及目标 | 登记、恢复、取消、弹窗选择、宿主管理 |

## 调用

`run` 自动登记。任务说明用单行二十字以内的 `task`。调用方在会话初始化时保留 `bbb/client_key`，同一次写请求重连复用 `bbb/request_id`。SDK 用 `McpSession` 管理身份与连接。

```json
{"task":"检查动画通道","workflow":"animation.channels","args":{"sequence_paths":["/Game/Example/Walk"]}}
```

批次为 1 至 16 个 `{"id":"a","tool":"领域.操作","arguments":{}}`。可省略 `id`。同批次用 `{"$ref":"a.items.0"}` 取前序读取结果，跨批次用 `{"$result":"批次号","step":0,"path":["items",0]}`。展开后按真实参数校验权限与资产范围。

工作流按当前项目目录生成。用 `find(tool="工作流名")` 查参数和步骤。资产迁移、清理、重定向、曲线替换默认预览，显式 `dry_run=false` 应用。运行时工作流使用本批次启动的 PIE，性能分析的 `requested` 仅表明采集请求已提交，具体耗时查看引擎日志。

## 等待与结果

`await_seconds` 默认 2，上限 10。排队和执行期间按 `next` 调用 `inspect`，使用 `after_revision` 等待变化。完成后读取 `results` 和 `proof`。大结果仅交付 `result`、`step_count` 与 `bytes`。结果绑定客户端和项目，重放期一小时。

```json
{"result":"批次号","step":0,"view":"exceptions","fields":["id","error"],"offset":0,"limit":20}
```

`view` 支持 `summary`、`items`、`exceptions`、`full`。分页最多 256 条。`path` 选择字段或数组下标，`step` 从零计。保存失败按 [任务协调](BBBMcpTaskProtection.md) 处理。

## 维护

`Scripts/MCP/Native` 负责会话、排队、宿主和结果。Python 在启动及宿主登记时生成目录和迁移数据库。工具和项目能力由各自的 UE 模块提供。`Tests/Reference` 仅用于隔离测试对照，HTTP 测试服务限定系统分配的临时端口。
