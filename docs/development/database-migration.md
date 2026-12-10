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

The pre-launch version-2 baseline is intentionally rebuilt rather than upgraded
from earlier test schemas. `schema_migrations` (and GPU's corresponding table)
records every subsequently applied digest. Compatibility migrations predating
this baseline are not part of the supported deployment path.

Fresh DDL additionally passes through `common/db/schema_conventions.py`: every
table and column is documented, PK/UK/CK/index names are explicit, scalar
application defaults are mirrored as server defaults, and critical state
columns have database CHECK constraints. Existing authorities adopt these
conventions only through `tools/migrate_schema_conventions.py`; the independent
GPU authority uses `tools/migrate_gpu_schema.py` and its own schema identity.
PostgreSQL JSON payloads use the canonical-string compatibility type backed by
JSONB. Existing TEXT payloads migrate through `tools/migrate_jsonb.py` only
after value validation. Core runs `migrate_upload_identity.py` first so the
legacy `uploads(owner_id, object_ref TEXT)` primary key is replaced by a fixed
SHA-256 identity before the JSONB digest transition.
Mutable tables require both generic audit timestamps. Existing authorities run
`tools/migrate_audit_timestamps.py` after the JSONB/upload migrations; it accepts
only the exact preceding digest, backfills both values with the migration time,
adds non-null PostgreSQL defaults and updates the domain identity atomically.
Core rejects queued/running/cleanup work and every nonterminal Job. An unleased
`WAITING_USER` or `PAUSED` Turn may remain durable across this additive migration
without being cancelled or forced terminal.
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
