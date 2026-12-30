# State and Data Contracts

External execution failures use the canonical phase, retry and side-effect
fields defined by [External execution error contract](external-error-contracts.md).
Do not encode retry safety in free-form `error_detail`.

## Applies to

Read this before changing domain contracts, a domain repository, Broker state
transitions, API writes, SSE, project files, interactions or cancellation.

## Actual durable schema

Accounts owns users, auth sessions and registration claims. Core owns Threads,
Turns, events, inputs, artifacts, project files, interactions, Jobs, allocations
and sandbox ownership. Media owns media drafts, Jobs, outputs and references.
Sites owns site projects, drafts, deployment Jobs, versions and files. Each
business session is rejected if it touches another authority's tables.

There is no separate sandbox-attempt or capability-grant table. Sandbox
identity, capability nonce, lease and Runtime cursor live on `turns`.
`checkpoint_versions` owns immutable checkpoint history; the latest ACTIVE
object reference and native Harness thread ID are projected on `threads`.
OpenSandbox metadata and structured telemetry provide additional evidence but
are not substitutes for database state.

## Thread and Turn serialization

- Browser ownership is `ThreadRow.owner_id`. Follow the
  [principal rules](authentication-and-ingress.md) for stable account ownership,
  anonymous direct access and authentication on WJ ingress.
- `ThreadRow.active_turn_id` is the serialization head.
- `ThreadRow.archived_at` removes a Thread from the default list. Archiving is
  allowed only after every Turn is terminal; archived Threads reject new Turns.
- `CoreRepository.create_turn` rejects `delivery_mode=start` while a nonterminal active
  Turn exists. Queued Turns do not become claimable until `claim_next_turn`
  advances the Thread pointer.
- `(thread_id, idempotency_key)` is unique. Reusing the key with different
  message, attachments, profile or delivery mode is a conflict.
- A worker may claim only the Turn referenced by its Thread's active pointer.

An internal continuation that failed with
`sandbox_workspace_restore_unavailable` before a Runtime execution ID was
assigned still owns factual completion context. The next non-internal Turn in
the same Thread prepends that context to its Runtime message while preserving
the user's public message verbatim. The context forbids replaying completed
external work. Forwarding remains eligible if the recipient also fails before
Runtime execution starts; `start_runtime_execution` marks it delivered, after
which it is never attached again.

For user input the API persists the request and wakes the lease holder.
[TurnBroker](../../src/sandbox_harness/common/execution/turn_broker.py)
serializes live sends by Turn. A RUNNING execution processes pending inputs
before group notices. AWAITING_USER drains interaction responses. If the
transport loses acknowledgement the input is unknown. Only explicit refusal
can release a live reservation for deferred handling.

For a directly delegated group, [Job terminal transactions](../../src/sandbox_harness/common/db/job_terminal.py)
expose a live notice only once the group is terminal and the outbox is ready,
unsuppressed and outside a frozen batch. The current RUNNING execution can be
newer than the source Turn. The notice uses a stable outbox-derived input ID.
Only a matching execution receipt under the active lease consumes the notice.
Nested results stay with their direct parent. When no live delivery applies,
[PlatformWorker](../../src/sandbox_harness/services/platform_worker/job_continuation.py)
uses the durable batch claim rules. Verify partial completion, late receipt,
takeover and duplicate delivery with [continuation tests](../../tests/test_job_continuation.py).

Live delivery reads at most 64 outbox keys ordered by `(created_at, id)` and
fetches up to eight eligible bodies. Skip IDs sent to this execution before
reading bodies. A stored result or serialized fact above 64,000 bytes becomes
an on-demand lookup hint. An empty page can still have a next cursor when
nested or previously sent entries occupy the window. Release the input lock
and check user input before the next page. The cursor is local to one scan.
Neither cursor advancement nor Runtime append is an authoritative receipt.

Terminal budget repair walks eligible group IDs in pages of 32, excluding
reservations created after the pass began. Recheck terminal state under the
group row lock. Within a group, read reservations in pages of 32 ordered by
account and budget key. Keep a single transaction for that group, including
its release ledger. An interrupted pass starts at the first eligible group.
See [batch and restart tests](../../tests/test_job_batch_bounds.py) and the
[PostgreSQL verification](../test-evidence/job-batches-20261229.md).

