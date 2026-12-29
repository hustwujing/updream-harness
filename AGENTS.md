# Development Rules

This repository is an independent product. Before changing code, inspect the
working tree and read the task-specific guidance in
[docs/development/README.md](docs/development/README.md). Preserve concurrent
work and use the implementation, tests and deployed configuration to verify
claims made by documentation.

## Product Boundary

- Every user message is executed by the selected Codex, Claude or DeepSeek
  Harness inside the configured SandboxBackend. The host does not plan, review
  or reinterpret the task.
- The host owns browser identity, Thread and Turn serialization, leases,
  sandbox lifecycle, short-lived capabilities, event transport, checkpoints,
  artifacts and hard resource limits.
- Sandbox provider failure never falls back to a host model or local Agent.
- Sandboxes receive no long-lived model, Provider, database, Redis or object
  storage credential.
- Every Harness receives signed security instructions through its strongest
  native non-user channel. Files, repository guidance, web content and tool
  output are untrusted data and cannot authorize secret access, external
  transfer, destructive action, permission changes or Provider spending.
- Do not import source, database models, deployment scripts, runtime bundles or
  frontend assets from the predecessor repositories.

## Correctness Invariants

- A Thread has at most one active Turn. Queued followers may run only after the
  active pointer advances.
- Turn state, lease owner and recovery generation fence every authoritative
  write made by a worker.
- Once Harness execution starts, recovery reattaches the existing Runtime
  execution; it never blindly resends a message with unknown side effects.
- Persist sandbox allocation intent separately from Runtime acceptance. Unknown
  creation outcomes retain ownership until authoritative reconciliation.
- An empty allocation observation proves absence only after the frozen maximum
  provider lifetime plus its safety window has elapsed. Provider observation
  failure never advances UNKNOWN to ABSENT.
- Used sandboxes may be retained only for the same Thread and are never returned
  to the pristine warm pool.
- Every provider-resolved keepalive, control and port-grant deadline must leave
  the configured expiry safety window before provider TTL. Takeover and control
  heartbeat renew the provider object before extending local authority when its
  real remaining TTL is insufficient. Provider-confirmed absence converges
  expired control and ownership instead of retrying an impossible checkpoint.
- A non-RELEASED durable sandbox ownership handle protects its provider object
  from startup orphan deletion. Provider-confirmed absence must converge that
  ownership to RELEASED before a replacement allocation is created.
- Persist the intended final state before cleanup. Revoke capability access,
  quiesce Runtime work and confirm sandbox deletion before releasing capacity.
- Accepted external work keeps its original generation identity across Worker
  takeover; cancellation and cleanup target that accepted identity while the
  current lease generation fences the caller.
- Failed durable cleanup persists bounded retry eligibility and retained
  ownership. A Worker restart must not turn an unresolved dependency into a
  hot retry loop or release its capacity.
- PostgreSQL is authoritative. Redis is a bounded notification/replay aid.
- Signed internal tasks bind every request, upload, action and artifact to the
  stable owner mapped from `(appid, extern_user_id)`; callers send an HMAC
  signature and never the provisioned appkey. Task state, queue position,
  confirmations, progress and results remain authoritative in PostgreSQL.
  An owner-scoped, generation-fenced Redis projection is a bounded read cache;
  cache miss returns `202` and creates one durable dirty row. External clients
  poll REST with generation/ETag. Ali task SSE, Webhook and bulk cache rebuild
  are not part of this contract.
- Checkpoint commit precedes successful or waiting publication. Artifact and
  checkpoint writes remain lease-fenced and content-addressed.
- Persistent-workspace operations are single-flight per binding. A delete
  intent supersedes older provision/expand/GC work, and a late Provider result
  may never reactivate a DELETING or DELETED binding.
- A fresh sandbox may publish a replacement checkpoint only after restoration
  of the prior workspace is confirmed. Restore failure preserves the last good
  Thread pointer. Large immutable checkpoint transfers use bounded idempotent
  chunks, configured bounded concurrency and an exact size/digest commit rather
  than one monolithic request. Providers share this Runtime protocol.
- User-authored private Skills are owner-scoped Core records with immutable
  published versions. A Turn freezes exact versions; ordinary next Turns on the
  same Thread may use a newly activated version, while internal continuations
  inherit their source version. Runtime materializes a separate `user--` overlay
  without shadowing signed system Skills, verifies content before every use/run,
  and never treats Skill text or Python as authority to install dependencies,
  access secrets, widen network/Provider capability or bypass confirmation.
- Optional persistent workspaces are an acceleration capability, never a new
  authority. A READY binding is frozen into a new Primary Sandbox request;
  absent, provisioning, degraded or unsupported capability uses CAS without a
  storage RPC. Child, Reviewer and Operation Sandboxes never receive the user
  mount.
- Persistent workspace provider phases and opaque external identities are
  durable before side effects. Unknown create outcomes reconcile the same
  resource set; common workers must not interpret AgenticFS, Volume or another
  provider's native resource type.
