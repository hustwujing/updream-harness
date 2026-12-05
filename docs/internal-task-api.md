# Internal Task API

Use the browser's **任务模式** entry to open the separate task page. It submits
standalone tasks, polls committed progress, shows the position in the current
priority tier, and presents approvals and results. The case selector loads
repeatable inputs and generated fixtures for analysis, media generation, site
publishing, and audio processing. Press **提交任务** to submit the loaded case.

## External identity and request signing

Register each application in `SANDBOX_HARNESS_INTERNAL_TASK_CLIENTS`. Each
client entry contains its `appkey` and `network_access` set to `restricted` or
`public`. Register optional webhook URL and secret for the same appid in
`SANDBOX_HARNESS_INTERNAL_TASK_WEBHOOKS`. The default network access is
restricted. Configure these through the deployment's secret distribution.
The `appid` and `extern_user_id` identify
one row in Core's `external_task_principals`, with its own stable internal
owner ID. Task, attachment, and result access are bound to this internal owner.
Generate a new credential once with the tool
`tools/generate_internal_task_client.py --name APP`. Deliver the generated
appkey through the approved secret channel and store the same value only in the
platform's secret-managed application entry.

Send requests over HTTPS with the headers `appid`, `timestamp`, `nonce`,
`content-sha256`, and `sign`. The application and platform each hold their
own copy of the `appkey`. Compute lowercase hexadecimal HMAC-SHA256 with the
appkey over the following fields in order, joining them with LF and leaving
off the final LF.

```text
UPDREAM-TASK-V1
<appid>
<Unix timestamp in seconds>
<nonce>
<UPPERCASE HTTP method>
<raw path starting at /internal/v1/tasks, excluding the deployment prefix>
<raw query string without ?>
<Content-Type header value with surrounding whitespace removed>
<lowercase SHA-256 hex of exact HTTP body bytes>
```

Use empty fields for an absent query or Content-Type. Hash empty bytes for
requests without a body. Canonicalize query pairs by RFC 3986 percent encoding
of UTF-8 bytes, sorting by encoded key and value, and joining them with `&`.
The time window is five minutes. A nonce may be used once per application
within the signature window. For an HTTP retry, generate a new timestamp and
nonce and reuse the operation's original `idempotency_key`.

The canonical request and body digest follow the signing principles in
[AWS SigV4](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_sigv-create-signed-request.html).
The timestamp and nonce follow the replay protections described by
[RFC 9421](https://www.rfc-editor.org/rfc/rfc9421.html#section-7.2.2).

## Endpoints

| Method and route | Usage |
| --- | --- |
| `POST /internal/v1/tasks` | JSON with required `extern_user_id`, `message`, and `idempotency_key`, plus optional Harness, model and attachment descriptors. For a standalone registered Operation, supply `operation` as a Job Request and map attachment names to roles with `input_roles`. Returns `202` with `task_id`. |
| `GET /internal/v1/tasks` | List recent tasks for the authenticated application and external user. |
| `GET /internal/v1/tasks/catalog` | Get registered Operation identities used when submitting a direct non-Agent task. |
| `POST /internal/v1/tasks/uploads` | Upload raw file bytes with `name` and `mime` query parameters. Use the returned descriptor in `attachments`. |
| `GET /internal/v1/tasks/{task_id}` | Get committed state, queue position, recent activity, pending actions and terminal result. |
| `POST /internal/v1/tasks/{task_id}/actions/{action_id}/respond` | Submit the provided `version`, `action`, and an `idempotency_key`, plus `answers` for questions. |
| `POST /internal/v1/tasks/{task_id}/cancel` | Request cancellation. Poll the same task ID for the outcome. |
| `POST /internal/v1/tasks/{task_id}/pause` | Request a pause. Poll for `PAUSED` and its pause generation. |
| `POST /internal/v1/tasks/{task_id}/resume` | Send the current `pause_generation` from a safe pause. The platform requeues the work under the same task ID. |
| `GET /internal/v1/tasks/{task_id}/artifacts/{artifact_id}` | Download an artifact from this task. |
| `DELETE /internal/v1/tasks/{task_id}` | Begin durable cleanup of a terminal task. |

For the external routes other than creation, include `extern_user_id` in the
query. An idempotency key identifies one immutable task input within this
application and external user. `queue.scope=priority_tier` describes the
position among same-tier queued conversation heads. Weighted scheduling
determines the cross-tier order. `queue.scope=operation` describes submission
order among pending jobs for the same registered adapter.

The task view's `progress` contains up to six recent committed model, tool or
Operation Job steps, the latest public Agent message, and the time of the last
recorded activity. Model steps expose only cumulative response and public-text
character counts. Tool arguments and outputs are not included. The browser
keeps its 2.5-second polling interval and updates these fields on each read.

When configured, the worker delivers `task.action_required` and
`task.finished` to the registered webhook endpoint. Verify the lowercase
HMAC-SHA256 signature against `timestamp + "." + raw_body` with the webhook
secret. Read the timestamp and signature from `X-Webhook-Timestamp` and
`X-Webhook-Signature`. Deduplicate by `event_id` and query the task API for
the current state. A non-2xx response or a transport failure is retried with
the same event ID. The event includes `extern_user_id` for the subsequent
signed task query.

Task Turns persist their transcript, tools and execution receipts in Core.
Redis supports ready notifications. The task page polls the persisted task
view. Deploy the additive Core migration through
`tools/migrate_internal_tasks.py` during a zero-active-work rollout, and
coordinate all Core consumers on the new schema digest.
