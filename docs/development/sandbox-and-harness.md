# Sandbox and Harness Development

## Applies to

Read this for Runtime APIs, native protocol adapters, images, workspace,
background jobs, interactions, attachments or outputs.

For a new sandbox infrastructure backend, start with
[Adding a Sandbox Provider](add-sandbox-provider.md), which covers registration,
capability gates, release identity, networking and real lifecycle acceptance.

## Runtime contract

The host starts `sandbox-harness-runtime` in an immutable image digest. Runtime
owns the Harness subprocess and its stdout reader independently of the Broker's
stream connection. It journals normalized events, assigns monotonically
increasing sequence numbers and retains the terminal result for reattachment.

The Runtime HTTP API in `sandbox_runtime/app.py` is the host/data-plane
contract. Host calls go through `RuntimeClient`; do not make Broker code depend
on a native Harness protocol.

Each Turn freezes a content-addressed Runtime Code Bundle and Content Bundle.
The image starts only `sandbox_bootstrap` on port 8080. Before configuration,
the host injects the Turn's Code Bundle; Bootstrap verifies its Ed25519
signature, archive digest, Python ABI, dependency lock, allowed module paths and
every file hash, then starts the Runtime child on loopback port 18080 and streams
HTTP through to it. The Content Bundle is then injected through Runtime and
provides instructions and Skills. Both are excluded from checkpoints and
reapplied by digest after sandbox creation or restore.

Idempotent Runtime preparation requests use bounded configurable retry:
`runtime_request_retry_attempts` is the total attempt count, with exponential
delay controlled by `runtime_request_retry_initial_delay_seconds`,
`runtime_request_retry_backoff_multiplier` and
`runtime_request_retry_max_delay_seconds`. The defaults are six total attempts
with 1, 2, 4, 8 and 10 second waits. Checkpoint and object uploads reopen the immutable
content for every attempt. Harness execution, Provider creation and other
unknown-side-effect submissions never use this retry path; they retain their
durable reconciliation contracts.

A Bootstrap `runtime_child_start_timeout` response during Code Bundle activation
is also retried through this bounded path: the request carries the same signed
content digest and only waits for that child to become healthy. Other conflict
responses are deterministic failures and must not be retried.

Bootstrap refuses a Code Bundle switch while the child reports an active
execution. It supervises unexpected child exit and restarts the same digest.
Only signed `sandbox_runtime`, its required shared modules and declared CLI
packages are accepted; arbitrary package paths, links and special files are
rejected.

Native Harness command environments are a separate boundary from Runtime's
parent `os.environ`. Codex must disable login-profile PATH replacement and
explicitly set the signed CLI path plus the short-lived capability-token file
path in `shell_environment_policy`; raw token values remain filtered. Completion
requires a real `commandExecution` lookup and CLI call. Inspecting the Runtime
process PATH alone is not evidence that native tools can execute.

Provider create reconciliation identifies infrastructure by namespace,
allocation ID, compatibility key and provider reference. The Host then rebuilds
the complete Sandbox handle from its durable immutable creation intent; a
Provider recovery placeholder must never replace the frozen release revision.

Sandbox lifetime settings use the shared values as defaults and optional
`aliyun_` or `opensandbox_` overrides resolved by `sandbox_duration` in
`common/configuration/config.py`. The four fields are
`sandbox_timeout_seconds` (provider allocation and Runtime deadline),
`session_keepalive_seconds` (successful same-Thread retention),
`sandbox_control_ttl_seconds` (user-control idle lease) and
`sandbox_port_grant_ttl_seconds` (preview authorization expiry). All API,
PlatformWorker, JobWorker and provider factories resolve from the active
SandboxBackend provider. Changing a duration affects new leases and
allocations after the affected service reloads; existing persisted deadlines
remain authoritative.

The current Ali deployment overrides `aliyun_session_keepalive_seconds` to 120
seconds. This changes only idle same-Thread retention after a successful Turn;
it does not shorten active work or the provider allocation TTL.

