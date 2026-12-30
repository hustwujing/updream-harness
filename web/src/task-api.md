## start 接入准备

1. 向 Vela 管理员申请测试环境的 HTTPS 服务地址、应用标识 `appid` 和密钥 `appkey`，确认可用模型、网络访问范围和任务额度。密钥通过安全渠道交付，只存放在业务后端的密钥管理系统。
2. 业务后端从已认证会话取得稳定的用户标识 `extern_user_id`。平台按应用和用户的组合隔离任务、附件与结果。请勿直接信任浏览器传入的用户 ID。
3. 先调用能力目录验证接入，再提交一条文本任务。持久化业务请求 ID、用户 ID 和返回的 `task_id`，便于重试和恢复轮询。

**地址示例**　若服务地址是 `https://example.com/vela`，能力目录请求如下。请将示例域名和部署前缀换成管理员提供的值。

```http
GET https://example.com/vela/internal/v1/tasks/catalog?extern_user_id=user-42
```

本页所在的 `/vela/task-client/` 是示例应用。第三方后端直接访问签名 API，无需浏览器 Cookie。页面中的匿名任务与第三方应用的任务各自隔离。

## python Python 快速开始

点击页首的 **下载 Python 示例**。脚本只使用 Python 3.9+ 标准库。请先在服务端安全注入 `VELA_APPID` 和 `VELA_APPKEY`，不要把密钥写进脚本或命令历史。

```bash
export VELA_BASE_URL=https://example.com/vela
export VELA_USER_ID=user-42
# 第一次只查询能力目录
unset VELA_REQUEST_ID
python3 vela_tasks.py

# 提交一条真实任务，可能产生模型费用
export VELA_REQUEST_ID=demo-order-0001
python3 vela_tasks.py
```

看到 `Catalog OK` 表示目录请求验签通过。第二次运行会打印任务 ID、状态和交付文件数量。示例最多轮询 60 次，暂停或需要确认时交回业务端处理。停止轮询不会取消任务。生产环境请使用唯一业务请求 ID，保存返回结果，按下文处理异常。

## auth 请求签名

每次请求都要生成下列五个 HTTP 请求头。创建任务时把 `extern_user_id` 放进 JSON，其他接口一律放在查询参数里，包括上传、审批和删除。

| 请求头 | 取值 |
| --- | --- |
| `appid` | 平台分配的应用标识 |
| `timestamp` | 10 位 Unix 秒，和服务器时间相差须小于 300 秒 |
| `nonce` | 16–96 位随机串，可含字母、数字、下划线和短横线。每次请求重新生成 |
| `content-sha256` | 实际发送的请求体字节的 SHA-256 小写十六进制值，无正文时计算空字节串 |
| `sign` | 用 appkey 对下方 UTF-8 字符串计算 HMAC-SHA256，输出小写十六进制 |

按顺序用单个 LF 连接九行，末尾不加换行。缺少查询串或 Content-Type 时保留对应空行。尖括号及说明文字不参与签名。

```text
UPDREAM-TASK-V1
<appid>
<timestamp>
<nonce>
<大写 HTTP 方法>
<以 /internal/v1/tasks 开头的原始路径>
<规范化查询串>
<去掉首尾空白的 Content-Type>
<content-sha256>
```

- 路径排除协议、域名、部署前缀和查询串。上例签名路径是 `/internal/v1/tasks/catalog`。
- 查询键和值按 UTF-8 做 RFC 3986 编码，空格用 `%20`。按编码后的键、值依次排序，用 `&` 连接各个 `key=value`，不含问号。
- JSON 请求使用 `application/json`。只序列化一次，用相同字节计算摘要并发送。不要发送 appkey 或记录签名请求头。

## create 创建任务

**POST /internal/v1/tasks**　请求体为 JSON。以下示例只使用必填字段。

```json
{
  "extern_user_id": "user-42",
  "idempotency_key": "demo-order-0001",
  "message": "用一句话说明什么是幂等性。"
}
```

**HTTP 202** 表示已受理。用返回的 ID 查询进度。

```json
{"task_id":"0123456789abcdef0123456789abcdef"}
```

| 字段 | 类型与约束 |
| --- | --- |
| `extern_user_id` | 字符串，1–160 字符，无首尾空白及控制字符 |
| `idempotency_key` | 字符串，8–160 字符。同一用户重试同一输入时复用，变更输入请换新键 |
| `message` | 任务指令，字符串，1–200000 字符 |
| `title` | 可选标题，1–80 字符 |
| `harness`、`model`、`reasoning_level` | 可选字符串，取目录中可用的组合。默认使用 codex |
| `priority` | 可选整数，默认 1，上限见目录的 max_priority |
| `attachments` | 可选上传描述对象数组，最多 64 项，同时遵守目录的数量和大小限制 |
| `deliverables` | 可选文件名数组，最多 64 个互不重复的文件名。任务成功需实际交付这些文件 |
| `operation`、`input_roles` | 可选，用于直接调用已注册的操作。常规 Agent 任务省略 |

直接调用操作时，`operation` 填入 `kind` 为 `operation` 的 Job 请求，包含 `local_job_id`、`idempotency_key`、目录返回的 `descriptor_id`、`descriptor_version`、`descriptor_digest` 和操作约定的 `parameters`。向管理员索取对应操作的参数和角色定义。用 `input_roles` 把已上传的文件名映射到角色，不传 `input_artifacts`。

## query 查询与轮询

下文用 **T** 表示 `/internal/v1/tasks`，用 **{id}** 表示返回的 task_id。所有路径都需携带 `extern_user_id` 查询参数。

