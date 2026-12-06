# Task Projector

Builds bounded current standalone-task projections from authoritative PostgreSQL state and
stores them in owner-scoped Redis hashes. Multiple peer processes divide the configured
global concurrency and claim one durable dirty row with `SKIP LOCKED`.

Each snapshot includes a bounded `work_summary` that normalizes media batches,
Core Jobs/Operations and site work into public preparing, confirmation, queue,
running, collection and terminal states. It preserves factual counts and only
includes a percentage when the authoritative Job reports one.
JobGroup rows use their durable public title, while the task headline uses the
latest lease-fenced Primary `public_activity`; neither is inferred from logs.
The latest explanatory Agent Message is projected only after its Item is
completed, so durable stream flushes cannot expose partial sentences.

- Entry: `sandbox_harness.services.task_projector.task_projector_service:run`
- Databases: core, media and sites through independent repositories
- Redis: derived current projection only; loss never changes task execution
- Verification: generation fencing, bounded payload, peer claims and on-demand recovery