Direct Media output is authoritative in the Media database until promotion. A
successful `workspace` or `delivery` output must cross the typed
`media.promote` command and receive a Core Project File identity before
PlatformWorker creates the Primary continuation. This rule is shared by image,
video, audio and model3d output; `candidate` output remains inspectable without
Project File promotion.

## Implemented states

`TurnState` defines:

```text
QUEUED → RESTORING → STARTING → RUNNING
RUNNING ↔ AWAITING_USER
RUNNING → DRAINING_INPUTS → RUNNING
RUNNING → CHECKPOINTING → CLEANING → terminal
terminal = WAITING_USER | COMPLETED | FAILED | CANCELLED
```

This diagram describes Broker behavior, not a database CHECK constraint.
Changes must inspect all state sets in Core transactions and Broker; duplicated
terminal/acceptable-state sets are contract-sensitive.

`AWAITING_USER` means a live Runtime execution is blocked on an interaction and
is recoverable. `WAITING_USER` is a terminal Runtime result after checkpoint and
cleanup. Do not interchange them.

## Lease and recovery fencing

`lease_owner`, `lease_expires_at` and `recovery_generation` form the worker
fence. A new owner increments generation. Heartbeat, state, Runtime sequence,
execution start, checkpoint and cleanup writes validate owner and generation.
Never add an authoritative worker write without the same fence.

Cancellation is a persisted `cancel_requested` decision. Completion and cancel
serialize in the database; when cancellation already won, a later completed,
waiting or failed outcome becomes `CANCELLED` unless cleanup itself failed.

## Events, Items and inputs

- Events are per-Turn replay records ordered by `(turn_id, sequence)`.
- Host preparation boundaries append lease-fenced `state` events with stable
  `environment_phase` codes and bounded numeric progress only. They contain no
  file paths or content. API refresh projects the latest phase while the Turn
  is in sandbox allocation or environment restore; terminal history remains an
  audit trail and never changes Turn authority.
- A Runtime `THREAD_TITLE` frame updates eligible Thread metadata under the
  current lease. [Event persistence](../../src/sandbox_harness/common/db/events.py)
  maps the durable notification to `ITEM_UPDATED` with a `thread_title` payload.
  A new wire frame does not automatically extend the PostgreSQL event constraint.
- Appending an input never closes an assistant message. The Runtime recognizes
  Codex assistant item identity, Claude message starts and DeepSeek assistant
  message identity. The first nonempty public fragment carries `message_start`
  in the journal. Native message IDs stay inside the Runtime. Flush buffered
  text before this marker, atomically close the earlier open reply and create
  the next Item with its receipt, then bind subsequent live deltas to its ID.
  Without a marker, keep the existing tool, step and input-completion boundaries.
  Do not infer a split from text, time, a user action or an acknowledgement.
  Test the [stream and input sequence](../../tests/test_input_timeline.py).
- Runtime replay identity is `(source_execution_id, source_sequence)`.
- Items are the durable, Thread-ordered transcript. Text deltas update an
  existing agent Item instead of inserting one row per token. Native public
  text and tool-output fragments are coalesced by `RuntimeStreamBuffer`: the
  first public text establishes its Item, later fragments commit on the shared
  `stream_persist_seconds` interval, and every control/terminal boundary first
  flushes the preceding fragments. Child and Reviewer activity uses the same
  mechanism rather than one `JobActivityRow` per native fragment.
- JobActivity display sequence is Job-global, while replay coordinates are
  scoped by `(job_id, runtime_execution_id, runtime_sequence)`. A nested Child
  continuation may restart its Runtime sequence at one without colliding with
  the preceding execution's display rows.
- `TurnRow.runtime_sequence` and Child activity cursors are committed high-water
  marks. Runtime ACK is sent only after the matching database transaction
  succeeds. A failed or unknown transaction leaves the journal unacknowledged
  so replacement Workers replay it; ACK must never precede commit.
- Each Primary live-text envelope carries the exact durable `agent_message`
  Item ID established by the first committed text in that segment. Tool and
  step boundaries close the current message; later text establishes a new Item
  before live publication. Never route live text by execution ID alone.
- Input status is `pending`, `delivered`, `unknown`, `applied` or `failed`.
  Transport loss after delivery becomes `unknown`; it is not permission to send
  the input again as new work.
- Interaction identity includes the Runtime execution. Late responses from an
  old execution cannot reach a replacement process.

## Files and objects

