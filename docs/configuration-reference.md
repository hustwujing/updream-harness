# Configuration Reference

The authoritative inventory is generated from the same Pydantic fields that each
service loads. Run `python tools/configuration_reference.py` for Markdown or add
`--json` for machine-readable output. Every row includes the environment name,
type, default, constraints and purpose; `tests/test_configuration_reference.py`
prevents an undocumented field from disappearing from the inventory.

## Model input calibration

`SANDBOX_HARNESS_MODEL_TOKEN_BUDGET` defaults to 20,000,000 weighted tokens
per new Turn. Existing signed grants keep their original ceiling.

`SANDBOX_HARNESS_MODEL_INPUT_CALIBRATION_ROUTES` is a JSON list of exact
`harness/model` names. The default enables `claude/claude-opus-5-6`, `codex/gpt-6.3-astra`
and `deepseek/deepseek-v4.1-flash`. An explicit list replaces the default.
Use `["codex/gpt-6","claude/claude-opus-5-6","codex/gpt-6.3-astra","deepseek/deepseek-v4.1-flash"]` to apply a lower candidate
only to matching append-only generations on those routes. Unlisted routes keep
the full estimate. Reload Gateway after changing the list. Empty it to roll back.
The token limit, cached-input weights and maximum output policy stay independent.

## Model generation output defaults

`SANDBOX_HARNESS_MODEL_DEFAULT_OUTPUT_TOKENS` maps exact signed
`harness/model` routes to integer token counts from 1 to 262144. The default
`{}` leaves the implicit output limit at 8192. For example,
`{"codex/gpt-6":16384}` requests up to 16384 output tokens on that route
only when the caller omits the output limit. Available grant tokens after
estimated input can lower this value. Explicit limits, token counting,
compaction and the aggregate grant budget are unchanged. A higher value
reserves more capacity until settlement. Reload Gateway after changing the
mapping. Reset to `{}` to restore all defaults.

## Model discovery

PlatformWorker refreshes the model inventory independently of inference probes.
Both retry intervals apply only when probing is enabled. Hidden models never
receive scheduled inference requests.

| Variable | Default | Purpose |
| --- | --- | --- |
| `SANDBOX_HARNESS_MODEL_PROBE_ENABLED` | false | Enable scheduled inference requests. With probes off, refresh only the inventory, retain confirmed blocks on unchanged routes and count selectable visible models. |
| `SANDBOX_HARNESS_MODEL_PROBE_UNSUPPORTED_RETRY_SECONDS` | 0 | For confirmed unsupported models or missing routes, 0 stops periodic inference probes. A positive value up to 86400 sets the minimum interval in seconds, checked on inventory refresh. A changed endpoint or credential and inventory re-entry trigger a fresh check. |
| `SANDBOX_HARNESS_MODEL_PROBE_UNAVAILABLE_RETRY_SECONDS` | 3600 | Minimum seconds between probes for other unavailable states, including denied access. Range 60–86400. |

## B-side capacity baseline

`SANDBOX_HARNESS_MEDIA_PROVIDER_GLOBAL_INFLIGHT_LIMIT` defaults to 30 and limits
external media generation tasks across all MediaWorker processes sharing the
Media authority. A transaction serializes admission before a durable submission
intent. Accepted tasks and in-flight submission intents consume slots; UNKNOWN,
status observation and output collection do not. Full admission leaves the
task queued with a persisted retry time and never blocks polling, cancellation,
collection or cleanup. Lowering the limit does not cancel already accepted work.
`MEDIA_WORKER_CONCURRENCY` separately bounds process-local claim handling.
An owner-requested refresh of an accepted UNKNOWN task schedules a single query
while retaining UNKNOWN; it does not reacquire a generation slot. This explicit
action remains available when automatic reconciliation is disabled.

All concurrency values below are cluster totals. `SERVICE_INSTANCE_COUNT` and
the stable zero-based `SERVICE_INSTANCE_INDEX` divide each total exactly; the
sum of process shares is never greater than the configured total.

