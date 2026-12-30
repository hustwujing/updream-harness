# Recovery and Observability

## Primary sandbox allocation

The Primary Turn's first persisted allocation phase starts
`SANDBOX_HARNESS_PRIMARY_SANDBOX_ALLOCATION_TIMEOUT_SECONDS` (default 60).
The budget covers capacity waits, create and reconciliation across Worker
takeover. Queue time before allocation is excluded. An uncertain create emits
`reconciling_sandbox` and subsequent observations reuse the original allocation.
On graceful PlatformWorker shutdown, Broker stops admitting new Turns and
allows an in-flight Primary acquisition up to 20 seconds to settle before
cancelling its Turn. This fits the service unit's 30-second stop deadline and
lets a normal provider response persist its ownership handle. SIGKILL or a
request that outlasts the grace still uses the unknown-outcome recovery path.
The shutdown/recovery regression checks that the next Broker completes the
same Turn using the recorded sandbox with exactly one Provider create. It
also checks that an unfinished request is cancelled when the grace expires,
leaving the original durable ownership for conservative reconciliation.
At the allocation deadline, check the durable ownership for this Turn even
when cancellation interrupts the Provider before it reports an unknown result.
An unreleased create intent without a handle or a Turn that entered
`reconciling_sandbox` surfaces
`sandbox_allocation_reconciliation_timeout`, with guidance to use a new Thread
while the original resource is checked. Other capacity/create waits surface
`sandbox_allocation_timeout`. Both are terminal before Runtime execution; the
failed input is never automatically replayed. Any potentially accepted create
remains charged and moves to durable cleanup. A matching instance is deleted.
Without a handle, an empty scoped inventory can prove absence only after the
terminal Turn timestamp plus the frozen sandbox lifetime and the provider's
configured expiry safety window. A failed inventory lookup retains ownership.

## Sandbox Job allocation ownership

`job_allocation.SandboxAllocationOwner` is shared by Child/Reviewer execution and
sandbox Operations. Before resource reservation, persist `reserving_resources`.
Before the provider create call, persist the allocation ID and frozen provider,
profile and original reservation generation. Inventory can restore identity but
must not replace the frozen profile with provider-side placeholder fields.

Safe pre-execution recovery releases only the original reservation, with the
current Job/lease generation checked in the same transaction. Empty legacy
receipts are uncertain, not evidence of absence. Terminal cleanup owns previous
generations; the stale reservation reaper must preserve unresolved submissions.

An Operation records `runtime_submission` before its RPC and persists the full
completed result before returning acceptance. A lost response is not permission
to repeat the RPC. Cleanup confirms deletion before capacity release, and
preparation recovery persists absence before releasing the original reservation.

When `SANDBOX_HARNESS_JOB_ALLOCATION_DISPATCHER_ENABLED=true`, run
`python -m sandbox_harness.services.allocation_worker.allocation_service` independently of the JobWorker.
`allocation_dispatch.py` stores provider create requests and responses in
`sandbox_allocations`. Job deadlines and Worker replacement stop waiting without
cancelling that service's in-flight create. Its own lost SENDING lease remains
UNKNOWN and is reconciled without another create. Keep this service in the same
product's isolated database/namespace and deployment start/stop/release controls.
New dispatched provider allocation IDs include attempt generation, while retries
within a capacity wait retain one ID. Frozen handles and exact identities fence
cleanup; a superseded generation must never release a replacement allocation.

AllocationWorker schedules creation and reconciliation independently, each with
bounded concurrency. Slow creates cannot block UNKNOWN observation or refill of
another available creation slot. `allocation_lease_seconds` defaults to 30;
the create owner renews every third of that interval. An expired create lease
permits observation only. Reconciliation has its own persisted claim token,
lease, attempt count and due time, with exponential delay capped at 30 seconds.
Empty/unavailable inventory retains UNKNOWN. Late authoritative creation and
stale observation cannot regress READY or RELEASED. Shutdown joins its owned
tasks before closing the backend and Store. See `test_allocation_scheduling.py`
and the isolated PostgreSQL allocation tests.

`max_sandboxes` is a per-Pool process limit, not a global cloud quota. The API
and JobWorker have separate Pools. `job_worker_concurrency` bounds each
AllocationWorker's create lane; durable Scheduler reservations independently
limit registered Job resources. A Pool waits for a local slot before submitting
a create request, so this wait is not an uncertain cloud creation outcome.
JobWorker restores charged allocation identities and frozen profile keys from
the ledger and legacy cleanup receipts before admission. UNKNOWN, late READY
and accepted executions therefore retain their slots across process loss.
Adoption consumes the retained slot; confirmed deletion/absence releases it.
If a configured limit is reduced below existing ownership, capacity stays closed
until enough retained allocations have been retired. This does not turn the
per-process Pool setting into a global provider quota. Verify restart, accepted
reattachment and lowered-limit debt in `test_allocation_capacity_restore.py` and
`test_allocation_recovery.py`.

New dispatched allocations freeze a 90-second recovery window and a 300-second
provisioning TTL, configurable through `allocation_recovery_seconds` and
`allocation_provision_ttl_seconds`. The window begins with issued creation,
never while queued for local capacity. Adoption renews the sandbox through the
backend's normal TTL before business preparation. Renewal failure retains the
exact handle for cleanup. Neither TTL nor an empty inventory proves absence.

