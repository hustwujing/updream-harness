# Database Migration

## Applies to

Required for SQLAlchemy table, column, index, constraint or persisted payload
changes.

## Current mechanism

Fresh domain databases create only their declared authority tables and persist
an exact schema digest. Existing split databases fail closed on any table or
digest difference; service startup never performs an implicit business schema
migration. A schema change therefore requires an explicit idempotent migration
tool, coordinated consumer releases and a zero-active-work deployment window.

The pre-launch business-domain version-4 baseline is intentionally rebuilt rather than upgraded
from earlier test schemas. `schema_migrations` (and GPU's corresponding table)
records every subsequently applied digest. Compatibility migrations predating
this baseline are not part of the supported deployment path.

Post-baseline changes are registered as contiguous `MigrationStep` values in
`common/db/migration_runner.py` and executed with
`tools/run_schema_migrations.py`. Each step runs transactionally under the
schema advisory lock, requires its exact predecessor, updates domain identity
and appends history atomically. Conflicting or skipped versions fail closed.

### Media v5

Only Media advances to v5. The registered step widens `media_batches.status`
from `VARCHAR(20)` to `VARCHAR(64)` and expands the legacy `waiting_resume`
value to `waiting_thread_resume`. No lease, attempt count or continuation is
changed. The shorter spelling remains readable during rollout. The public
lifecycle code is unchanged. PostgreSQL uses a bounded lock wait. SQLite
rebuilds the table and indexes in an immediate transaction. Verify the v4
and v5 shapes, preserve batch counts and retry the migration once to confirm
idempotence. Roll API, Platform Worker, Task Projector, Gateway, Job Worker and
Media Worker with v5-compatible builds. After commit use a v5-compatible
release for recovery. A v4 release cannot start against the new identity.

Fresh DDL passes through `common/db/schema_conventions.py`: every table and
column is documented, PK/UK/CK/index names are explicit, scalar defaults are
mirrored in PostgreSQL, and state/numeric columns have database constraints.
PostgreSQL JSON payloads use JSONB while SQLite tests retain canonical JSON
TEXT. Pre-version-2 compatibility migration tools have been removed; an old
test schema must be restored only for inspection or replaced by the current
baseline.
Mutable tables require both generic audit timestamps.
Append-only, immutable and schema-identity rows are the only reviewed
`TIMESTAMP_EXEMPTIONS`.

Production migration commands source the root-only
`.data/config/database-migration.env`. Each domain migration login owns its
database schema but is never exposed to an application service. Runtime domain
roles have only CONNECT, schema USAGE and table/sequence DML. The cluster admin
URL lives separately in root-only `.data/config/database-admin.env`; neither
secret file is sourced by `run-service.sh`.

## Required implementation

1. Update the row model and public/domain contract if exposed.
2. Add an explicit idempotent migration that accepts only the exact previous or
   target schema shape; do not hide migration in repository initialization.
3. Supply a server default for new non-null columns so an existing populated
   table upgrades safely.
4. Backfill derived values in the same controlled migration before code relies
   on them.
5. Handle both SQLite tests and PostgreSQL syntax/types explicitly. Do not
   assume timestamp timezone metadata is identical.
6. Add indexes with `IF NOT EXISTS` where supported and verify query predicates.
7. Update the domain schema identity only in the same transaction as the
   additive migration and required backfill.
8. Update data-model documentation to describe the implemented table, not a
   conceptual future table.

Destructive column removal, type narrowing or constraint changes require an
explicit staged migration and rollback/backup plan. Do not hide them inside
startup code without review.

## Tests

- Fresh empty database initialization.
- Upgrade from a database created with the previous schema shape.
- Re-running initialization is idempotent.
- Backfill and defaults are correct for existing rows.
- Relevant Store transaction, owner, idempotency and recovery tests.
- Real isolated PostgreSQL schema when dialect behavior matters.

Before deployment, confirm no migration will block active Turn heartbeats for an
unbounded period.

## Query review

Run `.venv/bin/python tests/audit_database_queries.py` to inventory candidate
calls without SQL text or parameter values. Classify loop, join and aggregate
sites manually. Calls built in helpers or raw SQL need separate review.
Run `.venv/bin/python tests/check_engineering_standards.py --postgres` for
isolated event and thread-summary plans, projection races and budget tests.
Thread summaries use one backward lookup on (thread_id, sequence) per matching
Thread and a primary-key lookup for its latest Turn. Preserve empty threads,
ownership and archive filtering. Allocation expiry locks at most 128 oldest
expired claims per pass. Creation candidates include immutable request data
and are rechecked under the existing Job and allocation locks.
