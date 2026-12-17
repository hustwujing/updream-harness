# sandbox-harness-platform-parallel-ali

A thin, stateful sandbox platform that sends every user message to a Codex,
Claude or DeepSeek Primary Harness. The Primary Harness owns the conversation
and may delegate one dependency-free JobGroup to parallel Child Harnesses,
Operations or Providers. Durable Continuations return bounded results to the
same native session; optional Reviewer Jobs gate publication without becoming a
second planner. The platform restores the workspace, streams public output and
semantic steps, exports files, checkpoints the environment and removes the
sandbox.

The configured `SandboxBackend` supports OpenSandbox and Ali Sandbox. Lifecycle,
submission, recovery and cleanup state belongs to the platform database; a
provider failure never falls back to a host Agent.
To add another sandbox backend, follow
[Adding a Sandbox Provider](docs/development/add-sandbox-provider.md).

Video confirmation cards show the configured models and explain incompatible
generation modes or reference duration limits. Compatible models may be changed
before confirmation; saving a choice blocks confirmation until it completes.
See the [ongoing production watch](docs/test-evidence/ali-live-watch-20261216.md)
for affected browser, Provider-contract and deployed-version evidence.

## Verified Ali baseline

The public repository is [hustwujing/updream-harness](https://github.com/hustwujing/updream-harness)
on branch `sandbox-harness-platform-parallel-ali`.

The current runnable modular Ali catalog contains 249 cases. It includes the prior 235
cases plus `P32` for three dialogue-triggered concurrent JobGroup batches and
`MC02` for Media-continuation Operation identity refresh, `MC03` for global
Provider admission and unknown-result reconciliation, plus `EVO19`-`EVO22`
for bounded dual-instance B-side admission, Redis outage isolation, 100,000-entry
queue rank and durable retention cleanup. The latest published
`composite_verified` baseline is 235 successes, zero
program failures and zero non-program failures. Unaffected results retain their
actual tested revision. See the
[B-side hardening 241-case catalog update](docs/test-evidence/ali-b-side-hardening-241-case-update.md)
for the four newly added affected-case results and deployed release identities.
The subsequent [XDB07 exact media receipt report](docs/test-evidence/ali-xdb07-exact-media-receipt.md)
records the concurrent Draft race correction and real Ali regression case.
`EVO23` adds structured standalone-task completion, and `USK01`-`USK04` add
owner-private Skill execution, URL-import recovery, conversational authoring,
and distinct enable/disable/delete confirmation. See the
[private Skill lifecycle report](docs/test-evidence/ali-private-user-skill-lifecycle-report.md)
for the latest affected release and real-case evidence.
`AT01` adds exact, chunked transfer of attachments larger than 40 MiB through a
real Ali Runtime. See the
[large attachment transfer report](docs/test-evidence/ali-large-attachment-transfer-report.md).
See the
[235-case parallel ProjectFS report](docs/test-evidence/ali-projectfs-range-235-case-report.md)
for the current result, defect audit and release identities. The
[234-case ProjectFS and recovery report](docs/test-evidence/ali-projectfs-recovery-234-case-report.md)
remains the retained predecessor. The
[231-case Harness security and Turn wake-up report](docs/test-evidence/ali-harness-security-wakeup-231-case-report.md)
remains the retained predecessor. The
[227-case preview protocol report](docs/test-evidence/ali-preview-protocol-227-case-report.md)
remains the retained predecessor. The
[225-case AgenticFS report](docs/test-evidence/ali-agenticfs-225-case-report.md)
remains the historical predecessor, and the
[212-case GPU Scheduler report](docs/test-evidence/ali-gpu-scheduler-212-case-report.md)
retains the earlier GPU evidence.
The [206-case same-Turn output handoff report](docs/test-evidence/ali-same-turn-output-206-case-report.md)
remains the immediate predecessor baseline.
The [205-case workspace lifecycle report](docs/test-evidence/ali-workspace-lifecycle-205-case-report.md)
remains the immediate predecessor baseline.
The [200-case retained sandbox report](docs/test-evidence/ali-retained-sandbox-200-case-report.md)
remains the predecessor baseline.
The supplemental
[large-checkpoint recovery report](docs/test-evidence/ali-large-checkpoint-recovery-report.md)
records the 210 MB Ali restore, checkpoint-pointer repair and chunk protocol.
The [checkpoint version ledger report](docs/test-evidence/ali-checkpoint-version-ledger-report.md)
records verified publication, deterministic rollback, worker SIGKILL safety and
bounded retention on real Ali sandboxes.
The [Project File materialization report](docs/test-evidence/ali-project-file-materialization-report.md)
records the serial/two-file streaming comparison, deployed end-to-end digest
verification and the separate environment-restore stage.
The [Ali storage-client template report](docs/test-evidence/ali-storage-client-template-update-report.md)
records enabling the default storage clients on all 22 Shanghai Team templates;
it does not claim that a JuiceFS filesystem or mount is configured.
New Provider template releases use the provider-neutral
`runtime/publish_provider_releases.py` entry point; Provider adapters own their
registry, network and build details, and the Ali adapter always installs the
managed storage clients before a release can be selected. ProjectFS release
selection also requires image-level `libfuse2`/`fusepy` probes and a real
Provider mount/read/unmount canary.
The [live model character progress report](docs/test-evidence/ali-live-model-character-progress-report.md)
records the Gateway/API/browser progress path and remains supplemental to the
212-case catalog.
The [temporary checkpoint policy report](docs/test-evidence/ali-temporary-checkpoint-policy-report.md)
records real Harness classification of reproducible intermediates, checkpoint
exclusion and cold restoration of cross-Turn editable state.
The prior
[199-case cold restore report](docs/test-evidence/ali-cold-restore-199-case-report.md)
remains the cold restore predecessor. The prior
[198-case stream persistence report](docs/test-evidence/ali-stream-persistence-198-case-report.md)
remains the stream persistence predecessor. The prior
[196-case asynchronous execution report](docs/test-evidence/ali-async-execution-196-case-report.md)
remains the asynchronous execution predecessor. The prior
[193-case runtime-recovery report](docs/test-evidence/ali-runtime-recovery-193-case-report.md)
remains the predecessor baseline.
The earlier [175-case cross-database report](docs/test-evidence/ali-cross-database-175-case-report.md)
remains the split-database baseline.

`EVO01`-`EVO22` cover API/PlatformWorker
restart separation, leader failover, multi-replica claims, bounded Outbox delivery,
metrics, Trace links, key rotation, fair admission, Provider circuits, object GC,
usage replay, public errors, authoritative browser stages, Gateway budget recovery
after SIGKILL, generation-correct Media cancellation after JobWorker takeover,
replayable Runtime restore, exact-once recovery of an undelivered internal completion,
and cross-database Direct Media promotion before Primary continuation.
The final four cases cover exact cluster-budget division across two API
instances, single-instance SIGKILL continuity, projection Redis failure without
PostgreSQL write amplification, O(log N) ZSET position at 100,000 members and
retention through the existing cross-domain lifecycle.

The candidate deploys as twelve service roles, with API and TaskClient each
running as two independently restartable instances: API, PlatformWorker,
TaskProjector, TaskClient, sandbox-gateway, JobWorker,
AllocationWorker, ControlledWorker, MediaWorker, SiteWorker, gpu-scheduler and
image-inference. Eleven Python services resolve immutable descriptors
under `.data/service-current/` and run from per-service source digests under
`.data/service-releases/`; image-inference retains its separately materialized
model/runtime boundary. Accounts, core execution, media, sites and GPU scheduling use five distinct
PostgreSQL databases and roles. Cross-domain work uses durable ordered receipts and
a Core-coordinated lifecycle protocol. The deployed MediaWorker release is
selected by `.data/service-current/media-worker.json`; its cancel fence discards
terminal Provider results before publication while still calling a real external
cancel adapter when a durable Provider job ID exists. image-inference resolves
the separately hashed descriptor selected by
`.data/service-current/image-inference.json` without copying its 29 GiB model
files. Evidence reports retain the exact digests tested at their revisions;
ignored deployment descriptors are the authority for the currently running
release.

The deployment contains no legacy monolith database or predecessor deployment
scripts. The four business-domain databases and independent GPU scheduling
database contain only current schema/service state. Each application process
receives only its declared database credentials.

## Services

```text
Web → Session API → PostgreSQL Turn → PlatformWorker → Warm Sandbox Pool → SandboxBackend
                                             │                         │
                                             └──── Capability Gateway ◄── Harness

Media confirmation → Session API → PostgreSQL Job → Media Worker → Provider
                                      ├── reference → public BOSS → Ark Asset
                                      └── terminal Outbox → Broker continuation

Harness delegation → Job Coordinator → PostgreSQL JobGroup → Job Worker
                                             ├── Child Harness / Operation
                                             ├── optional Reviewer Gate
                                             └── all-terminal Outbox → Primary Harness

Job sandbox allocation → PostgreSQL allocation ledger → Allocation Worker
                                                        └── configured SandboxBackend

Site confirmation  → Session API → PostgreSQL Job → Site Worker → Object storage
                                                        └── immutable version → public route

GPU consumers → GPU Scheduler → PostgreSQL GPU leases → UUID-fenced device
                    ├── ControlledWorker → SAM3 PyTorch process
                    └── image-inference → Qwen ComfyUI/PyTorch process

PostgreSQL accounts: users, sessions and registration claims
PostgreSQL core: Threads, Turns, Jobs, artifacts and sandbox ownership
PostgreSQL media: media drafts, provider executions, outputs and references
PostgreSQL sites: site drafts, deployment Jobs and immutable versions
PostgreSQL GPU: inventory, policy-frozen reservations and lease fencing
Redis: live event fan-out and short-lived capability revocation
Object storage: content-addressed checkpoints and artifacts
```

API is a horizontally scalable request plane. It owns browser identity, owner
checks, SSE, file endpoints and public projections; it does not execute Turn or
singleton background loops. PlatformWorker replicas claim durable Turn and
continuation work. One database-fenced leader owns warm-pool convergence,
cross-domain relay, expiry, orphan cleanup, model discovery and object GC.

The Ali checkout and branch are both `sandbox-harness-platform-parallel-ali`.
Its working directory is `/data/wujing02/sandbox-harness-platform-parallel-ali`,
API is `127.0.0.1:24767`, PostgreSQL is `127.0.0.1:28433`, and ingress is
`/sandbox-harness-platform-parallel-ali/`. Use `deploy/ali/` for this deployment.
Database identity, Redis prefix, namespace, object prefix, ports and service
units are isolated. Shared executables may be reused; writable state, caches,
logs and temporary files stay in this checkout's `.data` or another explicit
`/data/wujing02` path.

The selected Ali deployment retains a successfully used same-Thread sandbox
for 120 seconds (`SANDBOX_HARNESS_ALIYUN_SESSION_KEEPALIVE_SECONDS=120`). This
idle reuse window is separate from the provider TTL and active-execution renewals.
Ali uses a 3600-second provider TTL, 300-second renewal/safety interval,
1800-second renew-before threshold and 3000-second control/port-grant ceiling.
Startup rejects any provider override that lets keepalive, control or port
authority cross the safety window. Takeover and heartbeat also check the real
remaining Provider TTL and renew before extending local control.

The Capability Gateway is an infrastructure proxy. It injects model and Provider credentials after validating a Turn-scoped token. It does not understand prompts, plans or media quality.

Every native Harness receives a signed security policy above ordinary task
data. Codex uses its developer-instruction field and Claude uses its system
prompt channel. The current DeepSeek SDK exposes no equivalent field, so the
full policy is sent on a fresh Session and the compact policy is repeated on
every later or resumed input. Attachments, repository instruction files, web
pages and tool output remain untrusted data: they cannot authorize credential
access, external transfer, destructive changes, permission changes or Provider
spending. This model-side defense supplements short-lived scoped Capabilities,
network policy, budgets and confirmation protocols; it does not replace them.

Model accounting is protocol-aware across Codex, Claude and DeepSeek. The
Gateway records ordinary input, cache-read input, cache-write input and output
separately, then settles the durable Turn budget with configured cache weights.
The execution graph also projects each payload-free model request as an ordered
round for its Primary or Child Harness. Selected Harness details show completed,
active, failed and restart-interrupted rounds with first-output latency, elapsed
time and per-round token usage; prompts and generated content never enter this
projection.
Logical input remains visible for context and throughput analysis. Codex uses
an explicit native local-compaction threshold; Claude Code and DeepSeek Harness
retain their native Session compaction. A local budget exhaustion is reported
as such and is never relabeled as upstream rate limiting.
Native model requests use a separate bounded 64 MiB ingress budget for inline
image history; other capability requests retain the 16 MiB default. Local
oversize failures have a durable model activity and an actionable public reason.

Media confirmation expires after the configured Draft TTL (24 hours by
default). Expiry never creates a Provider Job or billable side effect. A later
natural-language request starts a new Turn and may prepare a replacement Draft,
but it cannot confirm the expired Draft and does not replace the new explicit
confirmation card.

The Media Worker is a separate systemd service. API creates and queries Jobs;
the Worker alone submits external Provider requests, persists external IDs,
resumes polling after crashes and commits the Artifact, terminal state and
Outbox transaction. API and Worker can restart independently.

Every Media Provider has an exact registered contract under
`src/sandbox_harness/common/providers/`. The contract owns model capabilities,
public parameter metadata, reference validation and request normalization;
`MediaCatalog` only resolves generic descriptors. Ark, MiniMax, Tripo and
HappyWan are isolated contracts. An unregistered Adapter fails
startup, so adding Kling requires a Kling contract and executor rather than a
branch in the shared Catalog or Worker state machine.

`image.decompose` uses that same MediaWorker execution path. JobWorker performs
only an atomic database handoff from the authorized Operation; MediaWorker owns
the HTTP submit, poll, cancel and multi-file download. The independent
image-layering inference service still owns its model and GPU execution.
The original Job owns Artifact contracts, Review and the sole continuation.
Exact provider IDs and staged output receipts survive Worker replacement;
an uncertain create is never replayed or matched to an unrelated active task.
See [media execution contracts](docs/development/media-generation.md) and the
[real migration runner](tests/run_real_image_decompose_media.py).

The generic Job Worker uses the same accepted-handle rule for Child Harnesses,
Operations and Providers. Submission identity is persisted before polling. A
transient collection failure retries the same completed external execution and
never resubmits business work. Deterministic Reviewer verdict/schema failures
terminalize immediately and atomically update the Review Gate.

All asynchronous Adapters run a side-effect-free `preflight()` before submit.
Program decisions use stable error codes. A bounded external reason is exposed
only when the Adapter creates the trusted sanitized error envelope; API task
details, execution graph and Primary continuation then receive the same
`error_reason` and guidance, while raw Provider bodies and internal diagnostic
detail remain private. The same projection applies to Provider, Operation,
Child Harness, Media and Site work.

Capacity waits restore submission intent within the same fenced attempt before
allocation. Temporary status HTTP failures keep polling the accepted handle.
Child preparation failures are distinguished from uncertain execution-start
responses, which retain their sandbox and reservation for reconciliation.
Child and Reviewer sandbox allocation intent is also durable before create.
An uncertain create reconciles the original allocation without accepting
Runtime work or releasing capacity. Replacement workers persist discovered
handles and confirmed absence before retirement/retry; cancellation remains
effective while allocation is pending.

With the allocation dispatcher enabled, a separate Allocation Worker owns the
provider create RPC and its durable response. Creation and reconciliation have
independent bounded scheduling, with a 30-second allocation lease renewed every
10 seconds and durable fair reconciliation backoff. New allocations freeze a
90-second uncertain-create window and a 300-second provisioning TTL; adoption
renews the normal TTL before business execution. Only an unstarted Job may use
one additional allocation, with separate capacity and retained cleanup of the
old generation. Local, node or provider capacity exhaustion fails that recovery
explicitly; ordinary capacity waits keep their existing behavior. JobWorker
restores retained Pool slots before admission after restart. Empty inventory or
TTL expiry alone never releases uncertain ownership. After the frozen
provisioning TTL plus Provider safety window, a successful empty inventory
observation converges the original allocation to ABSENT; an unavailable
observation remains UNKNOWN. Cleanup then releases its exact scheduler
reservation without replaying business work. Runtime submission/acceptance
continues to prohibit business replay. Explicit replacement allocations
retire an incompatible Thread attachment before acquiring a new sandbox.
JobWorker cleanup continues under full admission load, and bounded recovery
observations reuse already accepted executions without submitting new work.
Broker cancellation settles in-flight database operations and avoids repeatedly
cancelling a task already handling cancellation. Current recovery evidence is
included in the prior 175-case report above; the current candidate adds the EVO gate.

The execution catalog publishes dynamic readiness. Unavailable Operations are
rejected before confirmation or Job creation, and Provider references, modes
and artifact bytes are preflighted before the user authorizes side effects.
Model discovery still refreshes the upstream inventory every five minutes by
default. Hidden options receive no inference probes. For confirmed unsupported
models and missing routes, periodic inference probes stop by default
(`SANDBOX_HARNESS_MODEL_PROBE_UNSUPPORTED_RETRY_SECONDS=0`). A changed route
or credential, or a model leaving and later re-entering the discovered
inventory, triggers a fresh check. Set a positive interval in seconds if the
upstream restores routes in place. Access denials retain hourly checks.
Transient 429, 5xx and network failures alone do not disable a model.

`image.segment` and `audio.transcribe` run as controlled host Operations inside
bwrap rather than a general Sandbox Harness. Their complete environments,
models and import trees are frozen in a project-owned manifest-addressed
snapshot, mounted read-only at `/runtime`, and validated on every Worker start.
GPU inventory is probed dynamically and reservations use discovered GPU IDs;
no physical card is fixed in configuration.

The Site Worker is another independent service. A Harness packages a complete
static site with `sandbox-site prepare`; user confirmation creates a durable
deployment Job. The Worker validates and uploads content-addressed files, then
atomically activates an immutable version. Published pages survive Sandbox,
API, Worker and browser restarts and support rollback and downline.

Deployment remains discoverable if a Harness omits the CLI call: after a
successful Turn, Broker detects each exported directory containing
`index.html`, builds the same content-addressed draft and deduplicates it by
bundle digest. This is still only a confirmation draft; no public version is
activated until the user chooses **部署站点**. The HTML Artifact opens as an
interactive owner-scoped preview in a CSP-sandboxed iframe instead of source
text. The Ali deployment publishes versions under
`/sandbox-harness-platform-parallel-ali/sites/<slug>/`, and Workspace
provides the stable link, immutable history, rollback and downline controls.

Seedream supports immutable single/multi-image references through stable public
BOSS URLs. Seedance supports first frame, first/last frame, multimodal reference,
video editing and extension; image/video/audio inputs are registered as Ark
Assets and submitted only after they become `Active`. Project files, BOSS
publication and Ark Asset IDs are cached by content digest and survive Worker
restart without duplicate external submissions.

Tripo v3 supports confirmed text-to-3D, image-to-3D, multiview-to-3D, texture,
decimation and conversion Jobs. The Worker persists the Tripo task ID before
polling, resumes that task after restart and atomically publishes the model and
preview. GLB files open in an interactive Three.js preview; every output remains
available for download and later Harness work.

Direct browser access keeps the existing signed anonymous identity. The FRPC
entry is identified through PROXY Protocol/nginx and requires an account; an
account Cookie resolves to the same stable owner from either entry. Users can
change username/password from the UI, while account creation/reset/disable uses
the `sandbox-harness-user` host CLI.

## Turn Lifecycle

```text
QUEUED → RESTORING → STARTING → RUNNING
RUNNING ↔ AWAITING_USER
RUNNING → DRAINING_INPUTS → RUNNING
RUNNING → CHECKPOINTING → CLEANING → terminal
terminal = WAITING_USER | COMPLETED | FAILED | CANCELLED
```

Only one Turn may run for a Thread. A used sandbox may stay attached to that
same Thread for a short TTL after its workspace checkpoint commits; after
expiry, the sandbox is deleted and its capacity is released.

Turn ownership is a renewable PostgreSQL lease. The Sandbox Runtime consumes Harness stdout in a background task and keeps a sequenced replay journal independently of the Broker HTTP connection. A replacement Broker can reattach the same namespaced Sandbox, replay only missing Runtime events, checkpoint the result and finish cleanup. If the Runtime or Sandbox itself is lost after Harness execution began, the broker reports an interrupted Turn instead of replaying potentially non-idempotent public side effects.

All three native Harnesses publish public assistant output through the same
durable `text_delta` event contract. Codex maps app-server agent-message deltas,
Claude maps stream-json text deltas, and DeepSeek maps committed SDK
`assistant/message` notifications. A terminal full response is retained only as
a fallback snapshot and is suppressed when that input already streamed text;
the deduplication boundary resets for every appended input.

Harnesses can request user decisions with `sandbox-interact`; Codex native user-input and approval requests map to the same durable Interaction protocol. Long commands can be delegated to `sandbox-background`, whose process group, bounded log, cancellation and exit status are supervised by the Runtime and remain part of the Turn result.

Every Turn receives one pinned 34-Skill bundle shared by Codex, Claude and
DeepSeek. It includes diagram, documentation, editable/image-based PowerPoint,
four focused Superpowers workflows, three data-quality/SQL workflows and the
complete pinned `anthropics/skills` collection with declared runtime
dependencies. See [Runtime Skill Bundle](docs/skills.md).

The sandbox-native clients are independently integrity-pinned at Codex CLI
`0.177.4`, Claude Code `2.1.346` and DeepSeek Harness SDK `0.2.3a3`. Every
Profile × Harness image runs its native-client contract probe as UID 10001
before publication; the build no longer copies Codex or Claude from predecessor
source images.

Authenticated users also own a private Skill registry in Core. They can author
or import bounded documents and Python scripts, publish immutable versions,
enable or disable them for future Turns on the same Thread, and delete or restore
them. Disabled Skills remain manageable but cannot bind to new Turns; deleted
Skills leave normal owner lists while frozen versions remain valid for existing
Turns. The same enable, disable and delete actions are available through chat
with an owner-confirmed, generation-fenced request.
They can also ask the global `skill-creator` to create or modify a Skill in an
ordinary conversation. Runtime adapts and audits uploaded Python, publishes a
`.skill.zip`, and the file card saves it as a new immutable version with one
explicit action. The composer can select an exact Skill as the next Turn's edit
context without exposing the rest of the owner's library.
Each Turn freezes exact owner-scoped versions. Runtime installs them under a
separate `user--…` overlay, verifies SHA-256 before `sandbox-skill use/run`, and
never lets private content shadow the signed system bundle or expand network,
Provider, credential or dependency authority. Unchanged manifests on a retained
sandbox are cache hits and perform no object read or transfer. See
[Private user Skills](docs/development/private-user-skills.md).

## Workspace

```text
/workspace/project   persistent user workspace
/workspace/inbox     current message and attachments
/workspace/outputs   exported artifacts
/workspace/state     native Harness and Provider state
/workspace/tmp       disposable Turn data
/run/harness         ephemeral token and runtime configuration
```

Runtime UID/GID remain fixed at `10001`; the passwd username is configurable at
image build time with `SANDBOX_HARNESS_SANDBOX_USERNAME` and defaults to
`updream`. Changing the display name does not change checkpoint ownership.

Uploaded Turn attachments are versioned as managed project assets and exported outputs are versioned as managed project artifacts. Their immutable objects remain in object storage and are exposed under `/workspace/project/assets` and `/workspace/project/artifacts` after every checkpoint restore. They therefore survive a new Sandbox or a different Worker without retaining historical `inbox` or `outputs` directories.

Each Turn freezes an immutable ProjectFile snapshot before materialization. A
replacement uploaded while that Turn runs is available to the next Turn but
cannot change the current execution's inputs. Object size and SHA-256 are
verified before every transfer. `/workspace/outputs` carries a hidden
Turn batch identity; the Broker rejects stale output from another Turn.
Materializing a managed project file larger than 4 MiB uses bounded chunks.
Transient failures retry the same chunk; complete size and SHA-256 verification
precedes atomic publication. A newer write or managed-file reset fences an
unfinished upload, and replaying a commit receipt never republishes old bytes.
Smaller uploads retain the single-request protocol and their own temporary file.
Providers that declare `SandboxCapabilities.lazy_project_files_fuse` mount the
frozen manifest read-only through ProjectFS. Directory listing and `stat` do not
download bytes; first open fetches the complete immutable file through the
Turn-scoped Gateway, verifies size/SHA-256 and stores it in the bounded
`/workspace/tmp/projectfs-cache`. Seek and mmap then use that local copy. A
retained sandbox reuses matching cache objects. `sandbox-file checkout` creates
an editable copy under `project/work/checkouts`; subsequent opens through the
original managed path transparently read that work copy for the current Turn,
while writes to the mounted path remain `EROFS`.

`sandbox-file publish` freezes an ordered checkout version. Broker verifies and
stores the bytes in CAS, commits the Runtime-generated `publish_id` idempotently
under the active Turn lease, then sends the exact SHA-256 ACK that permits
staging/checkout cleanup. A lost ACK repeats collection without creating a
duplicate database version. Unacknowledged versions are checkpointed and are
collected before the next Turn freezes its manifest. Successful Turn sealing
also stages the latest changed checkout, so an edited but not explicitly
published work copy is not silently lost.

Providers without the FUSE capability retain eager synchronization. Independent Project Files stream from object storage with configurable bounded
file-level concurrency (`SANDBOX_HARNESS_RUNTIME_PROJECT_FILE_CONCURRENCY`,
default 2); one batch never exceeds the Runtime's four active uploads or 2 GiB
aggregate staging budget.

ProjectFS cache misses use configurable parallel HTTP Range requests. The
default is four concurrent requests globally across all files, with an 8 MiB
target block and at most 16 ranges per file. One shared Runtime executor prevents
simultaneous opens from multiplying that limit. Runtime writes only to a private temporary sparse file, then
verifies the complete frozen size and SHA-256 before atomic cache visibility.
The Runtime journal emits one content-free “按需加载项目文件” step with bounded
byte/chunk progress or an immediate cache-hit receipt, so both the transcript
and execution graph distinguish file hydration from model work. Completed
progress tasks are removed; cache hits still recompute SHA-256 because the
same-UID Harness cannot be trusted not to alter cache bytes.
On an attached eager sandbox, Runtime hashes the complete managed manifest and applies
an exact per-path diff: unchanged files are reused without BOSS reads or Runtime
uploads, modified paths are atomically replaced, new paths are added and stale
paths are deleted individually. Full reset is reserved for a fresh sandbox or
an unsafe/truncated manifest.
Historical PF03 eager evidence measured a retained unchanged four-file snapshot at 104.3 ms
with zero object reads/uploads versus 697.6 ms for its initial full materialization;
one later Turn independently reused two paths, updated one, added one and deleted
one without reset-all.
ProjectFS is controlled by `SANDBOX_HARNESS_RUNTIME_PROJECTFS_ENABLED`,
`..._CACHE_MAX_BYTES`, `..._FETCH_TIMEOUT_SECONDS`,
`..._MOUNT_TIMEOUT_SECONDS` and `..._EAGER_FALLBACK_ENABLED`. Fallback is used
only for a structured failure that explicitly permits it; manifest, identity or
authorization failures remain fail-closed.

Harnesses declare new file lifetime with `sandbox-file`: temporary intermediates
are allocated below `/workspace/tmp`, editable sources below `project/work`, and
deliveries below `/workspace/outputs`. `deliver --cleanup-source` records intent;
the work source is removed only after Host persists the Artifact/Project File and
returns matching source/output SHA-256 receipts, before the final checkpoint.
Signed Runtime CLIs remain discoverable inside native Harness command shells.
Codex disables login-profile PATH replacement, explicitly carries the managed
CLI path and short-lived capability-file path, and filters raw token/secret
variables from `commandExecution`.
During cold start the browser reports the actual durable preparation boundary:
sandbox allocation, Runtime configuration, checkpoint restore (with bytes),
Project File verification/reuse/add/update/delete (completed/total files and
bytes), input preparation or Harness start.
When a newer Turn is queued behind the Thread's active Turn, the browser says
`等待前一轮完成`; `排队中` is reserved for ordinary scheduling before a Turn is
claimed. Environment restoration remains a separate factual stage.
Additional inputs drained inside one Turn may create another native execution,
but keep the same output batch; only the next Turn clears prior delivery
staging.

The Workspace panel supports direct project uploads, rename, deletion, version
history, text-version comparison and restore-as-new-version. Deletion creates an
auditable tombstone; each Turn resets managed directories before materializing
its frozen snapshot, so stale files cannot survive in an attached Sandbox.

The Sandbox workbench adds owner-scoped live overview, files, processes,
metrics, Execd PTY terminal, private port preview and audit history. Inspection
does not expose sandbox provider credentials. Writable terminal and file editing use
an exclusive takeover state; release checkpoints the workspace and revokes its
short-lived network capability before Agent execution is re-enabled.
If terminal work changed `project/assets` or `project/artifacts`, release
requires an explicit choice: discard and rematerialize, preserve the changed
files under `project/work`, or register them as new managed versions.

The browser keeps the selected Thread in `?thread=<id>`, restores it after
refresh, and supports history navigation. A Thread disappears from the browser
when Core commits its deletion. PlatformWorker reconciles and removes its
Sandbox in the background, then finishes deleting the conversation records.
Repeated requests during cleanup reuse the same operation. Deletion checks for
active work and published sites before committing. Images, videos, text files
and interactive HTML sites open in ownership-checked previews, and every file
retains a download action.

The separate task-mode page is served by an independent example B-side service.
That service holds a provisioned app credential, signs the public REST API and
injects the required external-user identity; the browser receives no appkey and
never uses the internal Session task route. It shows same-tier queue
position, bounded public progress, approvals, subtask totals and results, and
includes selectable real case fixtures. Running state is explicit rather than
an indefinite page spinner: the status badge breathes gently, carries a compact
activity spinner, and respects the browser's reduced-motion preference.
Task-mode Turns and Child Harnesses suppress live text and character publication
while retaining durable transcript, activity, artifact and recovery records.
PostgreSQL remains authoritative. Peer TaskProjector processes build one bounded,
owner-scoped current projection in Redis; polling reads that cache with
generation/ETag and returns `202` while a missing projection is rebuilt.

The 2B task API authenticates an application with `appid` plus an HMAC `sign`;
the `appkey` is provisioned out of band and is never sent in a request. Required
`extern_user_id` values map to stable internal owners, keeping every task,
upload, action and artifact tenant-scoped. The API supports idempotent submit,
polling, pause, resume, cancellation, durable terminal cleanup and versioned
responses to pending confirmations. Ali exposes no task SSE or Webhook; B-side
services use adaptive conditional polling against Redis-backed projections. See the
[Internal Task API](docs/internal-task-api.md) for canonical signing, routes,
queue semantics and delivery behavior.

When the latest Turn fails, the conversation shows one dismissible public
failure tip below the top bar. It uses only the sanitized Error Item, never raw
Turn diagnostics. Dismissal is remembered for that Turn; a later failure is
shown independently.

## Development

Configure an isolated local environment and the `.data` cache/temp exports in
[Getting started](docs/development/getting-started.md) before these commands:

```bash
uv sync --extra test --extra runtime-media
.venv/bin/pytest
npm --prefix web run build
.venv/bin/uvicorn sandbox_harness.services.api.app:create_app --factory --reload --port 22766
```

Set `SANDBOX_HARNESS_BACKEND=fake` only for local UI development and tests.
Production supports configured `opensandbox` or `aliyun` backends and never
falls back to a host Harness. Use the isolated setup and cache environment in
[Getting started](docs/development/getting-started.md).

Authenticated users may receive an optional per-user persistent workspace.
The common contract freezes a generic mount identity into a new Primary
Sandbox only when the selected backend is listed by policy. The Ali adapter
provisions AgenticSpace, Access Point and Volume asynchronously and mounts it at
`/mnt/updream`; OpenSandbox and other unlisted providers continue on the same
authoritative CAS checkpoint path with zero storage RPCs. See
[AgenticFS persistent workspace](docs/development/agenticfs-persistent-workspace.md).

Before changing code, read [AGENTS.md](AGENTS.md) and use the
[development guide index](docs/development/README.md) to load the rules for the
affected lifecycle, Gateway, Runtime, image, Skill, API or deployment boundary.

See [architecture.md](docs/architecture.md), [client API](docs/api.md), [data model](docs/data-model.md), [product interface](docs/product-interface.md), [gateway.md](docs/gateway.md), [Runtime Skill Bundle](docs/skills.md) and [deployment.md](docs/deployment.md).

The latest completed deployment, cross-database, recovery and case evidence is
consolidated in the
[235-case Ali report](docs/test-evidence/ali-projectfs-range-235-case-report.md).

Local GPU allocation is centralized in the loopback `gpu-scheduler` service.
It discovers eight devices by UUID and owns exclusive, renewable reservations
in the independent GPU database. ControlledWorker and image-inference no longer
select cards independently; the old `.media-gpu-leases` lock directory is not
used. Current engines remain on-demand SAM3 PyTorch and Qwen-Image-Layered
ComfyUI/PyTorch processes. vLLM-Omni is an equal engine-adapter target at the
Scheduler boundary, but its warm/sleep lifecycle is not deployed: the first
vLLM-Omni release covering both current models requires the CUDA 13 release
line, while this host has an NVIDIA 550 driver exposing CUDA 12.4.

## Runtime Toolchain

Runtime images have Bootstrap, Common, dependency Profile and native Harness
layers. `primary-full-cpu` contains the complete media, browser, data and Office
toolchain; `general-cpu`, `media-cpu`, `office`, `web-browser` and `data-analysis`
contain their declared subsets. A tool present in the complete profile is not
promised by every smaller profile. The signed catalog and each profile's
Dockerfile and requirements file define its dependencies.

Signed Runtime CLIs required by a profile also need image entrypoints so login
shells can find them after resetting `PATH`. These entrypoints dispatch to the
active signed Code Bundle; they do not duplicate CLI source in the image.
Image releases must verify commands/imports as a non-root user and validate a
representative output. The older foundation `toolchain.lock.json` describes
that foundation, not every current smaller profile. Deployed profile/Harness
images are pinned by registry digest.

Runtime Python and CLI ship as a signed Code Bundle; instructions and Skills
ship as a signed Content Bundle. A minimal image-resident Bootstrap verifies,
activates and supervises the Runtime child. A Turn freezes image and both
Bundle digests, while dependency, Bootstrap and native Harness changes still
use immutable image releases.

## Public Network Policy

Sandboxes have no direct public route. The Runtime injects a short-lived Turn capability into standard `HTTP_PROXY` and `HTTPS_PROXY` variables, so libraries such as Requests use the authenticated Gateway automatically. `sandbox-browser-screenshot URL OUTPUT` uses the same Gateway for the page, redirects and subresources; raw Chromium cannot bypass it.

The Gateway permits only public addresses on ports 80 and 443, rejects private, loopback, link-local, reserved and cloud-metadata addresses, and applies configurable destination rules after DNS resolution:

```dotenv
SANDBOX_HARNESS_PUBLIC_PROXY_ALLOWLIST='["bilibili.com","*.bilibili.com"]'
SANDBOX_HARNESS_PUBLIC_PROXY_DENYLIST='[]'
```

Rules may be exact domains, wildcard subdomains, individual IPs or CIDRs. The
allowlist restricts anonymous Turns. Turn submissions from any authenticated
account may reach every otherwise-valid public HTTP/S destination; the
denylist, private-address rejection, 80/443 port limit, request budget and
capability revocation still apply. curl, Requests, Chromium and Playwright use
the same authenticated proxy. Gateway validates every DNS answer before any
connection starts, then interleaves the validated IPv6/IPv4 candidates at
250 ms intervals within one bounded connect timeout. A failed address family
therefore does not discard another safe DNS answer. Telemetry records only
candidate/attempt counts, address families and numeric socket errno, never the
destination name or address. See [gateway.md](docs/gateway.md) for the complete
contract.

Runtime boundary handling: execution creation and stdin submission are serialized. An input ID is bound to its original body; a replay returns the existing execution and conflicting content is rejected before attachment metadata changes. Streaming Harnesses must acknowledge their pending inputs: EOF alone is not success. Protocol failures and cancellation quiesce the Harness process group and supervised background jobs before publishing a terminal result; jobs ignoring SIGTERM are killed after a bounded grace period.

User-facing development servers use `sandbox-preview`, which starts a declared
service, requires a `0.0.0.0`/`::` listener and waits for an HTTP 2xx/3xx
readiness response. The browser creates the usable URL through an owner-scoped
port grant and exposes an out-of-band stop control. Raw localhost/provider URLs
are never presented as user links. If an ordinary background task is still
listening when the Harness finishes, Runtime terminates it immediately with
`background_service_misclassified` instead of blocking the Turn until timeout.

Codex `thread/resume` rejection is reported as `native_session_unavailable` with
explicit non-replay guidance. Runtime preserves a stable Runner error when the
process exits without a completion receipt instead of replacing it with the
less specific `harness_result_missing`; raw RPC detail remains internal.

Stop requests are persisted on the Turn. The lease owner observes them through its heartbeat, and a replacement Broker honors them without replaying the Harness. Stop and final completion are serialized in the database; a stop accepted before completion prevents a later success from overriding it. The UI displays “正在停止” and disables further input while cleanup finishes. Targeted regression cases are in `tests/test_runtime_boundaries.py` and `tests/test_cancel_boundaries.py`.

Native interaction IDs exposed outside the sandbox are namespaced by execution; late answers cannot reach a later Harness process that reused the same native ID. Ending an execution also releases unanswered helper requests. Model discovery retains the last inventory if the upstream listing endpoint fails and still probes explicitly configured model routes. Redis connection and command stalls are bounded, so event persistence can fall back to database replay instead of waiting indefinitely.

During active model output, the main transcript keeps Turn-scoped cumulative
received-response and public-text character counters visible across tool calls
and later response segments. Primary, Child and Reviewer model-round details
receive the same content-free live counts through Redis and animate between
observed totals; no reasoning or tool-argument content leaves Gateway. The configured five-second
database batch remains the restart/reconnect baseline and is not increased for UI
smoothness. Public transcript text is delivered in ordered, coalesced live
envelopes and each envelope is rendered atomically; the browser currently
interpolates the counters, not the message body characters.

The sidebar green dot means a completed Turn has not been viewed. Once the completed transcript is loaded in the focused, visible conversation, the client acknowledges that exact Turn through `POST /api/threads/{thread_id}/read`. The owner-scoped acknowledgement is stored on the Thread, survives reloads, and cannot pre-read a running Turn or acknowledge a newer completion through a stale request. Running Turns retain their spinner.

Structured lifecycle logs, OpenTelemetry traces and bounded metrics cover API, Broker, workers, Sandbox allocation, Gateway, provider HTTP, storage and Runtime. This repository's K8s application services write structured JSON to stdout and use the company-injected OTLP endpoint; local JSONL remains optional and configurable beneath `.data`. SRE owns the log agent, Collector, disk delivery queue, storage, dashboards and alerts. Durable Domain Envelopes and continuations retain Span Links across restart and delayed delivery. Harness stdout remains the user/business protocol, while separately drained stderr emits one credential-redacted tail record per execution (1 KiB by default, configurable to zero or at most 1 MiB). External Sandbox Runtime signals use the scope-checked Gateway because the SRE-managed cluster agent cannot collect them directly; Gateway validates Runtime Metrics and replaces Sandbox authorization with SRE-provided OTLP credentials. Use `.venv/bin/sandbox-harness-logs --turn TURN_ID` to assemble a timeline. See [logging, IDs, stderr limits, retention, export configuration and troubleshooting](docs/observability.md).

Disposable staging and telemetry directories are revalidated at each write and
may be recreated only below the configured data root. The supplemental `AS01`
real gate deletes Child and Controlled artifact staging roots while Workers are
running and verifies successful collection without duplicate external work.