`Store.replace_unstarted_allocation` may fence an allocating attempt before
Runtime submission and queue at most one replacement of the same logical Job.
It atomically creates cleanup of the old generation and retains its reservation.
The replacement acquires additional Scheduler and Pool capacity; local, node or
provider capacity rejection fails it explicitly. Regular capacity waits retain
their existing generation. Runtime submission intent or acceptance prohibits
replacement. Exhaustion survives a crash before terminal publication, and late
cleanup cannot remove the new session or its event collector. See
`tests/test_allocation_recovery.py` and the PostgreSQL submission/replacement race.
Legacy unknown allocations keep their previous conservative recovery policy.
The same request also freezes the provider expiry safety window. Once
`issued_at + provision_ttl + expiry_safety` has elapsed, a successful
provider inventory reconciliation that finds no matching allocation records
ABSENT and stops scheduling observations. A timeout, authentication failure or
other unavailable observation cannot establish absence. Cleanup then consumes
the ABSENT receipt and releases its exact reservation.

An explicit allocation ID passed to `SandboxPool.acquire` must match any reused
attachment. A replacement ID retires the old sandbox before reallocation; normal
same-Thread reuse without a replacement ID keeps its existing behavior. Check
`test_explicit_replacement_allocation_never_reuses_previous_attachment` in
`tests/test_allocation_dispatch.py` when changing this boundary.

## Pause Is A Durable Saga

Never implement user pause by only cancelling a process. Commit the Thread control generation and participant set first, quiesce each Harness, save its native session identity and workspace checkpoint, then release the sandbox. A service restart must claim the existing generation and finish it; it must not resume business execution while the desired state is paused.

Primary and child Harnesses are separate pause participants. Accepted Provider Jobs keep their external identity and may be reconciled while paused, but their terminal Outbox cannot wake the Primary Harness until resume. Unaccepted Jobs remain fenced. Any missing checkpoint is reported as degraded recovery, never as an exact resume.

## Applies to

Read this for Broker, Store, Runtime stream, pool, cleanup, cancellation,
Gateway lifecycle or telemetry changes.

## Non-graceful recovery model

Do not assume shutdown hooks run. PostgreSQL leases, allocation receipts and
frozen SandboxHandles are the recovery anchors. Startup repairs stale Thread
heads and claims expired work. Provider inventory can locate an allocation but
does not own lifecycle transitions or replace persisted execution identity.

Runtime preparation requests that are idempotent use the configured bounded
request policy: checkpoint restore, Runtime configure/bundle activation,
attachment and replayable Project File upload, Project File
reset/manifest/preserve and bounded checkpoint/artifact downloads. Defaults are
six total attempts with 1, 2, 4, 8 and 10 second waits. A legacy whole-file or
artifact streaming download discards its partial staging file and restarts at
byte zero; an object-backed upload
reopens the immutable object for every attempt. Deterministic 4xx rejection is
not retried.

Checkpoint download uses a separate immutable snapshot protocol for normal
production limits. Runtime creates a snapshot under its private state root and
returns an exact size and SHA-256. Host downloads 1 MiB ranges with configured
bounded concurrency (`runtime_checkpoint_download_concurrency`, default 4),
checks every Content-Range and snapshot digest header, then hashes the assembled
file before publication. A failed range retries only that range after refreshing
the provider endpoint; the whole transfer has a 900-second deadline. Snapshot
deletion is best effort after collection, with sandbox deletion as the final
storage boundary. A Runtime without the snapshot route retains the legacy
whole-file path during a mixed release rollout. This protocol does not retry
Harness execution or alter the Thread checkpoint pointer before verification.

Checkpoint restore is replayable from immutable object storage. Archives up to
8 MiB use the bounded whole-request path. Larger archives use an isolated
Runtime staging protocol with fixed 1 MiB chunks, immutable offsets, replay-safe
receipts and an exact total size/SHA-256 commit before extraction. A lost chunk
or commit response reuses the same upload identity and bytes; it never restarts
Harness execution. Chunks may arrive out of order with configured concurrency
(`runtime_checkpoint_upload_concurrency`, default 4, range 1-16); overlap or
conflicting replay is rejected and commit requires gap-free coverage. Runtime
replacement invalidates unfinished staging. Setting concurrency to 1 preserves
the serial rollback path.

For both restore paths, transport errors and HTTP 408, 502, 503 or 504
can refresh the endpoint and headers of the same sandbox within the configured
request retry budget. Concurrent chunks share the refreshed client. Old clients
remain available until in-flight requests finish. HTTP 429 backs off without
refreshing the endpoint. Never change the upload ID, repeat Harness input or
retry a deterministic validation rejection. Exercise both paths with
tests/test_runtime_client.py and lost chunk/commit responses with
tests/test_project_uploads.py.

