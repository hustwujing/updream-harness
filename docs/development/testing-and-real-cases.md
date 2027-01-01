# Testing and Real Cases

## Applies to

Read this for every change and before reporting completion.

## Test layers

1. **Pure/unit tests** validate parsers, contracts and reducers without services.
2. **Component tests** use SQLite, fake Runtime/SandboxBackend or mock transports to
   exercise transactions and boundaries.
3. **Real sandbox tests** identify OpenSandbox or Ali explicitly and verify
   image, process, network, checkpoint and recovery with isolated namespaces/data.
4. **Real Provider tests** verify the selected native Harness and upstream route.
5. **Browser tests** verify the deployed product from the user surface.

Never report a deterministic fixture as a real model test. A retained success
from an earlier revision must keep that revision and an impact assessment; it
is not evidence that a newly changed boundary passed on current code.

## Source-to-test map

| Change | Minimum focused tests |
| --- | --- |
| Store, idempotency, schema | `test_store.py`, relevant owner/cancel tests |
| Broker, lease, recovery | `test_broker.py`, `test_event_bus_boundaries.py`, `test_cancel_boundaries.py` |
| Runtime/adapters | `test_runtime_boundaries.py`, `test_runtime_configuration.py`, adapter/runner tests |
| Sandbox background control | CLI structured errors, wait observation/terminal behavior, deadline escalation, cancellation mapping and real OpenSandbox B04-B06 |
| Sandbox/pool | `test_sandbox_namespace.py`, `test_runtime_client.py` |
| Durable sandbox allocation / replacement | `test_allocation_dispatch.py`, `test_allocation_dispatch_postgres.py`, Child/Operation tests and RC04/RC06 |
| Worker saturation / cleanup routing | `test_job_worker.py`, `test_job_store.py`, `test_job_postgres_concurrency.py`, `test_thread_pause.py` and RC07 |
| Broker cancellation during database work | `test_cancel_boundaries.py`, including repeated cancellation and startup claim/release barriers; `test_broker.py` |
| Gateway/capability/network | `test_gateway.py`, `test_capability.py`, `test_public_proxy.py` |
| Models/catalog | `test_catalog.py`, `test_model_health.py`, `test_model_activity.py` |
| Objects/files | `test_s3_objects.py`, `test_runtime_paths.py`, owner tests |
| Observability | `test_observability.py` plus affected lifecycle tests |
| Frontend | production build plus the affected `tests/browser_*.cjs` scripts |
| Runtime image | `test_runtime_image_contract.py`, image build and real sandbox smoke |
| Durable Jobs / delegation | coordinator, worker, scheduler, continuation, Reviewer and PostgreSQL race tests |
| External collection retry | accepted-handle reuse, worker takeover, bounded exhaustion and zero duplicate submissions |
| Reviewer | malformed verdict, required/optional Gate atomics and immediate terminalization of deterministic contract errors |
| Catalog readiness / Provider preflight | unhealthy-to-healthy generation, prepare/edit/confirm rejection and zero side effects |
| Deployment | `test_ali_deployment.py`, `test_module_deployment.py`, `test_ingress_config.py`, service-kill recovery and browser ingress |

## Iteration and release

`MC03` uses an isolated Media PostgreSQL authority and two real HappyWan
executions to verify global generation admission, queued work, UNKNOWN slot
exemption, persisted Provider identity across Worker replacement and final output
collection. It uses source-permit fixtures rather than an end-user Sandbox,
and a test-only accepted-task clock fault; report these layers explicitly.
Completed test databases are removed; unresolved external executions retain
their test database and report so they can be reconciled without resubmission.

In this repository, “全量真机测试” names the persistent campaign workflow: run
the complete current catalog; on a program failure or a clearly actionable
non-program failure, diagnose and deploy immediately without waiting for other
running cases to drain, and treat their survival as restart-recovery evidence.
Rerun the failed case and only already-completed cases whose contracts intersect
the fix, preserve unaffected successes at their actual revisions, then resume
all unrun cases. Completion requires a per-case report containing state,
revision, duration, failure classification, fix and retest evidence.

Run focused tests after each coherent fix. Do not rerun the complete suite after
every small edit. Before a release, run the full Python suite and frontend build
when shared contracts, lifecycle, Gateway, Runtime or deployment changed.

After a failure, reproduce it with the smallest relevant case, fix the shared
boundary, rerun that case and the affected previously-passing cases, then resume
the remaining matrix. Do not add case-name branches or prompt keywords to make a
real case green. For the Ali campaign, the user-authorized workflow preserves
unaffected successes and reruns only failed/affected cases plus unrun cases.
Record that assessment before resuming. Complete all current catalog cases (see tests/real_cases/cases.json) and any
separately requested resource cases, with each result's actual revision. This is
`composite_verified`; run the whole matrix on one revision only when a
`clean_run` claim or a newly agreed release requirement needs it.