| Configuration | Default | Purpose |
| --- | ---: | --- |
| `API_READ_GLOBAL_CONCURRENCY` | 128 | Ordinary API reads across both API instances. |
| `API_TASK_CREATE_GLOBAL_CONCURRENCY` | 32 | New task admission across both API instances. |
| `API_CONTROL_GLOBAL_CONCURRENCY` | 32 | Independent capacity for cancel, pause, resume and confirmation. |
| `API_UPLOAD_GLOBAL_CONCURRENCY` | 4 | Concurrent upload receivers across the API cluster. |
| `API_DEBUG_GLOBAL_CONCURRENCY` | 8 | Concurrent execution-graph and activity requests. |
| `TASK_CLIENT_UPSTREAM_GLOBAL_CONCURRENCY` | 256 | Ordinary signed proxy requests across TaskClient. |
| `TASK_CLIENT_CONTROL_GLOBAL_CONCURRENCY` | 64 | TaskClient control requests, isolated from ordinary reads. |
| `TASK_CLIENT_UPLOAD_GLOBAL_CONCURRENCY` | 4 | TaskClient streaming uploads. |
| `REQUEST_ADMISSION_WAIT_MILLISECONDS` | 50 | Maximum wait for a process-local share; then 429 with `Retry-After`. |

Direct PostgreSQL connections use `DATABASE_POOL_SIZE=2`,
`DATABASE_MAX_OVERFLOW=0`, `DATABASE_POOL_TIMEOUT_SECONDS=2` and
`DATABASE_POOL_RECYCLE_SECONDS=1800`. There is deliberately no PgBouncer in
this deployment. A process opens a separate pool only for the authority domains
declared by its module, so the deployment review can calculate the exact upper
connection budget.

With the deployed topology the hard application ceiling is 66 connections:
API 16 (2×4 domains×2), PlatformWorker 8, four TaskProjector children 24,
SandboxGateway 6, JobWorker 4, and Allocation/Controlled/Media/Site workers 2
each. PostgreSQL `max_connections=100` therefore retains 34 connections for
administration, migrations and short-lived maintenance. `max_overflow=0` makes
this arithmetic enforceable rather than advisory.

## B-side queue, cache and polling

The queue caps default to global 3000, per-app 2000 and per-owner 20 unfinished
tasks. A queued task may remain for 86400 seconds before durable cancellation.
Task position is computed by the projection Redis ZSET; projector SQL reads only
the task's priority and timestamp and never counts all preceding rows.

Event delivery, task projection and nonce replay protection have independent
URLs: `REDIS_EVENT_URL`, `TASK_PROJECTION_REDIS_URL` and
`INTERNAL_TASK_NONCE_REDIS_URL`. They may point at different Redis deployments.
GET/HEAD signatures do not allocate nonce keys. Mutating signatures fail closed
when the nonce Redis is unavailable. Projection Redis failures open a local
circuit after five failures for ten seconds; signed task polling returns 503 and
does not query PostgreSQL or update dirty state.

Polling windows are server-projected ranges rather than fixed periods: running
5–10s, queued 15–30s, waiting 30–60s, hidden 60–120s, list 10–30s and debug
3–6s. The browser chooses a fresh random value within the applicable range.
The full terminal projection may expire after one hour, while the much smaller
task-list status summary defaults to 30 days through
`TASK_STATUS_TERMINAL_TTL_SECONDS`; a suspended page therefore self-heals from
Redis without querying PostgreSQL or requiring a full refresh.

## Retention

`SANDBOX_HARNESS_MEDIA_RECONCILIATION_INTERVAL_SECONDS` controls queries of
accepted external media executions after the ordinary polling window. Default
3600 seconds; 0 disables automatic late reconciliation; positive N means one
query per N seconds per eligible task. This does not change ordinary live task
polling. Due times and Provider identities persist across MediaWorker restarts.

The leader-fenced PlatformWorker scans every 300 seconds, at most 100 candidates
per scan and two lifecycle deletions concurrently. It uses the existing durable
cross-domain thread deletion protocol; it never deletes related rows with raw
SQL. Success and failure retain 30 days, cancellation 7 days, artifacts at least
30 days through object GC, and unreferenced anonymous mappings 90 days.
Startup validation requires `OBJECT_GC_GRACE_SECONDS` to be at least
`TASK_RETENTION_ARTIFACT_DAYS`, so deleting task metadata cannot shorten the
configured artifact retention window.

## Model request deadline

`SANDBOX_HARNESS_GATEWAY_MODEL_TOTAL_TIMEOUT_SECONDS` defaults to 1200 seconds
(range 10–7200). Gateway starts one monotonic deadline before the upstream
model request. The earlier of this deadline and the grant's remaining lifetime
minus a cleanup reserve (10%, capped at five seconds) wins. Header wait,
post-header authorization, first byte and later reads share that deadline.
The 120 second response-start and 300 second idle defaults still apply.
Heartbeat bytes do not renew total time. Model expiration before streaming
returns 504 with `model_request_total_timeout`. During streaming the response
ends with an error and the gateway records the failure. A complete terminal
receipt remains authoritative. Reload Gateway to change the setting.