Eager Managed Project Files use a separate configurable file-level limit
(`runtime_project_file_concurrency`, default 2, range 1-4). Each file streams
from immutable object storage through its existing replayable upload protocol;
the Host never holds several complete large files in memory. Batch admission
also respects the Runtime's 2 GiB aggregate staging limit. This setting does not
change checkpoint chunk concurrency.
Attached-sandbox reuse is content authoritative rather than age based. Runtime
re-hashes managed files; Host diffs the complete path/size/SHA-256 map against
the frozen Turn snapshot. Each add, update and delete is independently
idempotent. Manifest truncation, symlink/path anomalies or read failure fall
back to reset; normal snapshot differences do not.
When the backend declares `lazy_project_files_fuse`, Broker sends the frozen
manifest instead of eager bytes. Runtime reports mount/configuration through
stable `ProjectFSFailure` fields; only `fallback_allowed=true` plus the deployment
switch permits eager fallback. A first-open fetch failure is published as a
bounded Runtime warning with its stable code and remains visible to the Harness
as an errno; raw URL, token and transport detail stays internal. Ordered
checkout publish snapshots are ACKed only after CAS verification and a
lease-fenced idempotent database version. Worker loss before ACK leaves the
snapshot in Runtime state/checkpoint for the replacement Worker.

A fresh sandbox may write a new Thread checkpoint only after the previous
workspace restore is confirmed. A transport or archive restore failure skips
partial save entirely and preserves the last good pointer. Partial checkpoint
after a later execution error remains best effort, but must not convert an
unrestored empty workspace into the authoritative Thread state.

Codex completion is durable only after its app-server has observed stdin EOF
and exited. Before Runtime receives `harness.input.completed`, the Runner starts
a fresh app-server and verifies `thread/resume` for the same native ID. A failed
verification reports `native_session_unavailable`; checkpoint publication may
not claim a native session that a new process cannot resume.

Harness execution start, Provider submission, PTY creation and media-render
submission do not use this policy because a lost response can hide an accepted
external side effect. Those paths retain their accepted-handle reconciliation
contracts instead.

API commits a startable Turn to PostgreSQL before publishing its Turn ID to the
bounded Redis `ready:turn` stream. Each PlatformWorker replica treats the
entry as a wake-up hint and runs PostgreSQL admission. The Worker captures
the stream cursor before startup reconciliation. Periodic reconciliation
recovers expired leases and scans for new admission, including when Redis
is unavailable.

Core's `claim_ready_turn` considers the oldest eligible queue head in each
configured priority level and draws from the available weights `1..N`. The
oldest eligible Turn above the configured wait threshold gets the next
compatible slot. Per-owner, global and sandbox capacity are checked before
the admission and lease commit. Accepted work keeps its admission on takeover.
Terminalization frees the execution slot. Recorded sandbox ownership stays
charged until provider absence is confirmed.

The controls are `SANDBOX_HARNESS_TURN_PRIORITY_LEVELS` (default 3),
`SANDBOX_HARNESS_TURN_PRIORITY_MAX_WAIT_SECONDS` (default 120),
`SANDBOX_HARNESS_TURN_OWNER_CONCURRENCY` (default 3 across distinct Threads), and
`SANDBOX_HARNESS_TURN_GLOBAL_CONCURRENCY` (default 8). All Worker replicas
use the same settings. Signed-in users can set their default under Task
Scheduling in the account panel. Guest owners default to level 1. The
Worker reads the current preference when admitting queued work. With the
Core database environment loaded, run
`.venv/bin/python tools/set_thread_priority.py THREAD_ID PRIORITY`
to set a conversation override for queued work. Apply
`tools/migrate_turn_admission.py` explicitly during the Core schema rollout
with no active work and coordinate the new schema digest across Core consumers.

The same non-authoritative pattern applies to committed Jobs through the Redis
`ready:job` stream. `create_job_group` and confirmed drafts publish only after
their transaction commits; JobWorkers then compete through `claim_available_jobs`
and its PostgreSQL lease fence. The database fallback interval is independently
configured by `job_claim_poll_seconds` (15 seconds by default). It must not be
reused for accepted external status polling or Sandbox allocation
reconciliation, which have separate bounded settings.

Standalone task mode uses Redis ready notifications for dispatch. Runtime text,
tool output, model character progress and Child live fragments remain durable
in PostgreSQL but are not published to live Redis streams. Public state changes
increment one Core projection generation and coalesce into one durable dirty
row. Peer TaskProjector processes use leased `SKIP LOCKED` claims and Redis
generation CAS. The independent B-side client conditionally polls that cache;
Ali provides no task SSE, Webhook or bulk projection rebuild.

Runtime assigns every normalized event a monotonic sequence and appends it to a
private segmented execution journal before publication. Primary and Child
consumers retain only an in-memory aggregation window, publish bounded live text
through Redis, and commit aggregates at `stream_persist_seconds` (five seconds
by default). After commit they ACK the exact high-water mark; Runtime then
compacts fully acknowledged nonterminal segments. Terminal ACK schedules the
execution journal for delayed removal. A Runtime restart replays retained rows
and explicitly terminates an execution that lost its Harness reader; it never
starts the Harness again. Journal corruption, gaps or capacity exhaustion fail
closed instead of discarding uncommitted events.

- `QUEUED` may be scheduled normally.
- `RESTORING` and `STARTING` delete/recreate before Harness execution.
- `RUNNING`, `AWAITING_USER`, `DRAINING_INPUTS` and `CHECKPOINTING` reattach the
  recorded Runtime execution after its durable sequence.
- A missing Runtime execution after work began fails explicitly; the request is
  not replayed.