Provider TTL checks use `sandbox_renew_interval_seconds` and
`sandbox_renew_before_expiry_seconds`, with optional `aliyun_` and
`opensandbox_` overrides. Omitted values derive from the selected provider TTL:
the interval is at most 300 seconds and one quarter of TTL, and the threshold
is half of TTL. Startup requires `0 < interval < threshold < TTL` for every
configured provider. Primary Turns and Child/Reviewer Jobs check while their
execution lease is held. An idle retained sandbox is not renewed in the
background; its retention deadline is capped by its known provider expiry with
a safety margin. Rebinding checks the remaining TTL after durable ownership is
claimed and renews only when it is at or below the configured threshold.

`sandbox_expiry_safety_seconds` is provider-overridable and defaults to 300.
Startup requires `renew_interval <= safety < renew_before < provider TTL`.
Session keepalive, Sandbox control TTL and port-grant TTL must each end before
`provider TTL - safety`; port grants may not outlive control, terminal tickets
may not reach the control deadline, and cleanup retry must remain below safety.
Turn heartbeat/lease, Job node heartbeat/lease and Allocation
lease/recovery/provision TTL are also strictly ordered. Takeover and control
heartbeat compare against the Sandbox's real remaining TTL and renew first when
`control TTL + safety` would not fit. An expired control whose provider object
is authoritatively absent records checkpoint unavailability and converges
ownership; temporary lookup uncertainty remains retryable.

## Workspace ownership

```text
/workspace/project   checkpointed user work
/workspace/state     checkpointed native Harness state
/workspace/inbox     current input only
/workspace/outputs   current Turn publication only
/workspace/tmp       disposable
/run/harness         capability and Runtime configuration, never checkpointed
```

`PERSISTENT` in Runtime code is exactly `project` and `state`. Managed assets
and artifacts are restored from the host manifest. Outputs reset at a new
execution. Paths must pass `safe_relative`; symlinks, devices and unsafe archive
members must not become artifacts or checkpoint entries.

Harness file lifetime is semantic, not a hand-authored absolute-path policy.
Use `sandbox-file allocate` for temporary, editable or delivery paths. Use
`sandbox-file deliver --cleanup-source` only when a completed work source is no
longer needed for editing. Runtime copies atomically to the current output batch
and defers deletion until Host returns the digest-bound durable publication
receipt; cleanup precedes the final checkpoint.

On a backend that truthfully declares `lazy_project_files_fuse`, managed assets
and artifacts are a read-only frozen FUSE view. Harnesses must call
`sandbox-file checkout` before editing and write only the returned work path.
New opens through the original path see the checkout overlay; existing file
descriptors keep immutable bytes. `sandbox-file publish` stages an ordered
version and never means “database committed” until Host returns the exact
digest ACK. Providers without this capability receive the same frozen snapshot
through eager synchronization; Harness instructions do not branch by vendor.

On a cache miss, Runtime hydrates the complete frozen object through bounded
parallel Gateway Range requests. `runtime_projectfs_fetch_concurrency` controls
global Runtime parallelism across all concurrently opened files, and
`runtime_projectfs_fetch_chunk_bytes` is the target block size;
Runtime increases blocks when needed to cap each file at 16 requests. Bytes are
written to private staging, verified against the full frozen SHA-256 and only
then atomically exposed in cache. The Runtime event journal emits a single
content-free activity identity per file with byte/chunk progress; a cache hit is
an immediate completed activity. Completed publisher tasks are removed and any
pending publishers drain before a new manifest is configured. Reporting failure
never fails the read. Cache hits still hash the complete file because the
same-UID Harness is not a trusted cache writer.

Reproducible verification scripts, decoded buffers, debug renders, comparison
outputs and diagnostic files are temporary by default and must use the path
returned by `sandbox-file allocate --role temporary`. They do not enter the
checkpoint. Use `editable` only for source or non-reproducible state needed by a
later Turn. File type does not decide lifetime: a script may be temporary, while
an editable media project may be durable.