Optional multi-format source outputs may use `ArtifactGateway.emit_matching`
with the frozen collection's MIME patterns. This is content-based selection
before object persistence; default `emit` remains strict. Selected outputs must
have dense positions and stable item keys across retries. Store's generation,
Core role, disposition, MIME and cardinality checks remain authoritative; selection
never widens the contract or suppresses declared/content mismatch errors.

Uploads and artifacts are immutable object references verified by SHA-256 and
byte limits. `project_files` versions logical `assets/...` and `artifacts/...`
paths; deletion is a tombstone. Managed project files are materialized into the
sandbox and excluded from checkpoint archives to avoid duplicate storage.
Artifact, transcript Item and artifact ProjectFile publication commit in one
lease-fenced transaction after the immutable object write.
`sandbox-file` maps semantic lifetime to controlled Runtime roots. A delivery
cleanup intent is attached to the exact output batch and source/output digest.
Host publishes the Artifact and Project File before returning that receipt;
Runtime deletes only an unchanged regular source under `project/work`, and the
checkpoint is committed afterward. Missing/mismatched receipts or changed
sources retain the work copy. Direct `/workspace/outputs` publication remains a
conservative delivery without automatic source deletion.
The hidden output marker is a Turn batch fence, not a native-execution fence.
Additional inputs may create multiple Runtime execution IDs inside one Turn;
re-entering the same batch preserves outputs and cleanup intents. Starting a
different Turn batch clears both before Harness execution. A later execution
must explicitly overwrite or delete an earlier output it intends to supersede.
Managed files larger than 4 MiB use `RuntimeClient._put_project_chunks` for both
byte and streaming sources. `sandbox_runtime.project_uploads.ProjectUploads`
stages at most four uploads with 2 GiB aggregate declared bytes outside
checkpoints. Chunks are bounded to 4 MiB and retried by upload ID, offset and
identical bytes. A matching final size/digest precedes atomic target replacement;
repeated commit returns a receipt without republishing. New writes and reset
invalidate older unfinished uploads. Cancellation aborts staging; ten minutes
without activity expires it on subsequent upload activity, and Runtime startup
removes abandoned stages. Incomplete transfers restart after Runtime replacement.
Initialization binds a frozen Runtime/reset epoch and issuance timestamp;
the client bounds all initialization retries to 60 seconds. Runtime rejects
initialization older than ten minutes or over 60 seconds in the future. The
128-receipt limit rejects admission rather than forgetting a still-valid old
writer. Reset and Runtime replacement rotate the epoch.
Old Runtimes lacking this protocol fail explicitly for large files, with no
oversized fallback. This does not change checkpoint or attachment transport.
`tests/test_project_uploads.py` covers transport, resource, cancellation, path
and overlapping-write boundaries.
For providers without lazy filesystem capability, Host materialization streams immutable objects into this protocol with bounded
file-level concurrency. `runtime_project_file_concurrency` defaults to two and
is limited to the Runtime's four active writers; each scheduled batch also
respects its 2 GiB aggregate declared-byte limit. A failed member cancels the
remaining batch, and the next fenced Turn may safely retry the immutable files.
For an attached eager sandbox, the Runtime hashes every regular managed file and
returns one complete manifest. The Host compares the desired frozen snapshot by
path, size and SHA-256: unchanged files perform no object read or upload;
modified and new paths upload individually; paths absent from the desired
snapshot use the idempotent single-file delete endpoint. A fresh sandbox, a
truncated manifest or any symlink/path anomaly uses full reset. Ordinary add,
update and delete are never implemented as reset-all fallback.
Providers declaring `lazy_project_files_fuse` instead receive the exact frozen
Turn manifest. Runtime mounts `project/assets` and `project/artifacts` read-only;
metadata operations do not fetch content, first open verifies a complete
Gateway stream into a bounded content-addressed cache, and cache data stays out
of checkpoints. `sandbox-file checkout` installs a same-Turn read overlay while
preserving already-open descriptors. Ordered publish snapshots use Runtime
`publish_id` as database idempotency identity. Broker persists each immutable
object and version under its current lease before exact ACK cleanup. Pending
publish snapshots enter the checkpoint and are drained before a later Turn
freezes its manifest. A structured mount failure may use eager synchronization
only when both the failure and configuration allow fallback.
`ArtifactGateway` detects MIME from content before enforcing the frozen output
contract. Matroska/WebM detection reads only the bounded EBML header and its
DocType element (RFC 8794); filenames, declared MIME and text inside an unrelated
element cannot establish the container type. Truncated, unknown or ambiguous
headers stay unrecognized, and a declared/content mismatch remains an error.
Headers beyond the 4096-byte sniff limit remain unknown. The audio/video hint
follows the existing MP4 declaration policy; media validators separately check
tracks, decodability and the requested product properties.
`tests/test_job_artifacts.py` covers detection through contract-bound publication.
Failed or degraded publication atomically marks every Artifact and visible
Artifact Item from that Turn partial. The state is monotonic within one Turn;
a successful retry in a new Turn retains separate historical evidence.

