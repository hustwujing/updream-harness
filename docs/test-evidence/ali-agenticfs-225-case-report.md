# Ali AgenticFS 225-Case Release Report

## Result

The final composite report is
`.data/evidence/real-campaign/all-225-resume14-ef8d489.json`. It contains 225
unique catalog cases: 225 successes, zero program failures, zero non-program
failures and zero unrun cases. Unaffected successes retain their actual tested
revision; the report is therefore `composite_verified`, not a fabricated
single-revision clean run.

The final source revision is `ef8d489a793bcfdfb29a03632fbf56d497d1b334`.
The public repository is `hustwujing/updream-harness`, branch
`sandbox-harness-platform-parallel-ali`.

Release gates:

- Python: 1756 passed, 23 skipped, zero failed in 385.52 seconds.
- Frontend: 45/45 Vitest assertions passed; the production Vite build passed.
- Catalog: 225/225 real cases passed.
- Internal outcome audit: every catalog result has an empty `job_failures` set.
- API health: `ok`, Ali execution backend available, active PlatformWorker
  generation 75, zero observability drops/schema violations/disk errors.

## Persistent Workspace Design

The implementation is provider-neutral. Core persists one owner-scoped
workspace binding and a fenced operation ledger. AllocationWorker resolves a
provider plugin; Ali provisions AgenticSpace, Access Point and Sandbox Volume,
while unsupported providers perform no storage RPC and continue using CAS.

Registration and a missing binding discovered during sandbox access both enqueue
asynchronous provisioning. Only a READY binding is frozen into a new Primary
Sandbox request and mounted at `/mnt/updream`; Child, Reviewer and Operation
sandboxes never receive the user mount. Runtime mirrors an exact
size/SHA-256-verified CAS checkpoint into the mount. A mirror miss, provider
fault or quota pressure keeps CAS authoritative and does not block the Turn.
Quota GC, bounded expansion and reverse-order user deletion are policy driven.

Authoritative entry points:

- `src/sandbox_harness/common/contracts/persistent_workspace.py`
- `src/sandbox_harness/common/db/persistent_workspaces.py`
- `src/sandbox_harness/common/sandbox/aliyun_persistent_workspace.py`
- `src/sandbox_harness/services/allocation_worker/persistent_workspace_service.py`
- `src/sandbox_harness/services/allocation_worker/aliyun_persistent_workspace.py`
- `src/sandbox_runtime/persistent_workspace.py`
- `docs/development/agenticfs-persistent-workspace.md`

Focused evidence is in `tests/test_persistent_workspace*.py`,
`tests/test_aliyun_persistent_workspace_provider.py`,
`tests/test_runtime_persistent_workspace.py` and
`tests/run_real_agenticfs_workspace.py`. `AFS01`-`AFS12` cover actual resource
creation, mount I/O, pause/replacement reuse, old-user asynchronous creation,
concurrency, lost create responses, quota pressure, GC, expansion, unsupported
provider fallback and reverse deletion.

## Defect And Hardening Audit

| Revision | Problem and resolution | Source boundary | Verification |
| --- | --- | --- | --- |
| `d134969` | Expected AgenticFS prepare polling was emitted as warning noise; normal wait is now INFO while terminal faults remain errors. | AllocationWorker persistent workspace service and observability | AFS01 telemetry audit |
| `7f35cbf` | Direct Media delivery could publish only a Project File. Core now idempotently publishes the matching Artifact/Item before continuation and suppresses duplicate delivery. | Media handoff and `job_continuation.py` | S27, EVO18, media continuation tests |
| `8f423da` | Palette PNG transparency was misclassified. Validation now recognizes indexed PNG transparency. | real-case artifact validation | C04 and artifact validation tests |
| `6fce4eb` | Child candidate grants and MIME/output contracts could diverge. Runtime guidance and collection use one explicit artifact contract. | Runtime bundle and Child collection | R06, R09, bundle tests |
| `6b1b277` | The restart gate could unload a transient JobWorker unit. The campaign restarts through `deploy/ali/start.sh`. | real campaign runner | D08 with two recovered Child jobs |
| `b3cdbcd` | Lost-response protocol fixture bypassed Adapter preflight. The fixture now exercises the same preflight contract as production. | inherited protocol runner | D16, P17; one submit and handle reuse |
| `ac7c7bf` | Protocol cleanup could delete while a takeover claim remained active. Cleanup releases the claim first. | protocol runner and takeover lifecycle | P18 cleanup 1/1 |
| `23ab83f` | Stream-gap injection depended on timing. It now SIGSTOPs before SIGKILL so the exact uncommitted range is deterministic. | Runtime stream recovery gate | P29 exact sequence recovery |
| `fbe8d51` | Protocol Thread deletion could race a still-terminalizing Job. Cleanup now waits for Job and Turn terminal state. | protocol cleanup | P29 cleanup |
| `a07477b` | Destructive protocol cases could interfere with concurrent business cases. A fair exclusive campaign gate isolates only shared-service mutation. | `run_real_campaign.py` | P27 and concurrent K/EVO execution |
| `613f820` | A confirmed-released ownership row retained a stale provider handle and prevented recreation. Re-entry now requires RELEASED, confirmed absence and released capacity, then clears stale claims. | Pool/allocation ownership | 85 focused tests, EVO02 |
| `0140c06` | Replacement sandboxes reused a logical ownership usage key, producing `usage_identity_conflict`. Usage idempotency is now keyed by immutable provider sandbox identity. | usage ledger and allocation replacement | 77 focused tests, EVO02; ABSENT converged to RELEASED |
| `869ef24` | A transient Runtime endpoint outage exhausted a seven-second idempotent upload retry window. Safe reads/uploads now default to six attempts with 1/2/4/8/10-second waits; side-effecting submissions are unchanged. PF01 also records a failed HTTP status. | `config.py`, `runtime.py`, PF01 runner | 134 focused tests; PF01, PF02, PF03 |
| `ef8d489` | AFS low-level cases depended on the parent shell exporting secrets. They now load the isolated deployment configuration directly through `Settings`; credentials never enter command arguments. | AgenticFS real runner | 78 runner/catalog tests; AFS01-AFS12 |

