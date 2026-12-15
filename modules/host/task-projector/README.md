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
An earlier Primary `action_required` receipt does not override newer committed
facts: after its action is handled, an active Primary continuation, external
Job or pending continuation projects `RUNNING`. `ACTION_REQUIRED` is retained
only while a visible action is actually pending, or when no continuing work can
be proven.
Queue projection reads only the queued row's priority and timestamp from
PostgreSQL; exact position comes from Redis ZSET rank. Redis outages back off
the durable dirty row and open a bounded client-side circuit rather than
causing polling to amplify into PostgreSQL writes.
Each write also maintains a tiny generation-fenced status summary. It outlives
the full terminal projection so a suspended task list can observe completion
without PostgreSQL fallback; its generation also rejects a late projector from
reintroducing an older nonterminal projection.

- Entry: `sandbox_harness.services.task_projector.task_projector_service:run`
- Databases: core, media and sites through independent repositories
- Redis: derived current projection only; loss never changes task execution
- Verification: generation fencing, bounded payload, peer claims and on-demand recovery
