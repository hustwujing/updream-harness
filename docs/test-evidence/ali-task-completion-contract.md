# Ali Standalone Task Completion Contract

## Defect

Task `c5516d969dbb7f5063295c4bb96de8f2` was projected as `SUCCEEDED` after three
normal Primary Turns even though only `audio-reference.wav` was delivered. The
requested final film, image/video delivery copies, lineage JSON and review were
absent. Its last Agent text explicitly promised a later confirmation stage but
returned a normal final answer without creating that stage. No Job, Media or
Sandbox failure occurred; Turn completion was incorrectly sufficient for Task
completion.

The pre-change Accounts/Core/Media/Sites/GPU databases, including this exact
Task and its real reference Artifacts, are preserved under
`.data/backups/pre-task-completion-v3-20261210T083458Z`. The manifest records
revision `78137c9`, exact sizes and SHA-256 for all five dumps.

## Implemented Contract

- Runtime exposes task-mode-only `sandbox-task complete|continue|action-required|fail`.
- The strongest native task instruction requires exactly one structured decision
  before every Primary task Turn ends. Prose does not count.
- A missing decision is safely interpreted as `continue`.
- `continue` and its follower Turn, continuation counter and Task state commit in
  one Core transaction under a source-Turn-derived idempotency key.
- Automatic continuation is bounded to eight Turns by deployed configuration.
- Callers may freeze up to 64 expected delivery filenames when creating a Task.
- `complete` verifies every required name against a non-partial direct delivery
  or delivery-disposition Job Artifact. Inputs, candidates and workspace files
  cannot satisfy the contract.
- A valid completion receipt cannot bypass pending Jobs, Media/Site work,
  continuation delivery or confirmation actions.
- Turn `COMPLETED` without Task completion state no longer projects as
  `SUCCEEDED`; the terminal result includes the committed completion receipt.
- The internal test page includes **主 Agent 自动续接与完成门**.

## Verification

- Final Python gate: 1927 passed, 29 skipped, zero failures in 467.33 seconds.
- Frontend: 59 passed; production build passed.
- Focused Runtime/API/Broker/catalog gate: 87 passed, followed by 56 passed for
  the transactional follower and 1 real PostgreSQL baseline test.
- Runnable real catalog: 243 cases. New `EVO23` covers this defect.
- `EVO23` passed in 117.491 seconds against real TaskClient, Codex, Ali Sandbox,
  PostgreSQL and projection Redis. It observed exactly two Turns: first
  `continue`, second internal `complete`, continuation count one, contracted
  `completion-proof.json` with exact content, and no premature terminal status.
- Runtime telemetry reported
  `service.version=55d676a6d0bd3813a329875cfc41c76a044ba844a1c3c01a20a4ea6383f819e2`,
  exactly matching the selected signed 81-file Runtime Code Bundle.
- EVO23 cleanup left zero Core Task/Thread/Turn, Media Draft/Job and Site rows.

Evidence:
`.data/evidence/real-campaign/EVO23-task-completion-78137c9.json` and its nested
`EVO23-completion-contract-task.json`.

## Selected Releases

- API: `9072e8d6270b0f77597ff7befdc598bec70b7b0870f40bef19022fd2f61dde8d`
- PlatformWorker: `2fe17387604e1ec78dbae05ffa044d18165999695539cd3edb67dc7eefcec55b`
- TaskProjector: `d1a8862a524cdeccd95f3b85ff7a24113114a3ff6f43d0844306a7b269d37f56`
- TaskClient: `3f4f711caec91dc427bdf0b831918ae6a2fd45d599d478b858b04435014a0421`
- SandboxGateway: `0298378b84cac6a518e6074c031e61037736d469a5de0443fd6146ba85a44c8c`
- JobWorker: `19d5406ccb8a9347807adef4d73fed77dd5f909f2937a83675bb24264591bfaa`
- AllocationWorker: `0f5f642029b6fb70896cec6fa59723d459474edd137bfb3a8496247f8d533889`
- ControlledWorker: `8c4b1854d3ce19a0995a3deb4edb07d286c866a33663e1670695b6755bcf412f`
- MediaWorker: `e0b71b049b025a989a27e5ab3686fae413ab9537d334da408f3491e2cc0e90ff`
- SiteWorker: `9de516ce5a923e4621499f7f7a755062708b0c517ec0b25e73e7ed70276ad4ff`
- GPU Scheduler: `7ad4499efc469ab5fbcece7da352d8955e1ffed33762860c87b60854ed9415a1`
