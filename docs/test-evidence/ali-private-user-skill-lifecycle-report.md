# Ali private user Skill lifecycle release evidence

Date: 2026-12-15 (Asia/Shanghai)

## Released identities

- API release: `e6ee1ecf0a786766239ac375c3d44adb58fac80f42a095b62dc6aa9bfadcee2e`
- PlatformWorker release: `950539b75e48e24625b53ce29ae6b60c79ccf5dcddfa1a4ceb1d5c084931e00b`
- JobWorker release: `a24a3fddc10419a04893e2ae102ad599211f16ae49b82a2e60ce89d1d37e1f4f`
- Runtime Code Bundle: `0746407c23edcfdb0bff256de3650d55eadf697b9688f26c53dd34c9f7f540be`
- Runtime Content Bundle: `6a2c3e5cf9a66bd08ac07bc59b9064399eede074acffe6007d048aff2af350f1`
- Web distribution: `cb79870c543183becd07cb6d254a4d39d7823e3879979e0128e413f2dc5f9488`

Both API replicas reported the selected API release and Web digest after
SIGKILL recovery. Gateway telemetry for the affected real Turns reported
`service.name=runtime` and the exact Runtime Code Bundle digest above.

## Implemented contract

`user_skills.state` now distinguishes `ACTIVE`, `DISABLED` and `DELETED`.
Disabling keeps the Skill owner-visible and editable but excludes it from new
Turn bindings. Deletion removes it from normal owner lists while preserving
already-frozen Turn versions and the configured recovery/GC window. PostgreSQL's
named state constraint was migrated by an exact, idempotent migration; its
second execution returned `user_skill_state_already_current`.

The personal center uses separate enable/disable and delete calls. A transparent
toggle input that could intercept the adjacent delete button was corrected and
covered by a real browser click. Natural-language actions use distinct signed
Runtime requests (`enable-request`, `disable-request`, `delete-request`) and one
owner confirmation. Host replaces untrusted prompt/target fields with the
owner-scoped Skill ID, exact slug and frozen generation before presenting the
card or committing the transition.

## Verification

- Focused Core/API/Runtime tests: 51 passed.
- Bundle/Runtime affected rerun after manifest freeze: 118 passed.
- Module ownership and deployment gates: 53 passed.
- Production frontend build: passed.
- Desktop and 390 px personal-center browser case: passed, including distinct
  disable, enable and delete clicks with no horizontal overflow.
- Conversation confirmation browser case: passed with one submission and
  owner-fixed target.
- Full Python gate before the final Skill manifest freeze: 1955 passed,
  29 skipped, with one expected stale-manifest failure. The manifest was then
  frozen and all affected Bundle/Runtime tests passed; unrelated tests were not
  repeated solely to manufacture a one-revision count.
- `USK04`: passed in 134.784 seconds. Real Codex created and completed three
  owner confirmation cards for one Skill: `DISABLED`, then `ACTIVE`, then
  `DELETED`; the deleted Skill was absent from the normal owner list.

The runnable real-case catalog now contains 247 cases.
