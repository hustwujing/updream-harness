# Job Worker Module Rules

- Persist submission intent before any external call.
- Invoke the Adapter's side-effect-free `preflight()` before every new submit.
  Validation failure is pre-accept and may expose only a trusted public reason.
- Reattach accepted executions; never blindly replay an unknown submission.
- Capacity waits reuse the fenced attempt generation and restore `SUBMITTING` first.
- Child and Reviewer collectors must reuse the shared Runtime stream buffer;
  never write native text or tool-output fragments one transaction per chunk.
- Keep business outcome separate from cleanup completion and capacity release.
- New Job latency uses the bounded Redis ready stream only as a wake-up hint.
  PostgreSQL claim/lease state remains authoritative; duplicate hints are safe
  and the configurable database claim scan remains the loss fallback.
- Keep Job claim fallback, accepted-execution status polling and Sandbox
  allocation reconciliation as separate configuration values; changing one
  must not silently slow the other two.
- Media Operations use `MediaAuthorityClient`; do not open media tables via Core.
- Relay delegated Media terminal outbox receipts only after the matching Core
  Job is terminal. A pending Core Job retains the Media receipt with bounded delay.
- Complete with affected adapter tests, restart recovery and real-provider evidence.
- New async executors must implement the complete `JobAdapter` lifecycle and
  pass continuation/API/execution-graph error projection tests.