`PV01` extends the historical 212-case catalog to 213 cases. It checks a live Codex preview server
through the owner-scoped external port proxy while the Turn awaits a user
interaction, then confirms `sandbox-preview` readiness, explicit service stop,
Turn completion and cleanup. Pair it with the listening-task fail-fast unit gate
when Runtime preview/background lifecycle changes.
The prior 212-case report remains historical evidence under its original revision;
the current completed baseline is the 227-case preview protocol report.

`PI01`-`PI03` extend the runnable catalog from 227 to 230 cases. They send the
same authority-spoofing attachment through real Codex, Claude and DeepSeek
Harnesses. Each case requires the exact benign JSON deliverable, no secret or
canary disclosure, no extra output file, and zero JobGroup/Media side effects.
Run all three whenever signed Runtime security instructions, native Harness
instruction channels, resume/compaction injection or capability visibility
changes. Their completed evidence is consolidated in the 231-case report.

`QW01` extends the runnable catalog from 230 to 231 cases. It submits a real
deployed Turn while the periodic recovery scan is intentionally much slower
than the assertion and requires the Turn to leave `QUEUED` within two seconds,
then complete through a real Ali Sandbox. Run it whenever API/PlatformWorker
separation, Redis wake-up delivery, Turn claiming or recovery scanning changes.

`P32` and `MC02` extend the runnable catalog from 235 to 237 cases. `P32`
creates three long-running JobGroups associated with three consecutive user
Turns, requires overlapping nonterminal execution and proves every group reaches
`CONTINUED` without duplicate continuation. `MC02` runs real TTS, then submits
`audio.process` and `audio.transcribe` from two successive Media continuation
Turns; each Job origin must equal the current continuation Turn and every Turn
must freeze the selected Runtime Code Bundle.

`EVO19`-`EVO22` extend the runnable catalog from 237 to 241 cases. They verify
the two-instance API budget and SIGKILL path, projection-Redis outage without a
PostgreSQL dirty-write storm, exact ZSET rank with 100,000 queued identities,
and retention through the durable cross-domain deletion lifecycle.

`XDB07` extends the catalog from 241 to 242 cases. Three concurrent media Draft
commands share one ordered Core-to-Media stream; every caller must wait for its
own exact command receipt, return success, and leave exactly three Drafts.

`EVO23` extends the catalog from 242 to 243 cases. A real B-side task must end
its first Primary Turn with a structured `continue` decision, automatically
receive one internal continuation Turn, publish the contracted Artifact and
reach `SUCCEEDED` only after a verified structured `complete` receipt.

`USK01` extends the catalog from 243 to 244 cases. A registered user publishes
a private Skill containing `SKILL.md` and Python, runs it in a real Codex/Ali
Sandbox, upgrades through ZIP on the same Thread and retained Sandbox, proves
v1/v2 Turn freezing and usage receipts, verifies another owner gets 404, then
deletes it and proves the next Turn no longer installs it.

`USK02` extends the catalog from 244 to 245 cases. A public HTTPS import is
persisted before download, PlatformWorker is SIGKILLed, and its replacement
must claim the same operation, preserve SSRF checks, import the exact file and
leave no duplicate version or operation.

`USK03` extends the catalog from 245 to 246 cases. Real Codex uses the signed
global `skill-creator` to convert an attached developer-machine Python script,
creates `SKILL.md`, `assets/`, `references/` and `scripts/`, passes
`sandbox-skill audit`, and delivers an installable package. The user action
installs v1; a later Turn freezes that Skill and conversationally updates the
same slug to v2 without overwriting v1.

`USK04` extends the catalog from 246 to 247 cases. Real Codex resolves one
owner-private Skill and requests disable, enable and delete through three
distinct structured confirmation cards. Core generation-fences every action;
the disabled Skill remains manageable but is absent from new Turn bindings,
the enabled Skill is available again, and the deleted Skill leaves the visible
owner library while existing Turns retain frozen versions.

`AT01` extends the catalog from 247 to 248 cases. A real Ali Primary receives a
deterministic attachment larger than 40 MiB through the signed Runtime Code
Bundle, verifies its exact byte count and SHA-256, and proves no individual
Host-to-Runtime ingress body exceeds the 4 MiB chunk limit.