One Turn may contain several native executions when queued inputs drain at safe
points. They share one output batch: Runtime preserves existing outputs and
cleanup intents while the Turn ID is unchanged. Only a new Turn batch resets
the delivery directory.

For a pending local CLI question, a completed native call may still have
an unanswered interaction. [Runtime](../../src/sandbox_runtime/app.py)
checks verified resume support, native Thread identity and pending input IDs
before `resume_after_cli`. Resume with the answered interaction only. Never
replay the original request. Check response, cancellation, timeout and
unverified resume against [Runtime boundaries](../../tests/test_runtime_boundaries.py).
Keep this path separate from a terminal Turn waiting for a later user message.

## Native Harness implementations

- Codex CLI `0.177.4` uses `codex_runner.py` and app-server control messages. It supports
  native steering and interactions. A steer can end the current model response early.
  Preserve every emitted fragment. An assistant item transition does not prove the
  preceding answer was semantically complete.
- Claude Code `2.1.346` uses CLI stream-json input/output and resumes with its native session
  identifier. Send a unique UUID on each stdin message. Associate only matching
  `isReplay` receipts with the next result, including several receipts for one
  result. A write to stdin alone cannot establish consumption. Keep waiting when
  a result covers an earlier batch but later messages are still pending. Never
  persist the replayed user content. Verify against
  [the process-level regressions](../../tests/test_runtime_boundaries.py).
- DeepSeek Harness SDK `0.2.3a3` uses `deepseek_runner.py` and a persistent SDK Session, accepting
  appended input at its controlled boundary. SDK `assistant/message` events are
  normalized as public text while the Run is active; the SDK
  `final_response` is a fallback snapshot for a Run that emitted no public
  assistant event.

Context history belongs to the selected native Harness and remains below
`/workspace/state` in the checkpoint. Codex app-server owns automatic and
standalone Responses compaction. Claude Code owns micro-compaction, automatic
compaction and transcript resume; its token-count request is a native auxiliary
call. DeepSeek Harness owns `compaction-basic`, image offload, tool-result
pruning and JSONL Session state. DeepSeek receives full instructions on its first input and the signed security
policy again on subsequent inputs, including resumed sessions. Each execution's
initial input uses the compact operational reminder for the three known Harnesses
with reviewed bundles. Custom commands and unrecognized bundle revisions retain
full guidance. DeepSeek repeats signed security plus a short resume contract on
each later input, including after history reduction. Its SDK owns mid-call
compaction and provides no separate system prompt field. Codex and Claude receive
native role instructions on fresh and resumed sessions.
For reviewed instruction and guidance pairs, their first user frame carries
short operational reminders from signed Runtime code. Unknown bundle revisions
retain full guidance. Capability and Skill changes remain outside the static
native instruction prefix. Verify prefix stability and lossless CLI schemas
with tests/test_engineering_standards.py and tests/test_gateway_input_estimate.py.

Runtime Skill directories and uploaded files are filesystem capabilities, not
text repeated by the host in every prompt. Each Harness decides when to read a
Skill or image. The Gateway supplies authenticated protocol access and durable
token accounting, but never summarizes or reconstructs native history.

A frozen Child Harness receives catalog access through its signed Job grant.
The normal route, revocation, quota, generation, descriptor and parameter checks
still apply. Its catalog response contains only the descriptor identity and the
Skills, Operations, Capabilities and input Artifact IDs present in that grant;
it never exposes Child profiles or unrelated media models. Reviewer Harnesses
remain read-only and do not gain Child catalog access.

Reviewed Child artifacts are fetched only with a Turn-scope capability. The
Gateway resolves the artifact through its owning Thread and reviewed state,
streams no object-store reference, and returns authoritative length and SHA-256
headers. The Runtime CLI writes a sibling temporary file, verifies both values,
then atomically replaces the requested destination.

`adapters.command` constructs commands and per-Harness environment. `normalize`
maps native output to the shared Runtime event contract. Unknown plain output is
public text/tool output; protocol changes must be tested with representative
native frames.