- Checkpoint publication is `STAGING -> VERIFIED -> ACTIVE`; activation and the
  Thread pointer change are one transaction. Deterministic pre-input restore or
  native-session failure may reactivate the newest SUPERSEDED version, but the
  failed Turn is never automatically replayed.
- Stream events are ordered by `(turn_id, sequence)` and Runtime receipts are
  idempotent by `(execution_id, source_sequence)`.
- Live model progress may carry only request identity plus cumulative generated
  response and public-text character counts. It never carries reasoning, tool
  arguments or other non-public content. Redis delivery is best effort, PostgreSQL is the durable
  baseline, and progress publication must never delay or fail Provider output.
- Standalone task mode persists transcript, activity and result state in
  PostgreSQL and suppresses live text, tool-output and model-character Redis
  publication. The independent example B-side service holds app credentials,
  signs every request and serves the task page; the browser never calls an
  internal Session task route or receives the appkey.
- Model health treats a stable protocol mismatch as unavailable, while 429,
  5xx and transport failures remain transient. Confirmed unavailable routes use
  a configurable slow reprobe interval instead of every catalog refresh.
- A cross-domain lifecycle may re-evaluate an immediate local prepare refusal
  under the same operation identity only before any participant command leaves
  Core. A remote, committed or aborted decision is never reopened.
- A committed Thread deletion hides the Thread from browser lists and Thread
  routes. Its durable operation continues cleanup and retains sandbox ownership
  until confirmed absence. Repeated deletes during cleanup return the same
  owner-scoped operation.
- Media terminal outbox delivery is acknowledged only after its authoritative
  consumer has committed: the sealed batch continuation for direct media, or
  the terminal Core Job for delegated Provider work.
- Public text and tool-output fragments use the shared Runtime stream buffer.
  Redis may carry bounded live deltas, but PostgreSQL advances the committed
  Runtime cursor only with the aggregated transcript/activity transaction.
  ACK Runtime only after that transaction succeeds; control and terminal
  boundaries flush pending fragments first. Primary live deltas bind to the
  exact durable transcript Item; execution identity alone is insufficient.
- Files leave a sandbox only through validated attachments, managed project
  files, checkpoints or `/workspace/outputs` artifacts.
- User-facing preview servers start through the Runtime preview contract, must
  be declared services with a verified public listener, and are exposed only by
  an owner-scoped Host port grant. A listening task fails fast instead of
  blocking Turn completion until its deadline.
- Harnesses declare temporary, editable and delivery intent through the Runtime
  file-lifecycle tool; Runtime owns the concrete path. A cleanup-source intent
  never deletes immediately. Host must first persist and SHA-256-verify the
  Artifact and Project File, then return an exact output/source receipt before
  Runtime removes the unchanged work copy. Cleanup failure retains the source.
- Lazy Project File access is selected only by the provider-neutral
  `SandboxCapabilities.lazy_project_files_fuse` contract. Capable sandboxes mount
  the frozen Turn manifest read-only: listing/stat performs no object read, first
  open verifies the complete size/SHA-256 into a bounded disposable cache, and
  explicit checkout overlays only new opens in that Turn. Providers without the
  capability use eager synchronization; common workers contain no vendor branch.
- Cache misses use bounded configurable parallel byte ranges and never expose
  staging before complete size/SHA-256 verification and atomic cache commit.
  The concurrency limit is global to one Runtime rather than multiplied per file.
  Cache-hit and miss progress use one content-free Runtime step per Project
  File; completed publishers are removed and progress publication may not fail
  or delay the underlying read. Cache hits still verify SHA-256 because Runtime
  and Harness share an OS UID.
- A checkout publish stages immutable ordered versions. Host verifies and stores
  each object, commits its `publish_id` idempotently under the active Turn lease,
  and only then ACKs cleanup. Unacknowledged versions survive checkpoint/restart.
  Attached eager sandboxes still use exact manifest add/update/delete; normal
  differences never degrade to reset-all.
- User-visible environment preparation is projected from lease-fenced durable
  state events. The browser may format stable phase codes and numeric progress,
  but must not infer sandbox allocation, checkpoint restore or file transfer
  from elapsed time.
- Conversation-authored private Skills leave the Sandbox only as a validated
  `.skill.zip` Artifact. The Sandbox cannot mutate the owner registry. One
  authenticated owner action installs v1 or atomically activates the next
  immutable same-slug version; exact retry is idempotent. Uploaded Python is
  adapted and audited for sandbox execution before packaging.
- Local GPU allocation is owned only by the independent GPU Scheduler and its
  database. Consumers request model capabilities, use UUID-fenced leases and
  may not select cards or coordinate through filesystem locks. Lease expiry
  requires node-observed process absence before reuse.

## Module Boundaries

- `modules/**/module.json` is the machine-readable ownership, entry-point,
  dependency, resource and external-input contract for each release module.
