# Data Model

This document describes the tables implemented under
`src/sandbox_harness/common/db/`. `domain.py` defines API/runtime models; not
every domain concept has a separate table.

All fresh authority schemas apply the shared DDL conventions: non-empty table
and column comments, explicit `pk_`/`uk_`/`ck_`/`idx_` names, database defaults
for scalar and required timestamp fields, and bounded CHECK constraints for the
critical Task, Turn, Job, Media Job and GPU reservation states. Cross-domain
relationships intentionally retain application-fenced identities instead of
database foreign keys; this is an architecture exception rather than an
implicit DDL default.
Structured `*_json` columns are JSONB in PostgreSQL and canonical JSON TEXT in
SQLite tests. The application boundary continues to expose canonical strings,
including the historical empty-string sentinel represented as a JSON string in
PostgreSQL, so existing digest and idempotency comparisons remain stable.
Every mutable row has non-null `created_at` and `updated_at`; SQLAlchemy update
statements receive a shared client-side `updated_at` default, while PostgreSQL
owns safe insert defaults. Dialect-specific upserts set `updated_at` explicitly.
Only append-only, immutable or schema-identity rows may omit the pair, and each
such table is explicitly listed in `TIMESTAMP_EXEMPTIONS`. The convention test
rejects missing mutable timestamps, stale exemptions and empty reasons.

Stable protocol states and bounded numeric domains use database CHECK
constraints. Extensible activity labels remain strings but must match the
shared identifier format. Every domain
also owns an append-only `schema_migrations` history; GPU uses
`gpu_schema_migrations`. The current pre-launch business-domain baseline is
schema version 4 (GPU remains version 2) and does not provide compatibility
with earlier test schemas.

Acknowledged cross-domain Outbox commands are retained for seven days by
default. Destination Inbox receipts are eligible after fourteen days only when
a later receipt proves the same ordered stream advanced; the newest receipt in
every stream is retained indefinitely for exact lost-ACK recovery.
PlatformWorker performs indexed, bounded per-domain batches and publishes row
counts plus a configurable backlog warning.

## Threads

`threads` stores browser owner, frozen Harness defaults, title, checkpoint
reference, native Harness thread ID, active Turn pointer, last-read Turn, the
next transcript Item sequence, an optional scheduling `priority` override and
nullable `archived_at`. Turn admission reads the override first, then the
owner's `owner_admission.priority`, with 1 as the default.

One Thread belongs to one hashed browser owner. `active_turn_id` serializes
execution; a queued follower is not claimable until this pointer advances.
Archived Threads are filtered from the default list and cannot accept a new
Turn until restored.

## Turns

`turns` stores the original message and attachments, frozen model/reasoning
selection, delivery mode, ingress-derived network access, state, sandbox ID, error, lease owner/expiry,
recovery generation, Runtime execution/cursor, capability nonce, trace context,
cancellation intent and pending final state.
Task-mode Turns additionally store the latest bounded `public_activity_code`,
`public_activity_title`, `public_activity_detail` and update time. Runtime may
write these fields only through the lease-fenced `public_activity` event; they
are not transcript text and ordinary chat Turns reject the event.
`project_files_frozen` distinguishes an intentionally empty ProjectFile
snapshot from a Turn that has not frozen inputs yet.

`admitted_at` records the first execution admission. Core commits it with the
Turn lease. It counts toward execution capacity until the Turn is terminal
and survives lease expiry and Worker takeover. An admitted Turn without an
ownership record also reserves sandbox capacity until its sandbox is recorded
or the Turn ends.

`network_access` is frozen as `public` for a Turn submitted with a valid account
Session. Anonymous direct submissions are `restricted`. It is part
of the idempotency contract and survives queueing, restart and lease recovery.

`(thread_id, idempotency_key)` is unique. Implemented states are:

```text
QUEUED, RESTORING, STARTING, RUNNING, AWAITING_USER,
DRAINING_INPUTS, CHECKPOINTING, CLEANING,
WAITING_USER, COMPLETED, FAILED, CANCELLED
```

`WAITING_USER`, `COMPLETED`, `FAILED` and `CANCELLED` are terminal.
`AWAITING_USER` retains a live Runtime execution.

