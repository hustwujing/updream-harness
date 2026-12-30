# Vela · Internal Task API

Open **接入文档** in the task center or visit `/vela/task-client/?docs=api` for the [integration guide](../web/src/task-api.md) and [Python example](../web/src/vela_tasks.py).

Open the Vela task center at `/vela/task-client/` or choose **任务模式** in chat.
Its server holds an app credential, signs this API and injects the required
external-user identity. The page polls the B-side server; it never receives an
appkey or calls an Ali Session task route. It shows the position in the current
priority tier and presents approvals and results. The case selector loads
repeatable inputs and generated fixtures for analysis, media generation, site
publishing, audio processing, first/last-frame video, edit/extend chains,
multimodal references, localization, podcast-to-video, technical animation and
multi-aspect campaign variants. Press **提交任务** to submit the loaded case.

## External identity and request signing

Register each application in `SANDBOX_HARNESS_INTERNAL_TASK_CLIENTS`. Each
client entry contains its `appkey` and `network_access` set to `restricted` or
`public`. The default network access is restricted. Configure these through the
deployment's secret distribution. Ali task SSE and Webhook are intentionally
unsupported; clients use conditional REST polling.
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
<canonical query string without ?>
<Content-Type header value with surrounding whitespace removed>
<lowercase SHA-256 hex of exact HTTP body bytes>
```

Use empty fields for an absent query or Content-Type. Hash empty bytes for
requests without a body. Canonicalize query pairs by RFC 3986 percent encoding
of UTF-8 bytes, sorting by encoded key and value, and joining them with `&`.
The time window is five minutes. A nonce may be used once per application
within the signature window for mutating methods. `GET`, `HEAD` and `OPTIONS`
remain signed and timestamp-checked but do not write a nonce, so high-volume
polling is read-only. For a mutation retry, generate a new timestamp and nonce
and reuse the operation's original `idempotency_key`. Mutations fail closed with
503 if the dedicated nonce Redis is unavailable.

The bundled TaskClient does not trust `X-Extern-User-Id` from the browser. It
issues a signed HttpOnly `updream_b_uid` Cookie and derives an app-scoped
`anon_…` external identity. Cookie loss intentionally creates a new isolated
user; no registration or TaskClient database is required.

The canonical request and body digest follow the signing principles in
[AWS SigV4](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_sigv-create-signed-request.html).
The timestamp and nonce follow the replay protections described by
[RFC 9421](https://www.rfc-editor.org/rfc/rfc9421.html#section-7.2.2).

## Endpoints

| Method and route | Usage |
| --- | --- |
| `POST /internal/v1/tasks` | JSON with required `extern_user_id`, `message`, and `idempotency_key`, plus optional Harness, model, attachment descriptors and a bounded `deliverables` filename list. For a standalone registered Operation, supply `operation` as a Job Request and map attachment names to roles with `input_roles`. Returns `202` with `task_id`. |
| `GET /internal/v1/tasks` | List recent tasks for the authenticated application and external user. |
| `GET /internal/v1/tasks/catalog` | Get registered Operation identities used when submitting a direct non-Agent task. |
| `POST /internal/v1/tasks/uploads` | Upload raw file bytes with `name` and `mime` query parameters. Use the returned descriptor in `attachments`. |
| `GET /internal/v1/tasks/{task_id}` | Get the current bounded Redis projection. Returns `202` while a missing projection is rebuilt, `304` when the supplied ETag generation is current, otherwise `200`. |
| `GET /internal/v1/tasks/{task_id}/actions/{action_id}?version=` | Lazily load owner-scoped frozen confirmation details for one exact action version. It is called only when the user expands the card. |
| `POST /internal/v1/tasks/{task_id}/actions/{action_id}/respond` | Submit the provided `version`, `action`, and an `idempotency_key`, plus `answers` for questions. |
| `POST /internal/v1/tasks/{task_id}/cancel` | Request cancellation. Poll the same task ID for the outcome. |
| `POST /internal/v1/tasks/{task_id}/pause` | Request a pause. Poll for `PAUSED` and its pause generation. |
| `POST /internal/v1/tasks/{task_id}/resume` | Send the current `pause_generation` from a safe pause. The platform requeues the work under the same task ID. |
| `GET /internal/v1/tasks/{task_id}/result` | Fetch complete terminal text and result manifests once the projection is terminal. |
| `GET /internal/v1/tasks/{task_id}/artifacts/{artifact_id}` | Download an artifact from this task. |
| `DELETE /internal/v1/tasks/{task_id}` | Begin durable cleanup of a terminal task. |

For the external routes other than creation, include `extern_user_id` in the
query. An idempotency key identifies one immutable task input within this
application and external user. `queue.scope=priority_tier` describes the
position among same-tier queued conversation heads. Weighted scheduling
determines the cross-tier order. `queue.scope=operation` describes submission
order among pending jobs for the same registered adapter.
Both positions are Redis ZSET ranks. Projector SQL reads the current task row but
never counts preceding queue rows, so polling many queued users is not O(N²).

The task projection's `progress` contains up to the configured number of recent committed model, tool or
Operation Job steps, the latest public Agent message, and the time of the last
recorded activity. Model steps expose only cumulative response and public-text
character counts. Tool arguments and outputs are not included. The browser
uses `poll_after_ms` and generation/ETag. `RUNNING`, queueing, control transitions
and waiting-for-confirmation have distinct suggested intervals; terminal state
stops polling. Cache miss returns immediately with `PROJECTION_PENDING` and
`Retry-After`; no server request waits for projection computation.

Confirmation cards keep only a compact summary in the Redis projection. On
expansion, the page requests the exact action version once and caches it in the
current page. Media details include the frozen model, generation mode, public
parameters and bounded reference-file metadata; Site and JobGroup confirmations
expose their corresponding frozen public request. Provider URLs, object-store
references, raw tool output and diagnostics are never returned. The response is
bounded by `TASK_ACTION_DETAIL_MAX_BYTES` (128 KiB by default).

Task Turns persist transcript, tools and execution receipts in Core. Each public
change increments `projection_generation` and upserts one durable dirty row.
Peer TaskProjector processes claim with `SKIP LOCKED`, write Redis with generation
CAS and delete dirty only when the same generation was published. Redis loss
never changes execution. During an outage reads return retryable 503 from a
short local circuit and do not fall through to PostgreSQL or update dirty state;
the existing durable dirty generation is retried with bounded backoff.
Deploy `tools/migrate_task_projections.py` during a zero-active-work rollout and
coordinate Core consumers on the new schema digest.

For Agent tasks, a completed Turn is not a completed Task. Before ending every
Turn the Primary Harness must submit one Runtime decision through `sandbox-task`:
`complete`, `continue`, `action-required`, or `fail`. A missing decision is
treated as `continue`. `continue` creates one idempotent internal follower Turn;
the configured continuation limit prevents an infinite loop. `complete` becomes
authoritative only after every filename in the request's optional `deliverables`
contract exists as a non-partial direct delivery or delivery-disposition Job
Artifact. Inputs, candidates and workspace intermediates do not satisfy it.
Pending Jobs or confirmations keep the projected Task nonterminal even after a
valid completion receipt. The terminal result includes the committed completion
receipt and its validation declarations.

## Projection configuration

The deployment controls process count, aggregate concurrency, coalescing, claim
lease, fallback polling, active/terminal TTL, encoded size and the bounded recent
step, latest-message and pending-action limits through the corresponding
`SANDBOX_HARNESS_TASK_PROJECTION_*` settings. The configured global concurrency
is divided deterministically across peer processes; there is no Projector leader,
reserved interactive slot, RPS limiter or bulk rebuild worker.
The full terminal projection and task-list status summary have independent
TTLs. The summary contains only status, generation and update time, remains
generation-fenced, and is the Redis-only fallback for batch list refresh after
the larger projection expires.
