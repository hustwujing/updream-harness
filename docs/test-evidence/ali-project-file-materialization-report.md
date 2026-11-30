# Ali Project File Materialization Report

## Scope

This supplemental gate covers the cold-start delay observed on Thread
`42772a1eb3784210a527e67864215789`. Ali created its sandbox in 1.963 seconds;
the visible wait was dominated by a 913.45 MiB checkpoint restore (50.700
seconds) and serial materialization of 32 managed files / 438.3 MiB (24.322
seconds). `RESTORING` and `STARTING` were both projected as `sandbox_wait`, so
the browser incorrectly attributed Runtime and workspace work to provider
capacity.

The change is provider-neutral. Managed objects stream directly from the
configured immutable object store, with a configurable bounded file-level
concurrency. Size, object reference and Runtime SHA-256 receipt remain
mandatory. Each batch respects the Runtime limits of four open writers and 2
GiB aggregate declared staging bytes. The Ali deployment selects concurrency
two.

## Real Performance Comparison

PF01 used one isolated real Ali sandbox and alternated the previous serial
byte-loading path with the new streaming path. Every run reset the managed
directories and verified the complete Runtime manifest.

| Shape | Serial mean | Concurrency 2 mean | Speedup | Reduction |
| --- | ---: | ---: | ---: | ---: |
| 8 × 8 MiB (64 MiB) | 4.696 s | 3.242 s | 1.448× | 31.0% |
| 8 × 16 MiB (128 MiB) | 6.560 s | 4.558 s | 1.439× | 30.5% |

The 128 MiB run is the representative final comparison. Its four alternating
measurements were serial 6.790 s, parallel 4.633 s, parallel 4.482 s and serial
6.330 s. Evidence:
`.data/evidence/project-file-materialization-real-16m-189f8e6.json`.

Concurrency four was explicitly rejected by real evidence. One preliminary
serial run encountered an Ali Runtime endpoint 503 before comparison. A second
run reached the parallel phase, where four simultaneous upload initializations
produced connection failures and one 60-second timeout. Both runners cleaned
their isolated sandbox and objects. The production default was reduced to two;
these failed probes are not counted as performance results.

## Deployed Product Cases

- ER01 completed in 13.010 seconds and observed, in order: `queued`,
  `sandbox_wait`, `environment_restore`, `harness`, `collection`, `completed`.
  `environment_restore` now covers Runtime configuration, checkpoint restore and
  managed file materialization rather than presenting them as provider waiting.
- PF02 uploaded four 8 MiB Project Files through the deployed API. The selected
  PlatformWorker materialized them into a new real Ali sandbox; Codex ran
  `sha256sum` and returned `PF02-OK` only after all four digests matched. The
  Turn completed in 22.896 seconds with the same stage order.
- Both cases deleted their own Thread. The final audit found zero test Threads,
  zero active Turns and no benchmark sandbox allocation.

Evidence:

- `.data/evidence/environment-restore-stage-real-f1aaf00.json`
- `.data/evidence/project-file-parallel-turn-real-1d57b55.json`

## Verification And Deployment

- Focused Python: 196 passed.
- Frontend Vitest: 41 passed; production build completed.
- Final Python gate: 1666 passed, 23 skipped, zero failed in 363.54 seconds.
- API release: `0bc98c37e3a1f5145848d813add5700536db2d4ffd98953fde586b0fa9aa1424`.
- PlatformWorker release:
  `10719b232f298c6529763fcbdcee24c06dc7beb9a8fa75312df0861d145db8cf`.
- Web distribution:
  `ff12e3297eeb848e3dc531fe596dec205b8ab1e4f4342a827464c37aeaec9f87`.
- Runtime Code Bundle remained
  `cc8feaf1a0e07e7a0eb4452d9f3c7441c6a87490529d7069b49624eeee314f66`.

API and PlatformWorker were selected independently and SIGKILLed. PlatformWorker
recovered immediately. API correctly failed closed until the configured web
distribution digest was updated to the newly built immutable frontend, then
returned healthy with the Ali backend and active leader.