Text snapshot deduplication is per input rather than per Runtime process. This
matters for native appended input: text observed for one input must not suppress
the fallback response for a later input. Keep native message IDs in
`Execution.protocol_state` when a Harness can repeat or extend the same
snapshot.

## Process and input rules

- Execution creation and input submission are serialized.
- An input ID is bound to a body fingerprint. Exact replay is idempotent;
  conflicting reuse is rejected.
- EOF is not success for streaming Harnesses; pending inputs require explicit
  completion evidence.
- Cancellation stops the Harness process group and supervised background jobs.
- Commands run synchronously unless same-Sandbox concurrency has a concrete
  benefit. `sandbox-background start` always has a deadline and is consumed by
  one `sandbox-background wait`; an observation timeout does not cancel it.
- Temporary preview servers use `sandbox-preview start --port PORT` and finish
  through `sandbox-preview stop JOB_ID`. The CLI declares the service, verifies
  a public listener and HTTP readiness, and exposes only a port identity. Host
  creates the owner-scoped browser URL. Runtime persists the stop
  intent and requires a supervisor-confirmed exit before treating `stopped` as
  resolved. An unexpected exit, timeout or ordinary cancellation remains a
  background failure and fails the Turn unless explicitly replaced.
- A task that is still listening on a port when Harness execution ends is a
  deterministic declaration error. Runtime terminates it and returns
  `background_service_misclassified`; it never waits for the task deadline.
- Sandbox-local background work remains bound to the active execution and is
  terminalized as interrupted on Runtime/Sandbox recovery. Anything crossing a
  Turn, Runtime, Sandbox or machine uses the host Durable Job and Continuation
  plane; external Providers use their registered durable workers.
- User decisions use `sandbox-interact` and remain bound to the active execution.
- A completed or waiting outcome is not published until checkpoint succeeds.

Runtime diagnostic fallback collection is incremental per Sandbox and Runtime
instance. The Broker retains at most 512 cursor/counter states, resets and
re-reads from zero when an instance changes, advances across a rotated retained
window, and reports counter deltas rather than cumulative lifetime warnings.

Public proxy connection establishment has a bounded 10-second default timeout.
Refusal, unreachable and timeout failures raised by the bounded connect helper
are warning-level `public_proxy.unreachable` events with only failure stage,
exception type and address family. Relay failures and unexpected exceptions
remain error-level; neither class logs the destination host or address.

## Image rules

OpenSandbox creation rejects mutable image references; deployment uses
`@sha256:` digests. `foundation.Dockerfile` owns OS/browser tools,
`base.Dockerfile` owns Runtime and common media dependencies, and Harness
Dockerfiles add native clients. `toolchain.lock.json` and probe scripts make the
foundation contract executable.

Python/media dependencies are installed from `runtime/requirements-runtime.txt`.
Runtime Python and CLI changes publish a signed Code Bundle; Skills and
instructions publish a signed Content Bundle. Neither requires an image build.

Codex and Claude packages are installed from the configured domestic npm
registry only after their official npm integrity values match the source-pinned
values. DeepSeek's SDK and native runtime wheels are both SHA-256 checked before
offline wheel installation. `runtime/harness_client_probe.py` runs as UID 10001
inside every final Profile × Harness image before registry push. Superseded OCI
images and Ali templates remain immutable rollback/dependent-project assets and
are deleted only after explicit operator authorization.
After provider templates are ready, pass their complete immutable release
overlay to `runtime/build_profile_catalog.py --provider-overlay`. The builder
rejects incomplete profile/harness matrices and signs one catalog containing
both OCI and provider-template identities.
Publish Provider templates through the provider-neutral
`runtime/publish_provider_releases.py` entry point. Provider-specific registry,
network, build and polling behavior belongs to the adapter registered under
`deploy/providers/<provider>/publisher.py`. The Ali adapter unconditionally enables
`buildConfig.installStorageClients`; a real AgenticFS mount/read/write/delete
canary must pass before selecting its generated overlay.
ProjectFS additionally requires the image-owned `fusepy`, `libfuse2` and
`fusermount3` contract. Every final Profile × Harness image runs the non-root
import probe, and an executing Provider adapter must return a successful real
mount/read/unmount receipt before the top-level publisher emits its overlay.
Native Debian packages use the pinned domestic USTC mirror; Python, Node and
Playwright continue to use their configured domestic mirrors and project-local
caches.
When reusing an attached or retained sandbox, retry a transient lookup failure
twice on the same handle (5, 10 and 15 s attempts within the allocation deadline).
A timeout never proves absence or authorizes a replacement. Never retry a
create, bind or Harness input as part of this read retry.