- Primary adoption reconstructs compatibility with the release revision in the
  durable SandboxHandle plus the Turn's frozen provider reference and Bundle
  digests. A provider reference is not a release revision, and the current
  release mapping must not replace the revision of an already running sandbox.
  The Pool still verifies the full compatibility key before reattachment.
- `CLEANING` resumes the persisted `pending_final_state`, capability revocation
  and exact sandbox deletion.

Cleanup retains capacity ownership until delete converges. OpenSandbox DELETE
must be followed by absence confirmation. Namespace cleanup never touches
resources without the product namespace.

Job execution has two leases. The business lease is heartbeated across every
adapter call and is fenced by generation. A persisted pre-submit intent makes
process death conservative: a replacement may reconcile or report unknown but
cannot resubmit. Terminal business state atomically creates a cleanup
obligation. The cleanup lease is independently heartbeated and retried across
restart; cleanup degradation is visible without changing a successful result.
Scheduler ownership is released only after external absence is confirmed.
Before timeout cancellation of an accepted external execution, JobWorker must
renew its exact Job lease; a stale generation cannot issue that cancellation.
Primary pause completion validates the current Turn lease, while Child pause
completion validates the current Job generation and live lease. A stale pause
attempt cannot settle a participant or enqueue cleanup for a newer owner.
Pause cleanup selects the exact accepted external execution ID, including
when its original attempt generation differs from the current lease generation.
When a Child/Reviewer attempt loop exits, its Worker stops the local Runtime
collector and detaches its local Pool slot under the attempt generation. The
provider sandbox and frozen acceptance receipt remain for the next owner or a
separately claimed cleanup; local detachment never proves provider absence.
JobWorker admission saturation must not stop cleanup or accepted-execution
recovery. One independent cleanup batch and a bounded observation capacity
(`job_recovery_concurrency`, default one) keep these paths progressing. Recovery
observations cannot submit work, and round-robin ordering uses the Job's update
time. Only acceptance newer than the latest applicable resume boundary is valid.
`Store.claim_job_cleanups` filters registered adapters before locking/limiting
rows; an empty adapter set claims nothing. Recovery-only claims also require a
valid accepted identity, and `JobWorker` rechecks it before any adapter work.
On shutdown or dispatch failure, the Worker joins its cleanup, admission and
recovery tasks before closing their Store or Pool. Validate these contracts in
`tests/test_job_worker.py` and `tests/test_job_postgres_concurrency.py`.
Reservation expiry is diagnostic, not permission to double-allocate a live
exclusive GPU; the durable cleanup obligation is the recovery authority.

`Broker._database_call` settles an in-flight database operation before propagating
even repeated cancellation. `_claim_turn_safely` records or releases a completed
claim; lease release and matching-generation bookkeeping settle together.
An explicit cancellation-handler marker prevents heartbeat, API stop and close
from interrupting cancellation handling again. `Task.cancelling()` alone does
not cover an explicitly raised `CancelledError`. Keep the database-read,
startup and repeated-cancellation barriers in `tests/test_cancel_boundaries.py`.

Unknown creation results remain charged and cannot be declared absent on the
strength of an empty inventory, lease expiry or audit-access error. An authorized
unstarted Job replacement uses additional capacity and retains the old cleanup;
it never reissues the old allocation or replays a business execution. Record the missing
provider evidence separately from current functional case results. Reclaim only
after authoritative reconciliation or verified retirement of the exclusively
owned test scope; do not change a historical result to make cleanup look green.

Startup orphan cleanup includes every non-RELEASED `sandbox_ownership` handle in
its protected set, including `RETAINED` sessions whose keepalive has not
expired. A Worker restart must not delete a retained provider sandbox merely
because no Turn is currently nonterminal. If provider lookup authoritatively
returns not found, Pool commits direct release of the stale ownership and a
normal Primary Turn may create a fresh allocation; it must not return the stale
404 indefinitely.

An accepted execution and its collected Artifacts are separate durable
boundaries. If submission/execution completed but Artifact collection failed,
the next worker generation reuses the persisted external ID and acceptance
receipt. It may query and collect the same execution, but may not submit a
replacement. The collection retry count is persisted and bounded. Deterministic
validation and Reviewer contract failures are terminal, because another read of
the same immutable result cannot repair them.

Structured output contracts are publication allowlists. Child manifests and
Operation role maps publish only explicitly authorized paths or roles; private
scratch and auxiliary outputs remain inside the sandbox. Every authorized role
must still be present exactly once, and missing, duplicate or identity-mismatched
outputs fail before publication.

Child completion and nested continuation delivery are concurrent durable
boundaries. After observing the original Runtime execution complete and no open
subordinate group, JobWorker must re-read the Child continuation before
terminalizing or collecting. A newly ready continuation keeps the parent Job
nonterminal and resumes the same native session on the next fenced observation.

Thread archival is a durable barrier: active Jobs/Groups and ready or claimed
continuation outboxes prevent archive. The final Job transaction locks the
Thread while creating its outbox, closing the archive race. Legacy blocked
outboxes remain quiescent while archived and return to ready on unarchive;
permanent dispatcher errors never hot-loop.