| 方法与路径 | 参数与返回 |
| --- | --- |
| `GET T/catalog` | 返回 harnesses、operations、max_priority、attachment_limits 和 polling |
| `GET T` | limit 默认 20，范围 1–50。用 next_cursor 作为下一页 cursor，读取 items 和 has_more |
| `GET T/statuses` | ids 传逗号分隔的 1–50 个不同任务 ID。返回 statuses，缺失项请单独查任务 |
| `GET T/{id}` | 查询当前状态。响应示例节选见下方 |
| `GET T/{id}/result` | 终态后获取完整结果，包含 text 和 artifacts。未到终态返回 409 |

```json
{
  "task_id": "0123456789abcdef0123456789abcdef",
  "status": "RUNNING",
  "generation": 7,
  "poll_after_ms": 2000
}
```

- **200** 保存状态与 ETag。下次带上 `If-None-Match: "task-generation-7"`，实际值照抄 ETag。并发响应只接受更新的 generation。
- **304** 状态未变，无响应体，保留已有数据。**202** 且状态为 `PROJECTION_PENDING` 时正在同步，按 `retry_after_ms` 重查，勿重复提交。
- 根据 `poll_after_ms` 或响应头 `X-Task-Poll-After-Ms` 控制间隔，无建议时可间隔 2 秒。单任务避免并发轮询。当前仅支持 REST 轮询，不提供 SSE 或 Webhook。

| status | 业务端处理 |
| --- | --- |
| QUEUED、RUNNING | 展示 queue 或 progress，继续轮询。队列位置仅在对应优先级或操作范围内有效 |
| ACTION_REQUIRED | 展示 pending_actions，等待用户明确选择 |
| PAUSING、RESUMING、CANCELLING | 操作处理中，继续查询 |
| PAUSED | 等待恢复指令，保留 pause_generation |
| SUCCEEDED、FAILED、CANCELLED | 停止状态轮询，查询 result，按最终状态展示结果或失败信息 |

## actions 确认与控制

根据任务的 `controls` 和当前状态启用按钮。写请求返回 **202** 后继续查询状态。无正文的操作发送空字节串。

| 方法与路径 | 请求与响应 |
| --- | --- |
| `GET T/{id}/actions/{action_id}` | 查询参数 version 取自 pending_actions 中对应项，展示操作详情 |
| `POST T/{id}/actions/{action_id}/respond` | 发送下方 JSON。action 只能选该项 decisions 中的值 |
| `POST T/{id}/pause` | 无正文，等到 PAUSED |
| `POST T/{id}/resume` | JSON 示例 `{"pause_generation":1}`，用当前暂停版本替换 1 |
| `POST T/{id}/cancel` | 无正文，等待取消完成 |
| `DELETE T/{id}` | 仅删除终态任务，无正文。返回 operation_id 和 state，清理异步执行 |

```json
{
  "version": "<原样传入当前操作的 64 位十六进制版本>",
  "action": "approve",
  "idempotency_key": "decision-order-0001"
}
```

仅在用户确认后发送 approve 或 reject。若允许 answer，附加 `answers` 对象，键为问题 ID，值为字符串。版本变化时重新展示详情并重新征求决定。

## files 附件与交付

| 方法与路径 | 请求与响应 |
| --- | --- |
| `POST T/uploads` | 查询参数 name、mime，请求体为文件原始字节。201 返回 name、mime、size、sha256、object_ref。把返回对象原样放入 attachments |
| `POST T/uploads/prepare` | 分片上传。空正文，传下方公共参数。若 fallback 为真，改用普通上传 |
| `POST T/uploads/part` | 额外传 number，从 1 开始，正文为该片字节。按 part_size 切片，跳过 done 中已完成的编号 |
| `POST T/uploads/complete` | 空正文，返回附件描述对象 |
| `GET T/{id}/artifacts/{artifact_id}` | artifact_id 取自 result 接口的 artifacts[].id。下载文件字节，可能返回 302 |
| `GET T/{id}/artifacts/{artifact_id}/preview` | 支持的文件返回 PDF，415 时可改为下载原文件 |

三个分片接口都在查询串传用户 ID、name、mime、size（整文件字节数）、digest（整文件 SHA-256 小写十六进制）。每次签名的 content-sha256 仍只计算本次请求体。下载遇到重定向时，校验目标为受信任的 HTTPS 存储地址，另发无平台签名头的请求。临时链接请勿写入日志。

## errors 排查与重试

| HTTP 状态 | 处理建议 |
| --- | --- |
| 401 | 检查时间、nonce、路径前缀、编码、Content-Type 与正文摘要。重试必须重新签名 |
| 404 | 检查任务、附件或操作 ID 及所属应用和用户 |
| 409 | task_not_terminal 时继续轮询。task_action_version_changed 时刷新确认项。idempotency_conflict 时核对原始输入 |
| 413、422 | 检查大小限制及字段约束，修正请求后再提交 |
| 429、503 | 优先遵守 Retry-After，缺省时指数退避并加入随机抖动，限制重试次数 |

请求超时不代表操作失败。创建或确认请求可用相同输入和幂等键重新签名。其他写操作先查询任务状态再决定是否重试。排查时保留 HTTP 状态、错误码和响应中的 X-Request-ID（如有）。

**调试接口**　按需读取，不要随每次状态轮询加载。

- `GET T/{id}/execution-graph` 返回运行图快照，支持 cursor、include_history、history_before。
- `GET T/{id}/jobs/{job_id}/activities` 查询子任务活动，after 默认 0，limit 默认 500，范围 1–500。