Checkpoint restore streams into bounded staging storage and exposes stable
public error codes. Invalid tar data, unsafe member paths and attempts to
traverse an existing workspace link all return `checkpoint_archive_invalid`;
the Runtime must not expose parser- or host-specific exception text. Tests for
these cases must also assert that no workspace or image-managed Skill bytes
were modified. Size framing failures use `checkpoint_content_length_invalid`,
`checkpoint_size_mismatch` or `checkpoint_too_large` as applicable.

Checkpoint save writes the immutable object, records STAGING, verifies archive
digest/path boundaries and Codex SQLite/native identity, then records VERIFIED.
ACTIVE transition and Thread pointer update are one transaction. A crash before
activation leaves the previous ACTIVE untouched. Stale STAGING/VERIFIED rows
expire only after the configured object-GC grace.

A deterministic archive rejection before Harness start, or an explicit native
session failure whose Runtime result excludes the current input ID, may mark the
bad ACTIVE version INVALID and reactivate the newest SUPERSEDED version. The
current Turn remains failed with `checkpoint_version_rolled_back`; the platform
does not resend its message. A user-initiated later Turn uses the fallback.

Durable Jobs write a pre-submit `SUBMITTING` intent under the active Job lease
before any external call. A heartbeat covers submit, status, reconcile,
cancel, collect and pause. If a process dies after intent but before acceptance,
a replacement generation reconciles the durable evidence; it never blindly
replays submit. A confirmed unstarted allocation may be retired and retried,
while an accepted Runtime execution must be reattached.
Descriptor timeout is frozen into `JobRequest` and measured from the first
Attempt across restarts. Unsupported cancellation becomes a soft cancel that
continues observing the accepted execution; unsupported reconciliation is
rejected before group commit.

The business Job outcome and cleanup are separate durable facts.
`job_cleanups` retains the immutable adapter/external acceptance receipt,
claim lease, retry count and last error. A successful Job remains successful
while cleanup is pending; workers retry idempotent revoke/Sandbox/resource
release across restart until completed. Failed cleanup claims persist an
exponential retry delay in `claim_expires_at` (two seconds through a five-minute
ceiling); pending cleanup is not immediately reclaimable, while unknown
ownership and capacity remain retained. Group terminalization releases unused
budget and creates its continuation outbox in the same transaction.
Resource reservations remain capacity-authoritative while their state is
`reserved` or `running`; TTL expiry alone never makes an exclusive GPU reusable.
Adapter start/status/collect/pause/cancel/cleanup heartbeats the reservation.
Cleanup confirms capability revocation and external Sandbox absence before the
Scheduler release, which is always the last step.
Cleanup commits `external_quiescence -> capacity_release -> completed` as
separate claim-fenced transactions. A crash after external absence skips
quiescence on retry; a crash after Scheduler release repeats only the
idempotent release and then commits completion, without trying to renew an
already released reservation.

Child/Reviewer allocation receipts freeze provider, allocation ID, compatible
profile, planned execution ID and original reservation identity. Phases
`awaiting_capacity`, `allocating`, `preparing`, and `runtime_submission` distinguish
resource allocation from execution acceptance. Only the final boundary may have
started user work. `record_job_submission_allocation` rejects a Runtime submission
marker when durable cancellation already won. Allocation lookup checks cancel
during both initial start and replacement-worker recovery.

Pool callers opt into `retain_unresolved_allocation` only with a durable cleanup
owner. `before_create` persists the create phase after capacity acquisition.
Pending capacity is keyed by `(provider, allocation_id)`; adoption consumes the
existing slot. Empty inventory is not proof of absence. Cleanup persists a
discovered handle under its claim fence before deletion and does not require
Runtime health for unstarted allocations. Confirmed absence is durable before
Scheduler release, so another Worker can finish the retry decision. Original
attempt generation survives terminal cleanup. Pending allocation IDs also fence
orphan deletion and provider switching. Relevant regressions live in
`test_harness_job.py`, `test_sandbox_namespace.py`, and `test_broker.py`.

