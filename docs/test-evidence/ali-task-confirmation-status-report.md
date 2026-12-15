# Ali task confirmation status convergence evidence

Date: 2026-12-15 (Asia/Shanghai)

Task `0ed393859fe3462cce1514eb8a533d54` exposed contradictory B-side state after
the first media batch was approved: its old Primary completion receipt remained
`ACTION_REQUIRED`, while three confirmed Media Jobs were already queued/running.
The projection rendered the stale receipt as the task headline and the current
Media rows as `3 项执行中` in the same card.

The status reducer now gives newer committed execution facts precedence once no
action is pending. An active Primary continuation, active external Job or
pending durable continuation projects `RUNNING`; an unhandled visible action
still projects `ACTION_REQUIRED`. No frontend inference or PostgreSQL polling
was added.

Verification:

- 29 focused internal-task tests passed, including confirmation-to-running and
  stale-action-required-with-active-Primary regressions.
- API replicas recovered from SIGKILL on release
  `4ed1a10ad9a37f7c2d32e066ecfdd2dc2643aed358beeaa53f781938fcd03af4`.
- TaskProjector recovered on release
  `d8b207eb337d89ba65011224e9cb98c90a7e7c3498384c88d93484ee63c12cc7`.
- The affected task received a new dirty generation without replaying work or
  submitting another Provider request.
- Its first batch converged to two successful Jobs and one failed audio Job.
  The task then created a distinct second-stage video confirmation, which is
  legitimately `ACTION_REQUIRED`; Redis generation 140 contains exactly that
  one pending action.