Once a Harness result is known, `begin_turn_cleanup` durably records the
original `pending_final_state`. A revoke/delete failure leaves the Turn in
`CLEANING`; it does not rewrite a successful result to `cleanup_failed` and it
does not publish the terminal state while resources remain. A replacement
Broker retries cleanup and publishes exactly that pending outcome after
convergence. This makes uninterrupted and crash-during-cleanup behavior equal.

Recovered Runtime completion uses the Turn's persisted execution ID when
applying appended-input receipts. Both replayed completion and an already
completed status response enter this path; a fresh `Runtime.run` is unnecessary.
Keep lease/generation and execution-ID checks on every input status write.
`test_broker.py` covers both receipt paths with an already delivered input and
asserts that recovery never resubmits the accepted execution.

Turn inventory lookup classifies every matching Sandbox independently. Recovery
selects one ready Sandbox with the recorded Runtime execution, deletes permanent
failures and duplicates, and waits for `starting` or transiently unhealthy
matches instead of failing/replaying the Turn. Cancellation deletes every match
regardless of health. A replacement process must `adopt` the selected Sandbox
before using Pool release semantics.

Warm and attached sandboxes retain their provider expiration timestamp unless
explicitly renewed. Rebinding first claims durable ownership, then renews when
the remaining TTL is below the configured provider threshold. Primary Turn and
Child/Reviewer Job leases drive periodic TTL checks while their sandbox is
active. Retained idle sandboxes have no active renewal loop; their retention
deadline is capped by the known provider expiration. Expired retained cleanup
commits DELETE_PENDING before provider deletion, and an incoming Turn waits for
confirmed absence before allocating a replacement and restoring its checkpoint.

Warm-pool health is not automatically optional. A failed convergence attempt is
`degraded` only when the Pool still contains a verified ready warm or attached
Sandbox; otherwise the execution backend is `unavailable` and `/api/health`
returns 503. Retry/backoff continues until a fill succeeds. This distinguishes a
missing optional slot for one Harness from a control-plane/authentication/image
failure that prevents every Turn. Verification is continuous: Pool entries are
boundedly re-read through the backend and Runtime health, confirmed missing
entries are retired, and a post-startup outage changes readiness back to 503.

All recovery deletion goes through `SandboxPool.retire`. It removes matching
attachment/expiry/idle ownership, preserves a failed deletion in `_retiring`,
and releases exactly one user slot only after backend absence is confirmed.
The ownership transfer and `_retiring.user_slot` OR-merge happen under one lock,
so concurrent/cancelled retirement cannot lose the capacity-release bit.
Direct backend deletion is reserved for namespace objects proven not to be
owned by this Pool.

## Observability contract

Follow [docs/observability.md](../observability.md). Use the shared `event`,
`operation`, `observed` and request middleware helpers. Business IDs remain
attributes; Trace IDs are SDK-generated. A recovered processing attempt starts
a new Trace linked to the previous attempt.

Allowed telemetry is structural: lifecycle, IDs, state, model identity, timing,
counts, bounded error codes and code locations. Prompts, replies, commands,
files, credentials, cookies, arbitrary headers, full URLs and raw exception
messages are forbidden.

Telemetry failure must not change the business result. Queues, disk, retention
and external export are bounded; PostgreSQL remains authoritative. `/health`
exposes writer and loss counters.

Authenticated Runtime telemetry always inherits non-empty Turn, Thread and
Sandbox identities from its capability after mismatch rejection. Local related
timeline queries scan each telemetry segment once, deduplicate with stable
fallback identities and build a temporary SQLite correlation index under the
configured data root. Direct/related filtering happens after the scan, so old
matches are not discarded by newer unrelated records; one global result limit
still bounds output.

Execution Graph projection uses SQL aggregate counts and bounded summaries. It
limits history, nodes, edges and Artifact details, returns truncation/continuation
metadata, and removes every edge whose endpoint is absent. Active nodes retain
their ancestor closure. Review Gate nodes expose the publication outcome rather
than inferring it from Reviewer Job state. Turn retries are takeovers after the
first claim, not raw lease generation.
Normalized model activity is also grouped by `(turn_id, job_id)` for per-Harness
ordinary input, cache-read input, cache-write input and output usage. Empty
`job_id` belongs only to the Primary Harness; Child and Reviewer usage is keyed
by its durable Job ID. The projection is bounded and deduplicates stable model
request IDs. If the selected usage window is truncated, Harness nodes are
conservatively labelled as partial rather than presenting an incomplete value
as a complete total.
History uses a stable `history_before` cursor and frontend merge/load-more
without duplicate nodes. When node ceilings apply, pending interactions,
required/warning Review Gates, active Jobs and their ancestors are retained
before terminal history; truncation is visible in the UI.

Child Harness activity has two durable grains. `job_activities` is the raw
Runtime event ledger used for reconnect, child summaries and diagnostics;
`job_display_activities` is a rebuildable semantic projection used by the
Execution Graph. Text deltas never become display steps. Native tool IDs pair
start/output/finish into one stable row, late output cannot regress a terminal
status, and warnings/errors remain visible. Raw replay and display projection
are committed together for new events; historical Jobs are projected lazily and
idempotently before display. Never delete raw rows or infer activity identity
from natural-language text to improve the UI.

