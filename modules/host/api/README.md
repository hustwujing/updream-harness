# API

Browser-facing FastAPI request plane. It owns identity middleware, Thread/Turn
request APIs, inspector proxy routes, SSE, uploads, public projections and web assets.
It does not run Turn execution, recovery or singleton supervisors.

The signed internal task API maps each `(appid, extern_user_id)` to one Core
owner. PostgreSQL owns task state, actions and results. TaskProjector stores one
bounded generation-fenced read projection in Redis; signed conditional GETs hit
that cache, while a miss returns `202` and marks a durable rebuild. External
requests send `appid` and an HMAC signature, never the provisioned `appkey`.
Ali exposes neither task SSE nor Webhook; the independent example B-side client
polls this REST contract and serves the test page.
The deployed request plane uses two independent API instances. Cluster-total
admission budgets are divided by stable instance index; create, upload, debug,
control and ordinary-read capacity are isolated so new-work saturation cannot
consume the control path for accepted work. Direct PostgreSQL pools have a hard
per-domain budget and no overflow.
Task projections hide open media batches and expose every sealed Turn batch as
one versioned confirm/reject action. Batch approval creates all Provider Jobs in
one transaction; it never requires one click per Draft.
The same projection carries a bounded `work_summary` for B-side overview cards;
API cache hits return it from Redis without querying PostgreSQL.
Task history is keyset-paginated from PostgreSQL. Already loaded nonterminal
rows refresh through a bounded owner-scoped Redis pipeline endpoint, not one
database query or HTTP request per task.
Create requests may provide an explicit public title; otherwise the persisted
fallback is a 72-character message prefix with an ellipsis only on truncation.
Signed create requests may also set a per-task Thread priority bounded by the
App's configured `max_priority`; owner defaults remain unchanged.
Task-scoped signed diagnostic routes expose the existing sanitized Execution
Graph and display-only Job activities; they never expose raw activity payloads.
Confirmation details are a separate owner-scoped, version-fenced lazy GET.
Ordinary task polling remains Redis-only; PostgreSQL is queried only after the
user expands a card, and the page caches that exact version.
Read-only signed requests do not allocate nonce records. Mutations use the
dedicated nonce Redis and fail closed. Projection Redis failure returns a
retryable 503 without PostgreSQL fallback or dirty writes.

- Entry: `sandbox_harness.services.api.main:run`
- Databases: accounts, core, media and sites through `ApiRepositories`
- Runtime state: `.data`; immutable code/resources: selected service release
- Verification: API/auth/inspector tests, browser tests, request-only health and EVO01

Cross-domain writes must use `CrossDomainCommands` or the lifecycle coordinator.
Transcript SSE combines durable PostgreSQL batches with owner-checked, bounded
Redis live deltas. Browser overlays deduplicate by Runtime execution and sequence.
Execution Graph snapshots additionally overlay request-matched character totals
from the isolated `model-turn` and `model-job` Redis streams; PostgreSQL remains
the durable five-second model-progress baseline.

### Browser transfers

Enable SANDBOX_HARNESS_BROWSER_TRANSFER_ENABLED only for deployments allowing
bearer-readable BOSS copies. Authorize before redirecting. Use proxy=1 for
authenticated byte streaming and Range. Direct downloads create random copies
for 24 hours by default (BROWSER_TRANSFER_TTL_SECONDS, cleanup every 10 minutes).
A copied URL works without login until removal. Private Skill archives stay on
the proxy. All API replicas must share the same service-owned tmp directory.
Use POST uploads/prepare, part, complete with digest, size, name and mime under
the browser or signed task prefix. A new prepare for the same owner and SHA-256
resumes after file reselection. Verify hashes on completed storage bytes before
recording the attachment. Test browser CORS and the proxy fallback independently.