During `DELETE_PENDING` and `ABSENT`, accept and persist otherwise valid
Turns under the normal idempotency and FIFO rules. The queue head reports
`cleanup` and followers report `previous_turn`. Admission skips this Thread
until cleanup confirms `RELEASED`. The periodic Worker scan resumes admission
even without a new notification. Cancellation remains available. A failed
prior Turn is never replayed by this mechanism.

Native dependencies, helper executables, Harness clients, system packages,
Bootstrap or either Bundle verification protocol still require an image build.

Use the [Skill and Runtime Image Lifecycle](skill-and-image-lifecycle.md) when
a Skill crosses these boundaries. The Skill must be present in the Content
Bundle and its commands/imports must be proven in the selected final image;
there is no implicit dependency installation or silent image fallback.

Use [image dependency guidance](add-image-dependency.md) for package changes and
[Agent Skill guidance](add-agent-skill.md) for reusable Harness instructions or
assets. A dependency being present does not make a Skill discoverable, and a
Skill copied into one checkpoint is not an image-level capability.

## Required checks

- Adapter/native frames: `test_adapters.py`, `test_codex_runner.py`,
  `test_deepseek_runner.py`.
- Runtime concurrency and input boundaries: `test_runtime_boundaries.py`,
  `test_runtime_configuration.py`, `test_runtime_client.py`.
- Images and paths: `test_runtime_image_contract.py`, `test_runtime_paths.py`.
- Namespace/reconciliation: `test_sandbox_namespace.py`.
- A real OpenSandbox case for image, process, checkpoint, networking or native
  event-normalization changes. For assistant streaming, assert a durable
  `text_delta` in Turn history rather than relying only on the final UI text.

## One local correction for missing child outputs

A fresh child-harness with frozen file outputs, no public origins and no
delegated Operation or Provider grants can receive one local output check.
The Worker supplies the contracts at initialization. Runtime checks regular
file paths, a bounded manifest, count, order, size and MIME extension hints
before closing the live native input stream. A deterministic mismatch allows
one correction on that same stream. Never resend the objective or create a
new execution. Keep the correction ID separate from caller input IDs. Skip
failed, cancelled, interactive or background executions and ambiguous staged
emissions. Pending project-output promotion defers to existing finalization.

The check is advisory. It cannot publish, authorize, waive review or replace
Host file identity, MIME sniffing, cardinality and digest verification. A
second mismatch still reaches the Host validation boundary. Check
tests/test_runtime_boundaries.py and tests/test_harness_job.py. For long
internal continuations preserve both ends of clipped inputs, explicit omission
counts and the newest applied correction under the encoded JSON byte limit.

### Skill version context

Runtime keeps the exact per-skill digest map for configuration, installation and restore. For two or more signed system Skill digests, only the native input view substitutes a stable aggregate revision and identifies changed retained Skills by ID. It preserves current, added and revoked IDs, runtime profile changes and the separate private Skill frame. The revision is informational and never authorizes a Skill. Check projection size, ordering, revision changes and authoritative integrity in tests/test_runtime_skills.py.

### Primary Skill discovery