The browser adds a presentation-only phase grouping over display activities.
This grouping cannot mutate the durable raw ledger or projection, and it uses
only native tool type plus structured command-action types. Raw diagnostics stay
available through the owner-scoped API; the ordinary timeline never becomes a
JSON/log viewer.

Primary and Child Harness details are a user projection, not a diagnostic
surface. A running Harness with no active projected tool remains visibly in
`等待模型响应`; text deltas never become rows. The operator raw API remains
available for replay and incident analysis even though the browser does not
request it.

Model usage telemetry retains logical input plus ordinary/cache-read/cache-write
dimensions and output. A local budget rejection is persisted before it reaches
the native Harness, so recovery and the user-facing failure do not depend on
whether Codex, Claude or DeepSeek preserves an HTTP response body. The latest
failed model activity may refine only a generic native rate-limit/harness error;
it cannot override a different explicit upstream failure.

The failed-Turn UI tip reads the sanitized Error Item. Raw Turn `error_detail`,
Provider bodies, credentials and command output remain diagnostic-only. Tip
dismissal is presentation state and never mutates Turn recovery or retry state.

## Runtime child durability

Runtime Code and Content Bundle status reads use the same bounded startup retry
as their idempotent uploads. Connection/transport failures and HTTP
429/502/503/504 retry at most eight times; permanent responses return immediately
for normal error handling. Configuration begins only after both Bundle stages
succeed. Harness execution submission is outside this helper and is never
replayed by bootstrap retry. Runtime client tests cover both reads, permanent
rejection and retry exhaustion.

`RuntimeClient.put_project_file` uses the same bounded retry only for immutable
byte uploads. Every attempt resends the complete original body; cancellation
propagates and deterministic rejection is not retried. One-shot streaming
uploads are not replayed by this helper. The Runtime project-file endpoint uses
a request-unique sibling temporary file, verifies the length, then atomically
replaces the destination. Cleanup owns only that request's temporary file,
including when an older disconnected upload overlaps a retry. Keep lost-reply,
bounded exhaustion, cancellation and overlapping-upload regressions in
`test_runtime_client.py` and `test_runtime_boundaries.py`.

Native Interaction delivery is tri-state. A successful stdin drain is
`delivered`; a failure before write is retryable; a drain failure after write is
`unknown` and must never be replayed as accepted or blindly written again. The
control-plane Interaction remains `responding` with the frozen answer until
authoritative completion or explicit recovery.

Supervised background commands persist a crash-safe `starting` intent before
spawn. They launch through `sandbox_runtime.background_supervisor`, which fsyncs
its PID/boot/start-time receipt before executing user argv and acts as a Linux
child subreaper. Double-fork and `setsid()` descendants remain owned by that
supervisor; parent exit is not Job completion until the descendant boundary is
empty. Every post-spawn failure kills and waits the supervisor boundary. Runtime
recovery can recover identity from the supervisor receipt, validates it before
SIGTERM/SIGKILL, and never targets a reused PID. Surviving boundaries are
quiesced before records become `interrupted` or replacement work can start.

For streaming control Harnesses, model-start/idle timing is per input, not per
process lifetime. Every explicit input-completion boundary resets the next
pending input to the model-start timeout; substantive output switches only that
input to the idle timeout.

Codex control interactions emit `harness.interaction.applied` only after the
native app-server response write succeeds. Runtime journals that execution-
scoped receipt and reconciles an UNKNOWN drain to delivered; Store atomically
marks the matching Interaction/item responded. Likewise every
`harness.input.completed` event immediately commits per-input applied/failed
state, so a later input failure cannot overwrite an earlier completion.

## Required fault checks

Disposable writable directories are not durable state. Long-running services
must reassert their log, diagnostic, artifact staging, Runtime download, media
staging, site staging, preview cache and local object shard directories at the
write boundary. Recreation is allowed only beneath the configured data root;
symbolic links and path escape fail closed. PostgreSQL, persisted object data,
Controlled work results and sandbox workspaces are authoritative or
non-recreatable and must never be replaced with empty directories.

`AS01` is the supplemental real gate for this boundary. It removes the Child
Harness and Controlled Operation artifact staging roots while their services
remain running, then executes the real P24 nested Child/`image.segment` flow.
It requires successful publication, zero `COLLECTION_RETRY` attempts and one
external execution identity per Job. AS01 is separate from the frozen 212-case
business catalog.

- API/Broker SIGKILL while a Runtime execution continues.
- Lease expiry and stale-generation write rejection.
- Transport loss with Runtime event replay and no second process.
- Runtime endpoint loss across the configured reattach window. Retries read the
  same execution after its durable cursor and never replay the initial POST.
- A primary model/Runtime failure followed by diagnostic collection or sandbox
  deletion failure. Cleanup remains a secondary warning and must not overwrite
  the primary failure code or user message.
- Warm sandbox claimed near its original expiration and a Turn longer than one
  Sandbox TTL; both must renew instead of receiving `SIGKILL` at the old time.
- Cancellation racing completion.
- Capability revoke or sandbox delete failure followed by recovery.
- Redis unavailable with PostgreSQL SSE replay.
- Checkpoint/object-store failure without false success.
- Worker death between accepted execution and collection retry, with the same
  external ID and no duplicate submission.
- Reviewer malformed verdict/schema failure, with Job and Review Gate reaching
  the correct terminal state in one transaction rather than waiting externally.