## Environment Preparation Detail Addendum

The coarse `environment_restore` stage now projects lease-fenced PostgreSQL
state events for `allocating_sandbox`, `configuring_runtime`,
`restoring_checkpoint`, `materializing_project_files`, `materializing_input`
and `starting_harness`. Checkpoint events expose total bytes. Project File
events expose completed/total files and bytes, bounded to about 100 progress
events per Turn. The browser formats these factual fields and performs no
elapsed-time inference.

- Enhanced ER01 observed all non-checkpoint phases in order through terminal
  event history and deleted its Thread.
- CV01-CV05 passed 5/5 after deployment. CV02 forced a fresh Ali sandbox and
  asserted a durable `restoring_checkpoint` event with a positive exact byte
  count; CV03 SIGKILL recovery preserved the pointer and history.
- Focused backend tests: 173 passed.
- Frontend: 43/43; production build completed.
- Final Python gate: 1667 passed, 23 skipped, zero failed in 366.88 seconds.
- Final API release:
  `e45cf1d28ec29882fc4b1d5189e8415a256fe2cd3a62a5d4fe993cb31e2cb447`.
- Final PlatformWorker release:
  `1c430bab8a594f6e155abe27139fcec2d4fcaeab78ab06cc851454ef41a1c259`.
- Final web distribution:
  `88a050ba160e0c9fdb889ab16b4a797761b824432954d36a233a2c57c6978df5`.

Evidence:

- `.data/evidence/environment-restore-detail-real-b526ae0.json`
- `.data/evidence/checkpoint-versions-environment-progress-91e4478.json`

## Incremental Attached-Sandbox Reuse

The retained-sandbox path now computes one actual Runtime manifest for
`project/assets` and `project/artifacts`, then applies independent instructions
per path:

- identical path, size and SHA-256: reuse with no BOSS read or Runtime upload;
- existing path with a different identity: stream and atomically update only
  that path;
- desired path absent from Runtime: add only that path;
- Runtime path absent from the frozen snapshot: use the idempotent single-file
  delete endpoint.

Full reset remains only for a fresh sandbox, a truncated manifest, manifest
transport failure or a symlink/path anomaly. Ordinary add, update and delete do
not cause reset-all fallback.

PF03 ran three adjacent Turns on one retained real Ali sandbox with four 4 MiB
files:

- Initial full materialization: 697.586 ms.
- Unchanged second Turn: 104.333 ms, zero upload/delete phases, an 85.0%
  reduction.
- Third Turn reused two files, updated one, added one and deleted one. It took
  691.502 ms, emitted four distinct durable phase classes and never emitted the
  full-materialization phase. Codex verified every final SHA-256 inside the
  sandbox before returning `PF03-DIFF-OK`.

PF03 deleted its Thread, synthetic objects and sandbox. Evidence:
`.data/evidence/project-file-incremental-reuse-real-bd4073a.json`.

Final release identities:

- Runtime Code Bundle:
  `88abcda4b59641bd94b158c180169cab39136c99d2e349b5de34b15e3cd1e0a7`.
- API: `dcd557eae8f2d5064150e47de45a366e4dcbea67ad9a40b19a5da6877e6749e3`.
- PlatformWorker:
  `b5a9551276be551f71c70598d242d640256b84af0fad143b2c2402be0337baee`.
- Web distribution:
  `599ad1d44d8e9178a4359d2eeb5a45b20f983d79eacc2827c5f0814b375632b3`.

The first final-suite attempt retained one non-reproduced JobWorker cleanup
claim race: the parameterized test passed 48/48 immediate repetitions and the
complete cleanup/concurrency module passed 76 with two environment skips. No
unrelated production code was changed. The subsequent complete release gate
passed: 1672 passed, 23 skipped and zero failed in 364.73 seconds. Frontend
remained 43/43 with a successful production build.
