# Primary sandbox create shutdown drain

Date: 2026-12-17. Source revision: `b21849e` on
`sandbox-harness-platform-parallel-ali`; pushed before deployment.

## Defect and protected boundary

On 2026-12-16, Turn `3a8768cebe5c400e8478304969fdf66e` entered Primary
sandbox creation at 14:07:36 CST. Its PlatformWorker cancelled the create
about 0.8 seconds later during replacement. The next Worker started at
14:07:44 and observed an unresolved create under the original allocation ID.
The 120-second allocation window expired at 14:09:36, before a sandbox could
be safely adopted. No Runtime execution or artifact was published. Ownership
was retained until provider absence was confirmed at 15:15; no duplicate
create was issued. These facts come from durable Turn and ownership rows and
the matching PlatformWorker telemetry, rather than the user's task text.

The new graceful shutdown path stops admitting new Turns, then waits at most
20 seconds for any currently awaited Primary pool acquisition. A Provider
create response may now persist its handle before the Turn is cancelled and
the next Worker takes over. The bound fits the unit's 30-second stop deadline.
An actual SIGKILL or a create outlasting the bound remains uncertain and is
reconciled under the original allocation ID. The 120-second Turn window is
still absolute across takeover. If it expires after entering reconciliation,
the terminal code is `sandbox_allocation_reconciliation_timeout`, with an
actionable new-Thread path. The failed input is never automatically replayed.

## Verification

- Fake provider: an in-flight create allowed to finish during shutdown wrote
  its durable handle. A new Broker completed the same Turn after takeover
  with exactly one Provider create. A second case exceeded the grace, was
  cancelled, and retained the unknown ownership without a handle.
- Contract consumers: Broker, public error projection, admission and module
  boundary tests passed: 107 passed, 2 skipped in the focused suite. The
  clean source snapshot passed its Broker/public error/module checks (100
  passed). The 249-case real catalog was generated successfully.
- Broad Python gate: 2015 passed, 30 skipped, 1 unrelated project-upload
  failure. The failed case and its paired streaming case both passed on an
  isolated rerun (2 passed). The observed exception was a missing test staging
  file in `test_project_uploads.py`; this change does not alter project upload
  code. Frontend tests: 69 passed; frontend build passed.
- Deployment: selected API release
  `46663978f119982b09885f4d067d6d1e1124f4c884dea35d2bad4ae051e14ce8`,
  PlatformWorker `047a8d746045223b1611ec49023129fe5ddf5a5d6c83ac2e2c2f854ef9a70e97`,
  JobWorker `604d3fbf111866859abdb8ed407e6464e39b29c49451e3ae8d011f8978e34dbe`,
  Runtime Code Bundle
  `4b1194120bd06b3eea2d34ca41cdd48f8d13d3a4468e8b10b98570c61df8bd66`.
  The API replicas report healthy status and the exact API release. Both
  Runtime-creating Workers loaded the selected Bundle digest.
- Real Alibaba sandbox: a fresh Codex Turn completed on the selected release.
  Its Runtime telemetry for that exact Turn reported
  `resource.service.version` equal to the selected Code Bundle digest.
  A live shutdown precisely during Provider create was not forced; the race
  was verified with the fake provider and durable ownership test.

This change reduces the graceful-restart race. It cannot make a SIGKILL or a
lost Provider response safe to replay, and an unresolved create may still
outlive the user's 120-second Turn window.