- Best-effort partial checkpoint after an execution exception; a later retry
  must inspect current project artifacts rather than trust stale Harness memory.
- Restore failure before Harness execution, proving the previous checkpoint
  reference remains unchanged and no partial checkpoint request occurs.
- A checkpoint larger than the monolithic threshold through an ingress that
  rejects requests above 1 MiB, including lost chunk and commit responses.
- Telemetry queue/export/disk failure without business-state mutation.

Use deterministic Harness fixtures for recovery mechanics and label them as
such. A separate real Provider case is required for claims about model behavior.

### Runtime stream sequence gaps

Heartbeats are outside the Runtime journal. Require positive integer sequences
on business frames and results. Ignore already consumed frames. On missing,
invalid or out-of-order frames, resume by GET on the original execution after
the last contiguous sequence. Never advance the cursor or publish a result
over a gap. Exhaustion raises RuntimeStreamInterrupted. A completed status
snapshot can recover a consumed final frame only at the matching cursor.
See the stream gap cases in tests/test_runtime_client.py.

## Runtime event frames

Runtime and RuntimeClient enforce a 32 MiB UTF-8 NDJSON record limit excluding
the LF delimiter. Check both constants when changing the protocol. Runtime
checks before journaling or advancing sequence. An oversized terminal receipt
is replaced with a bounded failure (or cancellation). The client bounds
unfinished input before extending the buffer. Oversized frames fail with
`runtime_frame_too_large` without retrying the original input. Other invalid
records emit `runtime.frame.invalid` with a bounded reason distinguishing
JSON, schema and sequence gaps. Resume only after the last contiguous receipt.
Use the synthetic split-frame and oversize cases in test_runtime_client.py
and test_runtime_configuration.py. Do not log frame content.

## Agent efficiency report

Use `PYTHONPATH=src .venv/bin/python tools/agent_efficiency_report.py --env-file .data/config/platform.env --days 7 --logs .data/logs`
on an authorized deployment. Supply --turn for one Turn. The Core read uses
a read-only snapshot, fixed timeouts and a 100000-row limit on each detail
query. --rates uses the model_usage_report price format and does not estimate
a price for incomplete model groups. Do not treat missing Turn records or
unknown price as zero work or zero spend.

The Gateway records numeric input estimates during its existing request
walk. Only protocol metadata determines buckets. No new user text, images,
tool data, identifiers or command arguments are exported. The estimates
cover string values and media, exclude structural overhead, and are separate
from provider usage and reservation. Explicit compaction requests are
observable. Internal native context processing and embedded Skill text may
not be separately identifiable. Log retention and DB coverage differ.

Group concurrency counts distinct Jobs active during the union of measured
attempt intervals. Gaps are excluded. Queueing, worker overhead or waiting
for external status can occur inside an attempt. It is not a speedup ratio.
A completed Turn records protocol completion, not an assessment of user
satisfaction. See docs/test-evidence/agent-efficiency-20261227.md.

## Failed model receipts and cancellation wakeups

A successful HTTP transport can carry a failed Responses terminal frame.
OutputProbe validates input, output and cache fields from that same frame.
Reject incomplete totals, contradictory cache counts and mixed protocols.
Gateway settlement reuses the original reservation and its existing parent
accounting. Failure remains failure. Never infer a refund from a zero ledger
entry. Read budget_by_receipt in tools/agent_efficiency_report.py separately
from reported usage and monetary rates. It joins the selected model ledger
rows to reservations and excludes unrelated reservations.

Commit Job cancellation before notifying the existing ready stream. Only
an authoritative database read and a current lease may drive cancellation of
an accepted execution. Redis failures retain the polling fallback. Normal
Child status defers transient retries to the Worker so cancellation can be
observed between attempts. Submission recovery retains its original bounded
lookup window. Keep approved files and sibling output intact. On failed,
blocked, unknown or cancelled jobs expose the count of retained unchecked
artifacts without listing them as ready downloads.

The execution graph aggregates loaded primary and child usage by Turn and
retains the last eight visible entries through the selected Turn. Distinguish
reported tokens from budget units or cost. Do not add tool durations to
model token totals. See tests/test_gateway_security.py, tests/test_job_worker.py,
tests/test_execution_graph.py and tests/browser_execution_graph.cjs.

### Finalization, snapshots and delivery counts

Measure finalization from the first CHECKPOINTING event through COMPLETED.
Report the cleanup interval separately. The lease owner emits saving_outputs
only for real Runtime output entries, saving_checkpoint for validated range
assembly, and verifying_checkpoint before CAS persistence, verification and
activation. Counts include verified reused bytes. These events do not imply
terminal success. The daily efficiency report uses the same phase boundaries.

An Artifact path beginning with `input/` represents a frozen input identity
in the project-file flow. Do not count it as a new output or as proof of a
byte transfer. A non-input row may still be an intermediate. For a visible
record join the artifact to its transcript item. Preserve historical versions,
immutable snapshots, partial flags and user-requested redelivery.

