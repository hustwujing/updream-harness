# Allocation Worker

Owns provider sandbox create and reconciliation RPCs for durable Job allocations,
plus optional provider-neutral persistent workspace lifecycle operations.

- Entry: `sandbox_harness.services.allocation_worker.allocation_service:main`
- Database: core only
- Contract: immutable allocation request, leased claim, authoritative
  reconcile/delete receipt; persistent workspace phases are checkpointed before
  AgenticSpace/Access Point/Volume side effects and reconcile the same identity
  after an unknown result.
- Credentials: Sandbox and storage control-plane credentials belong only here;
  Runtime and other Workers receive neither.
- Verification: allocation dispatch/recovery/PostgreSQL tests, RC/AR gates and
  `AFS01`-`AFS12`.
