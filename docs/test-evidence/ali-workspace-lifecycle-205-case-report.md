# Ali Workspace Lifecycle 205-Case Report

## Result

The runnable real-case catalog contains 205 cases. The composite gate records
205 successes, zero program failures and zero non-program failures. Each result
retains the revision that actually produced its evidence; this is a
`composite_verified` report, not a fabricated single-revision clean run.

The machine-readable report is
`.data/evidence/real-campaign/final-205-composite-7d52ec0.json`. It combines the
retained 200-case baseline with the impact-assessed 44-case campaign at
`.data/evidence/real-campaign/affected-final-44-1e6e47a.json`.

## Added Cases

- `ER01` verifies ordered sandbox wait, environment restore, Harness,
  collection and completion stages.
- `PF01` compares serial and bounded-parallel Project File materialization on a
  real Ali sandbox and verifies exact Runtime manifests and cleanup.
- `PF02` verifies deployed multi-file Project File materialization.
- `PF03` verifies exact reuse plus per-path add, update and delete on one
  retained sandbox.
- `PF04` verifies `sandbox-file` allocation and delivery, durable Artifact and
  Project File publication, digest-bound source cleanup before checkpoint and
  native continuation on the retained sandbox.

## Changed Contracts

- Runtime Code Bundle activation retries only the idempotent
  `runtime_child_start_timeout` conflict through the configured bounded
  backoff.
- Provider create reconciliation validates recovered infrastructure identity
  and rebuilds the complete handle from the database-authoritative immutable
  creation intent.
- Codex command execution uses the Runtime-managed shell environment rather
  than resetting to a login profile, while the short-lived capability remains
  exposed only through its file path.
- Real protocol and evolution runners delete their own Threads through the
  lifecycle API so completed tests do not retain sandbox capacity.
- A queued follower is presented as `等待前一轮完成`; ordinary scheduling remains
  `排队中`, and environment preparation keeps its separate factual phase.

## Verification

- Affected real cases: 44/44.
- Frontend: 44/44 tests and production build.
- Python: 1680 passed and 23 skipped. The first full run found one stale
  artifact-first save fixture; the focused fix and final full rerun passed.
- Current Runtime Code Bundle:
  `6e28180c452588d2bfe526633fdbcc75ea3bec05864785f47154ad0571080995`.
- `PF04` current-revision evidence:
  `.data/evidence/workspace-file-lifecycle-pf04-1e6e47a.json`.

Fault-injection tests must not restart the shared user-serving deployment.
Worker-kill campaigns require isolated service instances and namespace
ownership.

The tested product evidence retains its actual per-case revisions, including
current Runtime CLI evidence at `1e6e47a` and the final Python gate at
`7d52ec0`. Documentation-only refreshes do not rewrite those receipts.