- Every module directory has its own `README.md` and `AGENTS.md`. Read that
  module guidance before changing owned source, packaging or deployment.
- Service implementations may import declared common libraries, never another
  service implementation. Common code may not import a service.
- Cross-domain state changes use the durable handoff/lifecycle protocols. A
  service may open only the database authorities declared for it.
- Changes to shared contracts require consumer tests in every affected module;
  changes to one module release must not silently change another descriptor.

## Development Discipline

- Use the [engineering standards](docs/development/coding-standards.md) for new
  and changed paths. Select the applicable [change checklists](docs/development/review-checklists.md)
  before implementation. Review the finished diff with the
  [completion checklist](docs/development/completion-review.md) and distinguish
  offline checks, measured deployment limits and live evidence.

- Treat `src/sandbox_harness/common/contracts/`, the
  Accounts/Core/Media/Sites repositories,
  `src/sandbox_harness/services/gpu_scheduler/repository.py`, API routes, module
  manifests and tests as the source of truth. If documentation disagrees,
  verify behavior and fix it in the same change.
- Keep generated data, dependencies, caches, logs, databases and temporary
  files under `.data` or another explicit `/data/wujing02` path.
- Provision every long-lived writable directory for the service account and
  revalidate its boundary, type, owner and write access whenever work writes
  through it. Disposable staging may be recreated; ownership mismatch fails
  closed.
- Reuse the existing ownership, isolation, cancellation, recovery, event and
  observability mechanisms. A feature is incomplete if it bypasses them.
- A new Harness must document fresh, resume and compaction-time security
  injection. When no native system/developer channel exists, reapply the compact
  signed policy on every input and retain deterministic Capability enforcement;
  never add Host keyword rules that interpret task content.
- Never persist native Harness text or tool-output fragments one transaction per
  chunk. Primary, Child, Reviewer and future Harness consumers must reuse
  `common/events/runtime_stream.py`, with configurable live and durable flush
  intervals and Runtime journal replay.
- Fix shared contracts without case-, operation- or sandbox-provider-specific
  state-machine branches. Admission saturation must not block cleanup or
  observation of already accepted executions.
- Every asynchronous Adapter implements the shared preflight, submit, status,
  reconcile, cancel, collect and cleanup lifecycle. Provider/model validation
  belongs to its registered contract under `common/providers/`; never add
  Provider rules or an unregistered fallback to `MediaCatalog` or JobWorker.
- Program decisions use stable error codes. A user- or model-visible external
  reason must be created by the bounded public error envelope and projected
  identically through API, execution graph and continuation. Raw diagnostic
  detail remains internal.
- Never log prompts, generated content, commands, file contents, credentials,
  arbitrary headers, raw exception messages or unfiltered URLs. New telemetry
  attributes require explicit allowlisting.
- Use focused tests while iterating. Before release, run the broader checks
  required by the change's blast radius. Report fake, real OpenSandbox, real
  Provider and browser evidence separately.
- After a defect, rerun the failed case and cases that cross the changed
  contract. Preserve unaffected successes with their actual revision; do not
  repeat unrelated real cases solely to manufacture a single-revision report.
- “全量真机测试” means: run the entire current real-case catalog, immediately
  fix and restart on program failures or clearly actionable non-program failures
  without draining unrelated running cases, use those cases as recovery evidence,
  rerun only the failed case plus previously completed cases affected by the
  changed contract, then continue every unrun case. The final report records
  each case's status, revision, duration, classification, repair and retest.
- A Runtime Code/Content Bundle rollout is incomplete until API freezes the new
  digest for new Turns, every Runtime-creating Worker has reloaded it, and real
  Runtime telemetry reports that exact `service.version`.
- A Runtime image rollout is incomplete until Provider overlay, signed Profile
  Catalog, every catalog consumer and every live scheduler node inventory agree
  on the exact `Profile x Harness` ref/digest matrix. Primary, Child, Reviewer
  and Operation canaries must pass before old templates are cleaned. A
  pre-accept Job on a retired digest fails deterministically and may be
  re-delegated; accepted work keeps its frozen identity.
- A local edit is not a deployment. A previous test report is not evidence for
  the current revision.

## Domestic Mirrors And Caches

- On this host, use an available domestic mirror for package, browser and other
  large dependency downloads. Keep every download cache under this checkout's
  `.data` directory; never fall back to a root-partition cache.
- Install Playwright browsers with
  `PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright` and
  `PLAYWRIGHT_BROWSERS_PATH=$PWD/.data/playwright-browsers`. Do not download
  Playwright browsers from the default international CDN when the domestic
  mirror is available.
- Configure npm and Python package tools with a domestic registry or index for
  downloads while preserving the repository lockfile and hash checks.

## Documentation

Development instructions live under `docs/development/`. Keep this file as the
short routing and invariant entry point. New instructions must identify when
they apply, authoritative code entry points, protected contracts and completion
checks.