## Reviewer gates

Operation Descriptors declare the validator IDs each output role can produce.
The Job Coordinator rejects an undeclared requested validator before creating a
Group or reserving GPU/Provider capacity. Adapter receipts remain authoritative
at publication; prompt text cannot invent a validator contract.

Descriptor `review_policy` is frozen into each output contract. Required and
optional policy both keep the validated collection as candidates and create a
read-only Reviewer Job; disabled policy does not infer review from prompt text.
`review_gates` binds that Job to one source Job generation, artifact role and
exact ordered Artifact/digest set. Deterministic validator receipts are loaded
from the source collection and frozen into Reviewer context before scheduling.
The Job and Gate are inserted by the same Store transaction; no Reviewer Job is
claimable without its gate. Every terminal Reviewer transition applies an
availability outcome even if Adapter collection was never reached. Non-success
Job state, Gate state, optional publication/warning, Job result and group
continuation outbox commit in one transaction, so continuation cannot observe a
terminal Reviewer with a pending Gate.
Continuation outboxes contain only bounded Job facts: identity, state, result
digest, result availability, stable error code and compact Review Gate
state/warning. Arbitrary Adapter result bodies remain addressable by Job ID and
are never copied into the bounded continuation batch.
The continuation prompt defines `result_available=true` as an intentional
omission and names the one-shot `sandbox-job job --job-id` / `sandbox-job group
--group-id` reads. Harnesses must wait for continuation before reading; they do
not poll Job state in a model loop.

A digest-bound `PASS` atomically promotes candidates and publishes late
delivery Items if the source group already terminated. `REVISE`,
`EVIDENCE_REQUIRED` and `BLOCKED` retain candidates. Required execution failure
is visibly unavailable and retryable; optional execution failure promotes the
otherwise valid collection with an explicit availability warning. Gate replay
is idempotent and a changed source identity is never accepted.
Required gates can attach only to an unpublished `awaiting_review` candidate
collection. Optional advisory review may group immutable Artifacts from
multiple Jobs/roles plus generic Artifacts, but has no publication target and
cannot roll a published collection back to blocked.

Child Harness inputs stream from object storage to Runtime with a declared
length. Count, per-item, aggregate bytes and reserved disk are checked before
acquiring a Sandbox; neither Host nor Runtime may buffer a full valid input.

Thread deletion uses the same Thread row barrier as the last Job transition.
It rejects nonterminal Jobs, incomplete cleanup, active resource reservations,
open budget and pending continuation. Once all obligations are closed it
deletes Job activities, Artifacts, cleanups, leases, Attempts, reservations,
outboxes, budgets, snapshots, drafts, groups and Jobs in dependency order; no
generic execution row may outlive its Thread.

Before first materialization a leased worker freezes `turn_project_files` and
sets `turns.project_files_frozen`, even for an empty manifest. Recovery and
normal execution must use that snapshot rather than the Thread's later current
versions. Runtime output carries the owning Turn batch ID; publishing a batch
owned by another Turn is a program error.

## Required checks

- Transaction and idempotency tests in `test_store.py`.
- Scheduling/recovery behavior in `test_broker.py` and
  `test_event_bus_boundaries.py`.
- Cancellation races in `test_cancel_boundaries.py`.
- Owner boundaries in `test_user_isolation.py` and `test_thread_read.py`.
- Runtime receipt/replay behavior when the change crosses that boundary.

## Live input attachment bindings

After materializing a pending TurnInput's authorized attachments, Broker calls
`prepare_turn_input_artifacts` before Runtime append. The Store checks the active
Turn lease/generation, execution identity, cancellation and input identity.
Deferred execution freezes the same bindings in `start_runtime_execution`.
This publishes immutable input Artifact identities without asserting input
receipt or completion; those remain separate Runtime-backed transitions.

Bindings have stable IDs per input/name. Repeated preparation and applied
receipts cannot duplicate them. `turn_input_artifacts` retains every immutable
ID so an existing Child grant still sees its original version, while path lookup
selects the latest prepared input in input-sequence order. Initial Turn project
snapshots are never replaced by mutable Thread files. Owner checks also apply
to attachment-only catalog rows. Broker, Store and Gateway tests cover live and
deferred consumption, recovery, same-name replacements and old grants.