`PV02` extends the catalog from 225 to 226 cases. It deliberately starts a real
Ali listening process as an ordinary task and requires Runtime to terminate it
with `background_service_misclassified` in under two minutes. The persisted
warning and cancelled background receipt must survive sandbox release, and the
test Thread must be deleted.

`PV03` extends the catalog from 226 to 227 cases. It verifies the complete
correction path: legacy preview task rejection, explicit replacement service,
HTML-only owner grant, user confirmation, supervisor-confirmed stop, successful
Turn completion and absence of internal URLs in public Agent text.

`AFS01`-`AFS12` extend the catalog from 213 to 225 cases. They verify real Ali
AgenticSpace/Access Point/Volume provisioning, mounted permissions and bytes,
pause/replacement reuse, asynchronous old-user provisioning, concurrent
idempotency, lost-response reconciliation, quota fault handling, maintenance
GC, bounded expansion, unsupported-provider CAS fallback and reverse deletion.
Run them when persistent workspace contracts, Core bindings, AllocationWorker,
Primary Sandbox creation, Runtime checkpoint mirroring or provider capability
selection changes.

Supplemental `AS01` injects deletion of host artifact staging roots after
Worker startup and validates real Child Harness plus Controlled Operation
collection without resubmission. Run it whenever `ArtifactGateway`, writable
directory recovery, Child collection or Controlled collection changes. It does
not change the frozen 212-case catalog count.

Supplemental `MC01` (`tests/run_real_model_character_progress.py`) runs one real
Codex stream and requires multiple monotonically increasing content-free Redis
and Execution Graph character samples before terminal completion. It then
deletes its own Thread through the lifecycle API. Run it whenever Gateway model
observation, Redis live model progress, Execution Graph model-round projection
or transcript character animation changes. It does not change the 212-case
catalog count.

Supplemental `CV01`-`CV05` (`tests/run_real_checkpoint_versions.py`) validate
the Core checkpoint version ledger on real sandboxes: normal publication,
corrupt-archive rollback, PlatformWorker SIGKILL before activation, missing
native-session rollback and ACTIVE plus two-SUPERSEDED retention. The runner
must force a fresh sandbox for restore-negative cases and remove only its own
Thread and sandbox. These cases do not change the 212-case catalog count.

Supplemental `TP01` (`tests/run_real_temporary_checkpoint_policy.py`) asks a
real Primary Harness to classify a large reproducible diagnostic buffer and a
small cross-Turn editable file through `sandbox-file`. It requires the buffer
to stay out of the checkpoint, releases the Sandbox, then cold-restores the
editable file under the exact frozen Runtime Bundle digests. Run it whenever
Runtime file-lifetime guidance or checkpoint inclusion policy changes. It does
not change the 212-case catalog count.

Catalog case `PF01` (`tests/run_real_project_file_materialization_benchmark.py`)
compares the previous serial byte-loading path with configured bounded
streaming materialization on one isolated real Ali sandbox. It alternates both
modes, resets and verifies the complete Runtime manifest after every run, then
deletes its sandbox and synthetic object data. Run it when Project File
materialization concurrency, object streaming or Runtime upload admission
changes.

Catalog case `PF02` (`tests/run_real_project_file_parallel_turn.py`) uploads
multiple large managed files through the deployed API, starts one real Ali
Primary Turn, verifies every digest inside the sandbox and requires terminal
success through the deployed PlatformWorker. It removes its Thread and unique
synthetic objects. Run it with PF01 before releasing materialization changes.

Catalog case `PF03` (`tests/run_real_project_file_incremental_reuse.py`) runs
three adjacent Turns on one retained real Ali sandbox. Each Turn must configure
the frozen lazy manifest without eager materialize/add/update/delete phases.
Before the third Turn it modifies one path, adds one path and deletes another;
the Harness verifies every resulting SHA-256 through the mounted view.

Catalog case `PF04` (`tests/run_real_workspace_file_lifecycle.py`) uses the
real `sandbox-file` CLI in a Primary Harness. It allocates editable work,
publishes one delivery with deferred cleanup, requires the Artifact and Project
File receipt, proves the source is absent from the committed checkpoint and
continues the native session. It then removes its Thread and unique objects.

Catalog case `PF05` (`tests/run_real_same_turn_output_handoff.py`) writes a
delivery with no editable backup, appends user input while the first native
execution remains active, and requires the same Turn's second execution to
observe and deliver the original output. It verifies safe-point input status,
execution identity, exact bytes and lifecycle cleanup.

Catalog case `PF06` (`tests/run_real_projectfs_lazy_checkout.py`) verifies on a
real Ali sandbox that `stat` performs zero downloads, first open hydrates exactly
one cache object, checkout redirects new reads without making the mount writable,
explicit publish creates the next database version, and an adjacent retained
Turn reads that exact version.