There is no separate sandbox-attempt or capability-grant table. Current sandbox,
lease and capability identity are fields on the Turn; OpenSandbox metadata and
telemetry provide additional audit evidence.

## Job groups

`job_group_drafts` and `job_groups` store an optional bounded `public_title`.
The title is part of a non-empty request's idempotency digest, is inherited
atomically when a Draft is confirmed, and is repeated into read projections for
the group's Jobs. It is presentation metadata only: Job objectives, commands,
parameters and internal identifiers remain outside the B-side task summary.

## Sandbox allocation ledger

`sandbox_allocations` separately persists Job sandbox creation intent, frozen
request/profile, source Job generation, provider/namespace/allocation identity,
state and exact returned handle. A create claim has its own owner and expiry.
UNKNOWN allocations remain owned even when no provider inventory match is found.

`reconcile_after`, `reconcile_attempts`, `reconcile_token` and
`reconcile_expires_at` provide durable observation scheduling and fencing,
independent of the original create owner. The due index covers namespace,
provider, state and scheduled time. These fields are part of the current exact
domain schema. Fresh SQLite and PostgreSQL databases create them directly;
existing databases with an earlier shape require an explicit idempotent
migration before service startup. Repository initialization never adds them
implicitly.

New dispatched allocations freeze `recovery_policy_json` and persist `issued_at`
when the allocator claims a create. PENDING and definitively rejected capacity
waits do not consume the uncertain-create window. Legacy rows receive an empty
policy and no invented issuance timestamp. `jobs.allocation_replacements` is the
durable count of additional allocations allowed after an uncertain unstarted
creation. Attempt outcomes ALLOCATION_REPLACED/ALLOCATION_EXPIRED fence prior
workers; cleanup retains the original attempt receipt and reservation. A claim's
`retry_kind` carries replacement or exhausted recovery across Worker restarts.

## Turn inputs

`turn_inputs` stores appended messages with per-Turn sequence and idempotency
constraints. Status is `pending`, `delivered`, `unknown`, `applied` or `failed`.
`delivery_mode` records the native delivery result such as an immediate steer or
deferred safe point.

## Standalone task projection

`internal_tasks.projection_generation` is the monotonic source fence for the
current public B-side task view. `task_projection_dirty` contains at most one
row per task with its newest generation, urgency, due time and bounded claim
lease. Peer TaskProjector processes publish an owner-scoped Redis projection
with generation CAS and delete the dirty row only when that same generation was
stored. Redis contains no projection history and is never execution authority;
cache loss is repaired only for a subsequently changed or requested task.
`internal_tasks.projected_status` is the latest successfully published public
status used by the paginated task list. The `(owner_id, created_at, id)` index
supports descending keyset pagination without scanning or loading an owner's
complete history.

Agent task completion is independent from Turn completion. `internal_tasks`
stores the caller's expected deliverable filenames, completion state, verified
receipt and bounded continuation count. Each task-mode Turn stores one immutable
structured decision. `continue` (and a missing decision) creates its follower
Turn atomically under a source-derived idempotency key. `complete` is accepted
only when every expected filename is backed by a non-partial delivery Artifact;
pending actions and external work still keep the public task nonterminal.

## Private user Skills

`user_skills` is the owner-scoped logical identity and active-version pointer.
Its lifecycle is `ACTIVE`, `DISABLED` or `DELETED`: disabled rows remain
manageable but cannot bind to new Turns, while deleted rows are hidden and
retained only for fenced recovery and garbage collection.
One `user_skill_drafts` row and its draft files are mutable; publication creates
immutable `user_skill_versions` and `user_skill_files` rows under an exact
manifest digest. `user_skill_operations` owns durable public-URL import claims,
leases, retries and delete supersession. Deleted Skills are hidden immediately
and retained for the configured recovery window.

`turn_user_skills` freezes exact versions and mode (`auto` or `required`) before
a Turn becomes executable. A normal next Turn on the same Thread resolves the
current active version; internal continuation Turns copy their source bindings.
`turn_user_skill_usage` records Runtime-verified activation and Python execution
counts. Required bindings gate chat/Task completion. Skill files remain normal
content-addressed objects and are included in object-GC reference snapshots.

