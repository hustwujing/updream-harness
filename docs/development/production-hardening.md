# Production Hardening

## Applies to

Read this before changing multi-replica ownership, durable cross-domain commands,
public errors, business metrics, capability keys, owner admission, Provider
circuits, object garbage collection, Usage Ledger or execution-stage projection.

## Authoritative entry points

- `common/db/handoff.py` and `common/contracts/domain_commands.py`: exact typed
  command payloads, receipts, contract digests and bounded delivery.
- `services/platform_worker/platform_service.py` and `common/db/leaders.py`:
  multi-active work and the database-fenced singleton leader.
- `common/contracts/errors.py` and `public_errors.py`: bounded internal diagnosis
  and stable public code/action/troubleshooting identity.
- `common/observability/observability.py`: fixed low-cardinality metric catalog.
- `common/security/capability.py`: `kid` keyring and current/previous rotation.
- `common/db/job_attempts.py`, `turns.py` and `provider_circuits.py`: fair owner
  admission and create-only circuit behavior.
- `common/storage/object_gc.py` and `common/db/usage.py`: second-check sweep and
  append-only idempotent usage.

## Protected contracts

- API never starts business execution or singleton supervisor loops.
- Durable claims remain generation-fenced and may run on every Worker replica.
- Leader loss cancels singleton coordination without cancelling independently
  leased business work.
- Deterministic Outbox failures stop on the first attempt. Only classified
  dependency failures retry within configured count and age budgets.
- Unknown external side effects reconcile the original identity and never submit
  a replacement implicitly.
- A synchronous cross-domain caller returns success only after its exact durable
  command ID is acknowledged. Advancing another command in the same ordered
  stream is progress, not completion of the caller's operation.
- Ordinary owner quotas cannot block accepted execution observation, recovery,
  reconciliation or cleanup.
- Provider circuits block only new create calls. Poll, reconcile, cancel and
  delete remain available.
- Public responses never contain raw exception, Provider body, URL, credential
  or internal detail. Query identities are stable across restart.
- Metric attributes use the fixed catalog and contain no business identifiers.
- Object deletion requires grace, a complete authority snapshot and an immediate
  second reference check. Default deployment mode is dry-run.
- Usage rows are append-only and idempotent; this repository does not bill users.

## Completion

Run focused SQLite tests, disposable PostgreSQL concurrency tests and the
affected EVO real cases. A release requires the full Python/frontend/module
gates, an impact-assessed 212-case composite with current evidence for every
changed contract, immutable release compatibility evidence, service restart
recovery and cleanup of test resources.

## Idle work, recovery and storage review

DomainHandoff checks delivery eligibility every pass. Its backlog aggregate is sampled
once per 15 seconds per relay instance. Skip the second Core lifecycle relay only if
nothing was delivered, failed or advanced. Keep generation and stream ordering checks
on every command. Verify with tests/test_domain_handoff.py.

TaskProjectionCache reads version, policy, body and optional rank in one Redis script.
Summary-only reads use the status hash and fall back to a full projection on a miss.
A conflicting replay must fail before writing status. Run tests/test_projection_faults.py
with a local redis-server binary. It creates and stops only its own private socket fixture.

Object GC consumes inventory incrementally, retains at most the candidate limit, and
still requires a complete authority set and a second check for each deletion. Include
unresumed pause checkpoints and frozen Media Job references. Invalid reference data
stops the sweep. Dry runs leave STAGING and VERIFIED checkpoint rows untouched.
Write mode expires up to 256 eligible versions in oldest-first order per pass.
See tests/test_object_gc.py and tests/test_checkpoint_versions.py.

## Token reconciliation

Run tools/model_usage_report.py with the Core URL in the service environment or pass an
authorized --env-file. The default window is seven days. Use --days 1..31 and optional
--turn to narrow it. The read-only query times out after ten seconds and refuses a
window above 100000 requests. Gateway event provenance and ledger request identity
are required. Missing or ambiguous receipts retain ledger totals without assigning
a model price. No message or credential is included in the report.

Optional --rates accepts a JSON mapping from exact model name to four nonnegative
prices per million tokens named ordinary_input, cache_read, cache_write and output.
Use a single currency and a period with unchanged rates. Estimates are unavailable
when a group has incomplete receipts or lacks a model rate. Estimates do not include
non-model charges, discounts or rounding rules. Never use these estimates as invoices.