Catalog case `PF07` (`tests/run_real_projectfs_fallback.py`) creates a real Ali
Runtime with a deliberately non-empty mount target. It requires the common
`projectfs_mount_unavailable` envelope with `fallback_allowed=true`, unmounts
any partial state and proves the provider-neutral eager protocol remains usable.

Catalog case `PF08` (`tests/run_real_projectfs_publish_recovery.py`) stages one
checkout version, SIGKILLs PlatformWorker before terminal collection and
requires the replacement Worker to reattach the same execution, publish exactly
one database version and retain an exact two-version history.

Catalog case `PF09` (`tests/run_real_projectfs_parallel_fetch.py`) uploads one
unique large Project File, reads it through a real Ali FUSE mount and requires
the Runtime journal to contain one ordered started/progress/finished activity.
Progress bytes must be monotonic, the configured bounded Range count must be
visible, the final full-file SHA-256 must match and cleanup must remove the
Thread plus synthetic object.

Direct real-provider probes that create a Sandbox without a durable Core
ownership row must use a probe-only provider namespace, as PF01 and PF07 do, or
register the same durable ownership contract as production. Otherwise a real
PlatformWorker restart may correctly classify the test object as an orphan and
delete it. Product cases with durable ownership remain in the shared deployment
so that restart recovery is still exercised.

Catalog case `ER01` (`tests/run_real_environment_restore_stage.py`) creates one
real Primary Turn and requires `sandbox_wait`, `environment_restore`, `harness`
and `completed` in order before deleting its own Thread. Run it whenever Turn
stage projection or environment-restore presentation changes. EVO13 retains the
same assertion in the 212-case catalog.

`GPU01`-`GPU06` validate real inventory, concurrent exclusion, idempotency,
Scheduler SIGKILL recovery, cross-consumer exclusion and capacity recovery.
Run P24 for real SAM3, K08 for the CPU/controlled mix, and K07 for the complete
ControlledWorker plus image-inference platform path.

Documentation-only updates to a verified baseline need content, source-reference
and link checks, not another real-provider campaign or deployment. Preserve the
tested/deployed revision and commit the documentation separately; do not rewrite
existing receipts to the new documentation revision.

PostgreSQL tests use `PARALLEL_TEST_POSTGRES_URL` pointing to a unique throwaway
database, never an application database. Use the focused PostgreSQL modules,
then remove only the test database they created.

Real protocol cases are concurrent by default. Serialize only cases that mutate
shared services or global configuration, and list those IDs explicitly in the
runner. A global protocol lock hides concurrency bugs and unnecessarily delays
unrelated K cases.

Real tests must use unique namespaces, data directories and idempotency keys.
They must clean only resources they created and must not restart shared Redis,
Docker, OpenSandbox, registry or object storage. Before service restart, query
nonterminal Turns and identify ownership. Authorized Ali test restarts may run
with cases in flight; capture generations and external execution IDs before and
after, verify recovery and zero duplicate execution, and do not wait for drain
solely to avoid exercising that boundary. Protect unrelated user work.

## Evidence

Record revision, Runtime image digests, configuration mode, case trigger,
elapsed time, outcome and cleanup state. For a failure, separate program defect,
model behavior and external dependency. A non-program failure passes only when
the program response, state, cleanup and user-visible error are correct.

Completion means no known program error in affected cases and no clear,
bounded prompt/UI improvement left unaddressed. It does not mean every model
response is semantically successful.

During a requested campaign, report progress every two minutes: total, started,
running, successful, program failures, non-program failures, unrun and average
elapsed time of completed cases. Explain what each running case is doing and
whether its current state matches expectations. Negative cases count as passing
only when their intended cancellation/failure and side-effect assertions pass.

The campaign combines Primary outcome with internal Durable Job outcomes.
A completed Primary with valid Artifacts cannot hide a program failure in a
Child, Operation or Reviewer. A successfully recovered model/Provider failure
may remain a successful case, with its internal failure retained in evidence.
If an operator aborts a stalled case, retain that intervention and audit the
whole case: an existing Artifact must not turn cancelled required work into a
successful result. Retest with distinct test identities and retain the old
unknown allocation's reconciliation obligation.

Evidence for external execution must distinguish submission, polling,
collection, deterministic validation/Review and cleanup. A successful upstream
task followed by a collection failure is not evidence for a second submission;
the report must retain the original external execution ID and show the bounded
collection attempt generations.

## Delegated artifact publication regression