The AgenticFS feature itself was delivered in coherent commits `1a413d1`,
`8a4f7a3`, `62f0823`, `20a716d`, `1d531d6`, `a4a6ac3`, `4d37644` and
`5db6053`. Each commit stays within the shared contract, AllocationWorker,
Primary/Runtime, deployment, test or documentation boundary.

## C05 And R12 Audit

`C05` completed with two validated PNG artifacts and five successful internal
Jobs. Every Job has one successful generation; neither database attempts nor
telemetry contain `submission_outcome_unknown`.

`R12` completed with a four-second MP4 and contact sheet. Its recovered Child
history contains bounded capacity/restart generations followed by generation 3
success; the Reviewer succeeded in generation 1. The scoped telemetry and Job
attempt audit contains no `external_status_unavailable` or `ReadError`.
Restart cancellation telemetry is retained as recovery evidence and did not
create a duplicate external execution.

## Case Matrix

Every ID below has classification `success` in the final report.

| Family | Count | IDs |
| --- | ---: | --- |
| AFS | 12 | AFS01, AFS02, AFS03, AFS04, AFS05, AFS06, AFS07, AFS08, AFS09, AFS10, AFS11, AFS12 |
| C | 30 | C01, C02, C03, C04, C05, C06, C07, C08, C09, C10, C11, C12, C13, C14, C15, C16, C17, C18, C19, C20, C21, C22, C23, C24, C25, C26, C27, C28, C29, C30 |
| D | 51 | D01, D02, D03, D04, D05, D06, D07, D08, D09, D10, D11, D12, D13, D14, D15, D16, D17, D18, D19, D20, D21, D22, D23, D24, D25, D26, D27, D28, D29, D30, D31, D32, D33, D34, D35, D36, D37, D38, D39, D40, D41, D42, D43, D44, D45, D46, D47, D48, D49, D50, D51 |
| ER | 1 | ER01 |
| EVO | 18 | EVO01, EVO02, EVO03, EVO04, EVO05, EVO06, EVO07, EVO08, EVO09, EVO10, EVO11, EVO12, EVO13, EVO14, EVO15, EVO16, EVO17, EVO18 |
| GPU | 6 | GPU01, GPU02, GPU03, GPU04, GPU05, GPU06 |
| K | 17 | K01, K02, K03, K04, K05, K06, K07, K08, K09, K10, K11, K12, K13, K14, K15, K16, K17 |
| P | 30 | P01, P02, P03, P04, P05, P06, P07, P08, P09, P10, P11, P12, P13, P14, P15, P16, P17, P18, P19, P20, P22, P23, P24, P25, P26, P27, P28, P29, P30, P31 |
| PF | 5 | PF01, PF02, PF03, PF04, PF05 |
| PV | 1 | PV01 |
| R | 17 | R01, R02, R03, R04, R05, R06, R07, R08, R09, R10, R11, R12, R13, R14, R15, R16, R17 |
| S | 31 | S01, S02, S03, S04, S05, S06, S07, S08, S09, S10, S11, S12, S13, S14, S15, S16, S17, S18, S19, S20, S21, S22, S23, S24, S25, S26, S27, S28, S29, S30, S31 |
| XDB | 6 | XDB01, XDB02, XDB03, XDB04, XDB05, XDB06 |

## Selected Deployment

| Component | Digest |
| --- | --- |
| API | `dafa8fcc049445a097374be498aedf709490fc945d2a9c8ff35f8f113cca6758` |
| PlatformWorker | `dbf2bd658626c36538f96f8438a2ab00a556404e77a6ae86a88d9900fb863013` |
| JobWorker | `be42081a8aab43aefdbaf45d8c52d9283a4875b315c584db60735c1b09c5749a` |
| AllocationWorker | `f333954bd0fe7913a1fb6998e3af885401f79b61f4978072ef67c58fbc63da6d` |
| sandbox-gateway | `b65fc7f1e2ffabacfd57aa226f0a3aa5f21cae0d724fc55345d16deed1f17141` |
| ControlledWorker | `022b8c215d439c921bc52352e63bef83d24e183d3bb9c21b12151f0bd0f9a2ba` |
| MediaWorker | `dbe0216580180c751af923ecf48a83b6774d78227a08e5d63241adeb62a37328` |
| SiteWorker | `04cbad9f634510174029229227318ba22182d4b1f65418a5a6638e43834c962f` |
| gpu-scheduler | `854ee3e772ee0d28f121b0a24bc4849578cff6e30174467b64d6cc47b85c84e7` |
| image-inference | `7c26f8b9acd707253bc3c3aadc4b8718660b1c2993e04ca5876aa6b3b20ffe8b` |
| Runtime Code Bundle | `3111e8682334fc4704c392649b5ed26d0ad4c0dcc0174f225c8b053528fc1f28` |
| Web distribution | `9648513af4df7309a1538ad03d651c2208f3e15336288cc77aecb24ac443022b` |

The public ingress is
`http://updream-lab.bilibili.co/sandbox-harness-platform-parallel-ali/`.
