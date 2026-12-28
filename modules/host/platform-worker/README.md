# Platform Worker

Host control-plane execution service. Every replica may claim durable Turn,
continuation and interaction work. A database-fenced leader lease owns singleton
coordination loops such as warm-pool convergence, lifecycle relay, model catalog
refresh, expiry and orphan cleanup.

- Entry: `sandbox_harness.services.platform_worker.platform_service:run`
- Databases: accounts, core, media and sites through independent repositories
- Runtime state: `.data`; immutable code/resources: selected service release
- Verification: leader fencing, API-independent restart, Turn recovery, Outbox and real Ali cases

The API persists requests but does not run PlatformWorker loops.
After a committed startable Turn, API publishes its ID to the bounded Redis
ready stream. Every PlatformWorker may observe the hint and compete in
PostgreSQL weighted-priority admission. Core checks Thread order and capacity
before committing the lease. Periodic PostgreSQL scans also dispatch eligible
work when Redis is unavailable.

Primary Runtime streams use the shared event buffer. Public text is available
through bounded Redis live deltas while PostgreSQL receives aggregated batches
on the configured interval; Runtime ACK follows the lease-fenced commit.

Workspace restore must complete before the Worker may replace the Thread's
checkpoint. A failed restore releases the fresh sandbox while preserving the
last good object reference. Checkpoints above 8 MiB use the Runtime's 1 MiB
idempotent chunk protocol with configurable bounded concurrency.

For an authenticated owner with a READY persistent workspace binding, a new
Primary Sandbox freezes the generic mount identity and bypasses the pristine
warm pool. Runtime first attempts an exact size/SHA-256 mirror restore from the
mounted workspace, then falls back to authoritative CAS on any miss. Missing,
provisioning, degraded or unsupported workspace capability never blocks a Turn.
Child, Reviewer and Operation Sandboxes never receive the user mount.

Checkpoint objects publish through the Core-owned version ledger. Structural
and native-state verification precedes ACTIVE; deterministic pre-input failure
can reactivate the previous verified version but never replays the failed Turn.

Attached sandboxes expose a content-verified managed-file manifest. PlatformWorker
diffs it against the frozen Turn ProjectFile snapshot and issues per-path reuse,
update, add and delete operations. Only fresh or untrusted manifests use full
reset. Every environment boundary and bounded file/byte count is persisted as a
lease-fenced state event for API/browser recovery.

For an explicit delivery cleanup intent, PlatformWorker first persists the
Artifact and artifact ProjectFile, then requests digest-bound Runtime source
cleanup and only afterward commits the checkpoint. A cleanup error is a warning
and leaves the source in the checkpoint; it never invalidates the delivery.

## Live input delivery

After commit, the API wakes the worker holding the Turn lease through the
ready stream. The worker reads ordered input rows, freezes attached objects
and reserves each live write before calling Runtime. Only explicit rejection
returns an input to the safe-point queue. A lost acknowledgement cannot cause
a fresh execution. A delivered input becomes applied only on a Runtime receipt.

A job group wakes the thread only after all members reach terminal states.
The active worker passes the sealed group to the current execution as a
factual update. The outbox remains ready until the execution returns the
matching input ID. Without a live consumer the continuation dispatcher
creates an idempotent internal Turn. Individual completions update progress
only. Nested groups retain the parent Job protocol. Interaction responses
are delivered by interaction ID and never implicitly approved by chat text.