The primary worker reuses only the same Thread's previous CAS object and
same Turn's frozen artifact references. Only independently verified bytes
can be reused. Unavailable prior data falls back to the current Runtime.
The optional snapshot index contains up to 4096 SHA-256 values, one per
1 MiB block. A missing or malformed index uses normal range download.
The initial implementation compared equal offsets. A sub-block shift can
miss most blocks. Full size, digest and archive verification still precede
activation. After activation the persistent mirror can copy the retained
snapshot, verifies the destination, and has no authority over the Thread
pointer. Cleanup releases the temporary snapshot on success or failure.

Check tests/test_runtime_client.py, tests/test_runtime_persistent_workspace.py,
tests/test_store.py and web/src/turn-state.test.js for fallback, identity,
transaction failure and progress. Verify a real two-Turn fixture with an
unchanged large source except for one byte, then compare transfer counters
and committed versions. A trace time improvement alone does not prove reuse.

### Reattachment and offset-independent reuse

After stream interruption refresh the same sandbox endpoint and its scoped
headers. Retry only a GET of the existing execution after the last contiguous
cursor. Never submit another POST for an uncertain execution. An authorized
prior checkpoint block may now satisfy any equal-sized matching SHA-256 slot
in the new manifest, consuming that slot once. Full snapshot verification,
timeouts, early exit after eight misses and lease fencing remain mandatory.
This optimization covers whole-block relocation; it cannot resynchronize
arbitrary sub-block shifts. See tests/test_operations_ten.py and
tests/test_runtime_client.py.

### Sandbox allocation safety and reporting

Cold Primary sandboxes with durable ownership cap the normal lifetime and
`allocation_provision_ttl_seconds` at `primary_sandbox_provision_ttl_seconds`
(default 120 s). Job provisioning keeps its own 300 s default. During an
uncertain create the Broker revisits the same intent after each observation
with `primary_sandbox_reconcile_seconds` (default 5 s) between attempts, within the original deadline. After terminalization, a queued
head caps the interval after an inconclusive empty inventory at 10 s.
Transport failures retain normal backoff. Never infer absence until a
successful scoped empty read after the frozen lifetime plus safety window. Persist the
handle before renewing to normal lifetime and binding to a Turn. The stored
creation request remains authoritative across a rollout. When a Provider
result is unknown, do not shorten the lifetime already recorded. Continue
requiring the safety margin, an unstarted terminal Turn and a fresh scoped
inventory observation. No existing attached sandbox, warm reserve or accepted
execution is replaced by this optimization.

An empty Job inventory result only proves absence when its observation started
after the frozen provisioning lifetime plus safety window. A request that
straddles this boundary must be observed again. During replacement,
`allocation_max_overlaps` limits simultaneous overlapping dispatched Jobs per
namespace and Provider (default 1, 0 waits for prior release). Blocked creates
stay PENDING, retaining their reservations. Unrelated creates, observation,
cancellation and cleanup remain eligible. The original generation keeps its
cleanup ownership. Monitor the age of pending work when reducing the limit.

Unknown creation causes use fixed categories in sandbox audit events.
Resolved ownership hides the historical diagnostic from current state.
Monitor the ten-minute sandbox-health report described in
`deploy/ali/efficiency/README.md`. Provider inventory failures cannot change
ownership or authorize resource release. Regress with `test_sandbox_health.py`,
`test_sandbox_ownership.py` and the isolated PostgreSQL allocation races.

### Stream stalls

`RuntimeStreamBuffer` advances a single cumulative ACK target only after
persistence. One sender drains it without holding the commit lock. Terminal
flush waits for the sender, while abandonment cancels it. The existing journal
cursor and replay rules apply on RPC failure. Gateway in-progress writes run
serially with one pending cumulative update. Drain them before final status
and token settlement. Neither change increases the periodic persistence rate.

Compare operation duration histograms for `stream.upstream_gap` (time between
reads), `stream.upstream_wait` (awaiting the next upstream bytes),
`stream.gateway_observe` (chunk processing, including finalization on a
terminal chunk), `stream.gateway_send` (time until the downstream consumer
resumes), `stream.progress_write`, `stream.redis_publish` and `stream.runtime_ack`.
A stage taking at least 250 ms emits a content-free `stream.stage.slow` event.
These durations overlap. A slow upstream read includes transport and upstream
service time and cannot distinguish those causes by itself. Never capture
chunks, prompts or authorization data for this comparison.

### 从排队到首段正文

排查“卡在等待响应”时，按 Thread、Turn、执行 ID 和模型请求 ID 区分各轮。先查[准入原因](../../src/sandbox_harness/common/db/turn_admission.py)和持久化环境阶段，再查[模型观测](../../src/sandbox_harness/common/models/model_activity.py)及[流传输阶段](../../src/sandbox_harness/common/events/stream_timing.py)。把排队、准备、上游响应、下游传输和页面可见分别记录。

- 网关使用单调时钟。响应头、首个有效输出、首段公开正文和页面首屏是四个观察点。不要跨进程相减单调时间，也不要累加重叠区间。
- `first_output_ms` 使用 `OutputProbe.feed` 的判断。工具调用或思考增量也可能触发首个有效输出。此时正文计数仍可为零。首段正文需另有非空公开文本证据，用户何时看到还需浏览器测量。
- 按[模型活动测试](../../tests/test_model_activity.py)复验空帧、工具、正文和终态。只保留计数、耗时及允许的关联字段。报告窗口、样本量、缺失与冲突数量。缺测不能填零，日志缺失不能据此重试外部工作。