API and PlatformWorker must construct the execution ProfileResolver in
`common/execution/platform_components.py` from the verified profile catalog and
the release's system Skill manifest. The SandboxPool image resolver has a
different role. A Primary Turn passes Harness-compatible system IDs and exact
digests through Runtime configuration. A restored workspace materializes them
after restore. Child grants remain constrained by their selected profile and
private Skills use their separate owner-scoped overlay. Installing instructions
does not grant network access, model spending or Provider operations.

Run `tests/test_primary_skill_catalog.py` without starting the API. Verify that
the selected API, PlatformWorker and JobWorker manifests match the signed
Runtime content before deployment. From the Ali checkout, use
`PYTHONPATH=src:tests .venv/bin/python tests/run_real_primary_skills.py codex`
for a real isolated guest check, repeating for claude and deepseek. This uses
model calls and requires access to the local Core read connection and Runtime
telemetry. Check Skill count, guide read, script execution and result separately.

### Prompt and tool-output gates

The Runtime keeps the signed security block first. New Primary sessions use
a general-purpose role, the shared execution contract and orchestration rules.
The Primary chooses capabilities from the user goal. Examples of domains and
outputs are illustrative. Keep tool-specific recipes in offline guides: jobs
for Child dependencies, operations for remote capabilities, and media, audio
and video for generation and processing. The host does not classify requests.
DeepSeek resumes with a compact role reminder. Task mode appends its
decision protocol. Host JobWorker sets reviewer mode only for the registered
reviewer adapter under child mode. Other Children receive the frozen-output
rules. The Reviewer gets signed security, a read-only role contract and the
frozen review request without general execution or publication reminders.
A mismatched older signed content bundle retains its own instructions.
These prompts are guidance only. Authorization remains in the gateway and
frozen contracts. Keep the DeepSeek security reinjection on every later input.

`sandbox-job guide` lists offline procedures. Read a named topic with
`sandbox-job guide files` or `sandbox-media guide audio`. These are local
commands requiring no model request, token file or network. Use catalog
`--summary --fields id` and `--offset` for discovery. Fetch exact schemas by
ID before submission. Read job and group status with `--summary`, following
`next_offset` for groups. Full authorized results remain available by removing
the option. Summaries do not grant authority to replay an operation.

Before rollout run `bash tests/prompt_release.sh` for size, template,
capability, summary, role and cache-prefix checks. Set PROMPT_PREVIOUS to an
earlier bytes.json to report deltas. From the Ali host run
`bash tests/prompt_release.sh --baseline .data/NAME.json` before switching
and `bash tests/prompt_release.sh --candidate .data/NAME.json` on the
candidate. The live stages create temporary guest Threads and use real model
calls. Stop promotion on a failed gate. Compare the same fresh plain and
catalog lookup requests. Check answers, errors, request counts, total input,
first input, cache reads and first output latency. Single-sample latency and
cache changes are observations, not thresholds. Keep cohort tracking in the
daily efficiency report. Never use the same measurements as proof of long-run
quality or cost. A prompt change requires Code and Content bundle convergence
and a fresh API, Worker and Runtime check.

### Intent and role behavior

System Skills are discoverable by mounted description or the authorized job
catalog. Only private Skills use sandbox-skill list. Allow necessary read-only
input checks before freezing a parallel group. The Harness decides decomposition
and resolves new user messages. The host never classifies them. A failure receipt
can deny retry but cannot confer authority to replay a write.

Run `bash tests/prompt_release.sh --behavior` to exercise four clean guest Turns
per Harness, including scope correction, status and challenge retention. The
candidate gate adds a separate real read-only Reviewer against a saved child
candidate. These two live gates use real model tokens. Unit cases separately
check security reinjection on appended and resumed DeepSeek inputs, unchanged
fallback behavior and failure uncertainty.

### Checkpoint cache policy

Use checkpoint_snapshots.disposable_state for archive creation and both restore
paths. Skip the DeepSeek package cache, Codex temporary plugin tree and stamp,
Codex diagnostic logs database and Claude telemetry. Preserve native history,
session databases and their journals. Old checkpoints shrink on the next
successful publication. Inspect verification_json.area_bytes for growth by
workspace area without collecting filenames or file contents.
