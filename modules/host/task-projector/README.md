# Task Projector

Builds bounded current standalone-task projections from authoritative PostgreSQL state and
stores them in owner-scoped Redis hashes. Multiple peer processes divide the configured
global concurrency and claim one durable dirty row with `SKIP LOCKED`.

- Entry: `sandbox_harness.services.task_projector.task_projector_service:run`
- Databases: core, media and sites through independent repositories
- Redis: derived current projection only; loss never changes task execution
- Verification: generation fencing, bounded payload, peer claims and on-demand recovery
