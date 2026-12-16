# Media generation admission and UNKNOWN reconciliation

Date: 2026-12-16. The user requested a configurable cluster total of 30 known
in-flight media generations, explicitly excluding UNKNOWN executions.

`MEDIA_PROVIDER_GLOBAL_INFLIGHT_LIMIT` is checked inside Media PostgreSQL before
the durable requesting intent. A transaction-scoped advisory lock serializes
admission across Worker replicas; the bounded query reads at most the limit.
Accepted executions and requesting intents consume slots. UNKNOWN, collection
and status observation do not. Saturation persists a created task with
`provider_capacity_wait`; accepted polling and cleanup continue independently.
No new table, Redis authority or leader election is introduced.

The shared Worker submission boundary covers ordinary and asynchronous adapters.
Known pre-accept waits clear submission intent; uncertain submissions are never
replayed. UNKNOWN polling retains its status, recovery marker and exact Provider
identity. Its configurable reconciliation interval remains 3600 seconds by
default, with 0 disabling automatic late reconciliation.

Focused Media/Worker/durability verification passed (98 tests), final affected
Media/config verification passed (109), and a Worker test separately proved
zero submit while saturated and continued polling of an accepted execution.
Two independent Repository instances racing eight requesting intents against
two PostgreSQL slots admitted exactly two; its disposable database was removed.

The full Python gate passed 1990 tests and skipped 31, with one failure in the
legacy test Store's optional reconciliation argument. That shared-interface
failure was repaired and the affected ImageDecompose/Worker/durability group
passed all 109 tests. The full gate's unaffected results are retained rather
than claimed as a fresh clean run after that repair. Frontend production build
and the 249-case catalog gates passed (54 tests).

Real case MC03 completed in 98.31 seconds with an isolated Media PostgreSQL
authority and two actual HappyWan tasks. The test uses a source-permit fixture
and a test-only accepted-task clock fault; it is a real Provider/PG test, not
an end-user Sandbox test. With one admitted slot it observed queueing, UNKNOWN
slot release and replacement-Worker same-ID recovery, then collected both
outputs. Exactly two generation submissions were accepted, and the test database
was removed only after both tasks succeeded. MC03 is in the runnable catalog.

Deployment verification will be appended after activation and live recovery.