## Items and events

`items` is the durable Thread transcript. `(thread_id, sequence)` is unique.
Types are `user_message`, `agent_message`, `reasoning`, `plan`, `command`,
`tool`, `file_change`, `artifact`, `approval`, `warning` and `error`.

`events` is the ordered per-Turn SSE/replay log with primary key
`(turn_id, sequence)`. Runtime-originated events additionally store execution ID
and source sequence so replay is idempotent. PostgreSQL is authoritative; Redis
Streams only wake clients and retain a bounded replay aid.

## Files

`uploads` associates immutable uploaded objects with a browser owner. Its
single-column `id` is a deterministic SHA-256 of owner and object reference;
the unbounded object reference is ordinary data and is no longer part of a
primary key or unique index.
`artifacts` indexes immutable `/workspace/outputs` exports by Turn. Its
non-null `partial` flag records whether that Turn exposed the file before a
degraded or failed publication boundary. Once partial within a Turn it cannot
be downgraded; a later successful Turn creates a distinct complete history row.
`project_files` versions logical `assets/...` and `artifacts/...` paths per
Thread. Deletion writes a tombstone version; older versions remain queryable.
Artifact publication atomically creates the Artifact, its user-visible Item and
the corresponding artifact ProjectFile under the owning Turn lease.
`artifacts.partial` is part of the current exact schema and uses a false server
default for safe additive migration. An existing database must be upgraded and
backfilled by an explicit migration before service startup; initialization
validates the schema digest and fails closed on a mismatched shape.

`turn_project_files` is the immutable per-Turn input manifest. It stores the
selected ProjectFile ID, path, version, source, SHA-256, size, MIME and object
reference. The Broker creates it once after registering initial attachments and
materializes only these rows. Later ProjectFile versions cannot change a running
or recovering Turn, including when the frozen manifest is empty.

Object bytes live in the configured content-addressed local or S3/BOSS store.
References are `sha256:<digest>` and reads verify both size and digest.

`checkpoint_versions` is the immutable checkpoint publication ledger. It stores
owner/Thread/source Turn, parent version, object reference, SHA-256, size, native
Harness thread ID, partial flag, structural verification receipt, state and
activation timestamps. States are `STAGING`, `VERIFIED`, `ACTIVE`,
`SUPERSEDED` and `INVALID`.

Activation supersedes the previous ACTIVE version and updates
`threads.checkpoint_ref/native_thread_id` in the same Core transaction. The
Thread columns remain the fast current projection. ACTIVE plus the two newest
SUPERSEDED versions are retained; uncommitted versions expire after the object
GC grace. GC marks every non-INVALID ledger object before sweeping.

## Media references

`media_drafts` and `media_jobs` freeze `generation_mode` plus reference
snapshots containing ProjectFile ID/path/version, SHA-256, object reference,
role, usage and inspected media metadata. Public API responses omit the internal
object reference.

`media_reference_uploads` stores owner-scoped, expiring presigned PUT tickets
and the ProjectFile created after full upload verification.

`media_reference_assets` is the cross-Thread content cache keyed by SHA-256. It
stores the stable `aniforge/...` BOSS key/public URL, BOSS publication status,
Ark Asset ID/status/error and a renewable preparation lease. The table prevents
concurrent Workers from uploading or registering the same content twice.

`media_job_outputs` records every immutable result of a Job. Most image, video
and audio Jobs have one primary output; a Tripo Job can atomically register a
primary model and rendered preview. Each row points to its Artifact and, for
`workspace`/`delivery`, its ProjectFile. `media_jobs` retains the primary output
columns for the Runtime fetch contract and stores the external task ID plus
reported credit consumption.

## Static site deployment

`site_projects` owns a globally unique public slug, Thread/owner identity,
status and current immutable version pointer. `site_drafts` stores the
content-addressed validated tar and confirmation state; `site_draft_files`
indexes its individually content-addressed files for efficient owner-scoped
preview. `site_deploy_jobs` stores asynchronous phase, progress, lease, error
and terminal timestamps for the independent Site Worker. Its generation fences
every mutation; attempt count and next-attempt timestamp survive restart and
drive bounded retry/manual continuation. `site_drafts.request_digest` covers the
complete frozen request for concurrent database idempotency.