## PostgreSQL connection limits

Host PostgreSQL pools share `SANDBOX_HARNESS_DATABASE_POOL_SIZE` (2),
`SANDBOX_HARNESS_DATABASE_MAX_OVERFLOW` (0),
`SANDBOX_HARNESS_DATABASE_POOL_TIMEOUT_SECONDS` (2) and
`SANDBOX_HARNESS_DATABASE_POOL_RECYCLE_SECONDS` (1800). Pool size is per
process and authority. SQLite does not use these overrides.

- `SANDBOX_HARNESS_GPU_DATABASE_POOL_SIZE` caps the GPU Scheduler pool at 2 by
  default. Overflow is disabled.
- `SANDBOX_HARNESS_TASK_PROJECTION_READ_POOL_SIZE` defaults to 1 for each
  Task Projector process's Media and Sites pools. Overflow is disabled for
  those two pools. The Core pool retains its global settings for lease work.
- Both special caps are limited by the global pool size. Reload the owning
  service after changing a pool limit. Other Media and Sites consumers retain
  the global settings.
- `SANDBOX_HARNESS_DATABASE_DEPLOY_RESERVE` keeps 8 ordinary slots available
  by default in addition to PostgreSQL's own reserved slots. See the
  [Ali release check](development/deployment-and-collaboration.md).

## Optional shared material catalog

All settings below have prefix `SANDBOX_HARNESS_REFERENCE_`. Discovery is off
by default. `ENABLED=true`, the local `SWITCH_FILE` containing `on`, and an
exact match in comma-separated `OWNERS` are required. The internal listener
defaults to loopback `PORT=24831`. API, Gateway and Job Worker use distinct `API_KEY`,
`GATEWAY_KEY` and `WORKER_KEY` bindings. Only Reference receives all three, its
`DATABASE_URL` and `NONCE_REDIS_URL`. Do not put service-specific secrets
into the global launcher environment. `CODE_DIGEST`, `CONTENT_DIGEST` and
`SKILL_DIGESTS` (JSON object) are a single release configuration for the
primary Turn creation and execution processes. See the
[reference module](../modules/host/reference-service/README.md) for the
separate operator-only migration and import environment.

The optional service reads original and preview objects from `OBJECT_ROOT`.
`SEARCH_LIMIT` defaults to zero external search attempts per Thread. A positive
value applies to the Job group budget, separately from provider accounting.
A positive limit requires explicit `SEARCH_BACKENDS` in common.env. Use `web`
for Responses only, `bilibili` for station search only, or `web,bilibili` for
both. Omission with a zero limit leaves external queries disabled. Web-index
sources include `web`, `images`, `moegirl`, `bwiki`, `bilibili_web`,
`bilibili_opus_web`, `douyin` and `xiaohongshu`. Xiaohongshu citations are note pages only. They do not establish video availability. Station sources are `bilibili` and
`bilibili_opus`. One confirmation selects one named source. The session and
Runtime `reference_cli --sources` expose only enabled source names.
`SOURCE_CONCURRENCY` limits local calls per provider pool per process (default
4). Web research requires `WEB_KEY`. The approved Bilibili route uses
`BILI_KEY`, `BILI_SECRET` and `BILI_SOURCE`. These are service-only settings.
Unconfigured sources must not silently select a different service.

### Reference search credential mount

The standalone Reference process accepts a service-scoped systemd credential
directory. Bind only the names required by the selected backends to the intended service. Use a
service identity provisioned for Vela, or an approved shared search identity.
The values must not be included in the platform-wide environment or sandbox
configuration. Each file must be a regular owner-only file with no extra links,
at most 8192 bytes and exactly one printable line. These mounts have precedence
over per-service environment values. The deployment flag must be enabled before
the mount is loaded. The runtime admission file independently controls requests.

| Credential name | Use |
|---|---|
| SANDBOX_HARNESS_REFERENCE_WEB_KEY | Responses search authorization |
| SANDBOX_HARNESS_REFERENCE_BILI_KEY | Bilibili application identity |
| SANDBOX_HARNESS_REFERENCE_BILI_SECRET | Bilibili search request signing |
| SANDBOX_HARNESS_REFERENCE_BILI_SOURCE | Allocated search source |

Run the service's preflight under the scoped service environment. It reports
only presence and readiness flags. It never authorizes work or establishes
that an upstream request will succeed.