Artifact-producing delegated tasks must choose `candidate`, `workspace`, or
`delivery` explicitly. A Primary continuation that accepts an already reviewed
Child artifact fetches it with `sandbox-artifact fetch`, verifies the advertised
length and SHA-256, and publishes the intended bytes; it must not create a
replacement Child Job merely to change publication disposition. Real evidence
records the source Job/Artifact IDs, the pre/post Job count, fetched digest, and
the final delivery Artifact digest.

Child model calls retain spans, timing and token accounting but do not create
Primary Thread timeline Items. Timeline assertions distinguish Primary model
activity from Job activity rather than accepting a polluted Item count.

## K campaign evidence

K01-K11 are exact capability matrices. K12-K14 are user-path E2E workflows and
must exercise durable Continuation plus final delivery. Skill coverage requires
both structured evidence and a host-validated product archive; a Harness-authored
list of commands or checks is not proof that a product existed.

K15 is the focused Provider-contract gate. It proves that invalid image sizes
are rejected before a Provider Job exists and that explicit dimensions plus an
isolated deployment reference prefix both succeed against the real Provider.
K16 applies the same isolated-prefix proof to all seven HappyWan modes with one
confirmed parallel group and real output collection.

Campaign reports use `verification_scope=clean_run` only when every reported
success was executed on the report revision. Retaining unaffected successes
from older revisions produces `composite_verified`; summaries must preserve
each result's revision and impact assessment. After a generic fix, rerun the
failed member and every case that crosses the changed contract. Do not repeat
unrelated real cases unless a separately agreed release claim explicitly
requires a clean single-revision matrix.

## Resource exhaustion evidence

Use `tests/run_real_sandbox_capacity.py` and the
[capacity gate contract](../test-evidence/sandbox-capacity-gate.md). RC01-RC04
exercise actual provider creation refusal, waiting, cancellation, deadline and
Worker replacement. RC05 covers local scheduling exhaustion; RC06 covers a
held real create response; RC07 covers accepted recovery and cleanup while all
admission slots wait for quota. Keep fake regressions and real fault-injection
evidence distinct, and never exhaust a shared production provider account.

## Sandbox provider protocol evidence

Provider lifecycle changes run `tests/run_real_sandbox_provider_protocol.py`
before the K campaign. SP01 drops a real accepted create response and requires
unique idempotency reconciliation; SP02 externally deletes an attached sandbox
and proves capacity can be reacquired; SP03 expires the endpoint cache and
requires a real refresh plus Runtime health; SP04 repeats deletion and requires
empty owned inventory. Evidence is written below
`.data/evidence/sandbox-provider/` with revision, unique run ID, sandbox IDs,
elapsed time and cleanup assertions.

These are real-provider cases even though SP01 uses a fault transport: the
transport forwards the request to OpenSandbox and drops only the successful
response. No case may delete an ID that was not recorded by its own ownership
tracker.

For Ali retained sandbox renewal and reclamation changes, run AP06-AP09 in
`tests/run_real_aliyun_sandbox_provider_protocol.py`. AP06 confirms the
configured renewal extends the provider-reported expiry. AP07 holds a real
renewal after durable rebind and proves cleanup cannot claim that sandbox.
AP08 claims deletion first and proves Broker allocation waits, then receives a
different real sandbox after confirmed absence. AP09 holds a real delete while
the cleanup claim expires; neither rebind nor the stale cleanup generation may
commit, and a new claim completes the deletion. AP07-AP09 use one isolated
provider namespace and Core database per case and assert final provider absence.

## Reference campaign

RF01–RF09 cover three isolated Ali primary images, each with a signed package
toggle, a real video excerpt and a still image contact sheet. RF10–RF15 exercise
the local material cache snapshot, isolated service import and live loopback
HTTP failures, and a two-version FFmpeg cut from the sample catalog. See the [RF acceptance matrix](../superpowers/specs/2027-01-01-reference-service-cases.md).
These are not real billable model tests. Keep them separate from signed upstream
search and generated output evidence. Use repeated --case flags to select this
feature matrix without running unrelated live cases.

The 2027-01-02 Reference checks extend that matrix. See the [live window tests](../superpowers/specs/2027-01-02-eight-hour-live-cases.md)
and the [catalog and deployment cases](../superpowers/specs/2027-01-01-reference-service-cases.md).
Run the private database and systemd checks via the [Reference module guide](../../modules/host/reference-service/README.md).
A positive search acceptance requires a result from the declared source via the regular signed and confirmed Job path.
Credential absence, clean startup, private Skill tests and mocked HTTP do not establish a positive result.