`site_versions` is unique by project/version and project/bundle digest.
`site_files` maps each version path to its immutable object reference, MIME,
size and SHA-256. The Worker writes objects before one transaction inserts the
version/files, advances the project pointer and completes the Job. Partial
object writes are never visible. Rollback updates only the project pointer;
downline changes project status while retaining version history.
Activation follows successful streaming verification of every referenced
object. Missing/corrupt objects are repaired from the validated staged archive
before this transaction.

## Interactions

`interactions` stores execution-bound approvals/questions, request/response,
idempotency key, responding owner and response lease expiry. The unique native
identity is `(turn_id, runtime_interaction_id)`. Only the matching active Runtime
execution can receive a response.

## Sandbox inspection

`sandbox_controls` is the durable exclusive user-control record for one Thread.
It binds owner, live Sandbox, generation, short-lived capability nonce, Execd
PTY session and expiry. `sandbox_port_grants` records private, revocable port
preview access. `sandbox_audit_events` records structural control/file/process/
port actions without commands, terminal output or file content.

These rows do not make a Sandbox persistent. `threads.checkpoint_ref` and
ProjectFiles remain the restore source after a Sandbox is deleted.
Release compares the live managed-directory manifest with current ProjectFiles.
The selected resolution is audited; preserved terminal edits enter checkpointed
`project/work`, while saved versions create new immutable ProjectFile rows.

## Users and account Sessions

`users` stores stable account ID/owner ID, normalized unique username, Argon2id
password hash, optional avatar object reference/MIME/version, disabled flag and
timestamps. Username changes do not change the owner ID used by Threads and uploads.

`auth_sessions` stores only the SHA-256 hash of a random Cookie token, account
ID, expiry, creation and last-seen timestamps. Password reset/disable revokes
Sessions by deleting rows. Anonymous browser identities remain stateless signed
Cookies and do not create `users` rows.

## Capability authority

`capability_ledger` is the PostgreSQL authority for signed nonce identity,
expiry, revocation, normal/public request counters, and token
reserved/consumed totals. A parent nonce links Job spend to its Turn/Group
ceiling. `model_token_reservations` records one Gateway model-request identity,
the requested output limit, conservative reservation, final charge and
terminal state. Finalization is idempotent; an unfinalized reservation remains
charged against availability after process restart rather than reopening
budget.

## Media execution receipts

`media_jobs.generation` fences every claimed Worker generation.

`media_jobs.source_job_id` is an optional unique link for a Durable Job delegated
to MediaWorker. An additive SQLite/PostgreSQL upgrade leaves old rows NULL.
Source Job/lease validation, the internal confirmed MediaDraft and MediaJob are
committed together; their empty origin Turn prevents a second continuation.
Frozen source Artifact references remain internal rather than masquerading as
public ProjectFile references. Source cancellation is checked before the
provider request and terminal output commit.

Registered external transports commit `provider_started_at` before submission;
only an authoritative pre-accept rejection clears that ambiguity marker. A
cancelled request with no native ID and a possible submission remains UNKNOWN.
Multi-file results use one primary output and stable `output_NNNN` roles;
ordinary Provider primary/preview/auxiliary roles remain valid. The source Job's
ArtifactGateway remains the publication authority for delegated rows.
All single-Job Worker mutations require this value; no owner-only compatibility
path exists. Heartbeat failure invalidates the active generation locally.
`media_job_executions` stores the immutable sanitized Provider result receipt
and content-addressed staged output list. It is written before download and
before terminal Artifact binding respectively, allowing retry/restart without
another billable Provider submission or another download after object staging.
Pending `media_reference_uploads` are archive/delete obligations only until
their durable `expires_at`; expired rows remain queryable for audit.

## Schema upgrades

`Store.initialize` creates missing tables and performs explicit additive ALTERs
for existing installations. There is currently no external migration runner.
Changing a SQLAlchemy model alone is insufficient for an existing database; see
[database migration guidance](development/database-migration.md).
