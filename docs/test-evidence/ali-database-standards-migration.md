# Ali Database Standards Migration Evidence

## Result

The authoritative Accounts, Core, Media, Sites and GPU PostgreSQL databases
were migrated in three bounded maintenance phases on 2026-12-10. PostgreSQL
remains authoritative and no cross-domain foreign keys were introduced.

- DDL conventions and migration: `0959bf5`
- JSONB and upload identity migration: `88aad90`
- Mutable audit timestamps: `5846cf4`
- All migration commands return `current` on an immediate repeat.
- Both API replicas and both Task Client replicas are healthy after rollout.
- PlatformWorker is active and the API reports zero active Turns.

The follow-up hardening applies one shared `updated_at` update default to every
mutable metadata table and separates each runtime DML role from its schema
owner. Cluster administration and migration credentials are held in distinct
root-only files rather than the service-readable platform environment.

Follow-up revision `5623413` passed the full Python gate with 1925 passed, 27
environment skips and zero failures in 456.26 seconds. In production, all five
runtime roles own zero tables and have neither database nor public-schema CREATE
authority; a real CREATE TABLE attempt was denied for every role. All five
root-held migration owners returned `current` for their schema checks. The
service account cannot read either privileged configuration file, and
`platform.env` no longer contains the cluster-admin URL.

XDB07 then passed in 0.538 seconds using the restricted Core and Media runtime
roles: three concurrent commands produced three exact receipts, three Drafts
and zero duplicates. Evidence:
`.data/evidence/database-role-hardening-XDB07-5623413.json`.

## Pre-launch Version 2 Baseline

Revision `cd1acd8` deliberately drops compatibility with earlier test schemas.
The five prior databases were backed up under
`.data/backups/pre-schema-v2-20261210T045930Z`; its manifest records the source
revision, exact byte sizes and SHA-256 for all five non-empty custom-format
dumps. The public schemas were then rebuilt through the root-held owners.

Every business authority now contains `schema_migrations`; GPU contains
`gpu_schema_migrations`. Their first row records schema version 2 and the exact
fresh-baseline digest. Stable protocol states and critical numeric bounds have
database CHECK constraints. Generated fallback comments now identify the owning
table and durable value rather than emitting `字段`/`持久化记录` placeholders.
The final physical audit found zero missing column comments.

PlatformWorker owns bounded receipt retention: acknowledged Outbox commands are
kept seven days, Inbox idempotency receipts fourteen days, scans run every 300
seconds and each domain deletes at most 500 rows of each kind per transaction.
All four settings are documented configuration fields. The Inbox window must
remain greater than the Outbox window.

The full Python gate passed 1926 tests with 27 environment skips and zero
failures in 449.81 seconds. XDB07 passed on the empty version-2 production
baseline in 0.505 seconds with three exact concurrent receipts and zero
duplicates; evidence is `.data/evidence/schema-v2-XDB07-cd1acd8.json`.

## Engineering Follow-Up 1–9

Revision `4f67216` completes the requested engineering items 1–9:

- Inbox cleanup retains the newest exact receipt in every ordered stream and
  deletes only older receipts whose successor proves durable source progress.
- Dedicated Outbox/Inbox retention indexes, row-count metrics, bounded batches
  and a configurable 100,000-row warning provide capacity governance.
- All 62 state/status/phase/kind/type columns are CHECK-covered: stable domains
  use exact enumerations and extensible labels use one strict identifier format.
- Critical counters, sizes, versions, sequences and resource quantities have
  nonnegative or bounded database checks.
- The transactional migration runner enforces contiguous versions, exact
  predecessor identity, advisory locking and atomic identity/history commits
  for all business domains and GPU.
- Pre-version-2 compatibility migration modules, tools, ownership entries and
  tests were removed.
- All 83 tables have explicit business-purpose documentation; column fallback
  comments now describe IDs, timestamps, JSON snapshots, state, units and the
  owning entity instead of placeholder wording.
- Real PostgreSQL tests cover the version-2 constraints/index/history contract
  and the owner/runtime DDL boundary. Temporary databases and roles are removed.

The final physical CHECK totals are Accounts 16, Core 119, Media 35, Sites 27
and GPU 4. Every column remains commented, runtime roles own zero tables and
have no CREATE authority. XDB07 passed in 0.531 seconds with three exact
receipts and zero duplicates; evidence:
`.data/evidence/database-engineering-1-9-XDB07-4f67216.json`.
The final current-revision Python gate passed 1923 tests with 29 environment
skips and zero failures in 448.54 seconds.

## Implemented Standards

- Every table and column has a PostgreSQL comment.
- Primary, unique and check constraints use bounded deterministic `pk_`, `uk_`
  and `ck_` names; ordinary indexes use `idx_` names.
- Required scalar and timestamp defaults are owned by PostgreSQL where the
  SQLAlchemy model declares a scalar default.
- Stable state/kind domains have database CHECK constraints.
- Structured `*_json` values use PostgreSQL JSONB while the application
  boundary retains canonical JSON strings. SQLite tests retain canonical TEXT.
- The upload ownership row uses a deterministic fixed-width `id` primary key;
  unbounded `object_ref` is no longer part of a PostgreSQL primary key.
- GPU schema initialization is digest-gated and fails closed on drift instead
  of silently relying on `create_all()`.
- Tables without the generic `created_at`/`updated_at` pair have an explicit,
  tested append-only, immutable-row or schema-identity exemption. Mutable rows
  are not exempt.
- Five redundant indexes were removed. The task-retention and ordered-domain-
  outbox access paths gained explicit composite indexes.

## Production Schema Audit

| Domain | Tables | Columns | JSONB | Missing table comments | Missing column comments |
| --- | ---: | ---: | ---: | ---: | ---: |
| Accounts | 11 | 83 | 6 | 0 | 0 |
| Core | 58 | 676 | 48 | 0 | 0 |
| Media | 17 | 197 | 13 | 0 | 0 |
| Sites | 13 | 126 | 6 | 0 | 0 |
| GPU | 3 | 28 | 4 | 0 | 0 |
| Total | 102 | 1110 | 77 | 0 | 0 |

The same audit found zero non-standard constraint names, zero legacy `ix_`
indexes and zero required timestamp columns without a server default. Core
reports the `uploads` primary key as exactly `id`.

## Migration And Runtime Verification

- A disposable PostgreSQL chain exercised legacy conventions, upload identity,
  JSONB conversion and final digest verification before production migration.
- Production migration ran only after Core Turns/Jobs, Media jobs, Site jobs and
  GPU reservations were all idle. Database-consuming services were stopped for
  the bounded DDL window and restarted only after all five authorities matched
  their expected digests.
- A production upload smoke inserted and read an ownership row with a 64-byte
  hexadecimal upload id; the exact test row was then removed.
- Real cross-database case XDB07 completed in 0.518 seconds with exactly three
  media drafts and no duplicate. Its cleanup completed.
- GPU health passed after the schema migration.
- Final phase-one Python gate: 1919 passed, 27 skipped, 0 failed.
- Final phase-two Python gate: 1921 passed, 27 skipped, 0 failed.
- The final schema-convention regression, including exact timestamp-exemption
  coverage, passes independently.

## Mutable Timestamp Follow-Up

The initial exemption review was deliberately tightened after rollout. Eighteen
mutable logical tables gained all 24 missing `created_at`/`updated_at` columns;
the shared protocol tables make this 51 physical PostgreSQL columns across the
four business authorities. Existing rows are backfilled with the migration
time, new inserts have PostgreSQL defaults, and service-side SQLAlchemy updates
advance `updated_at`. The exemption registry fell from 37 to 19 tables and now
contains only append-only, immutable or schema-identity records.

The migration was exercised from the exact preceding digest in four disposable
PostgreSQL databases. Accounts added 11 physical columns, Core 22, Media 9 and
Sites 9. Every added column was non-null, defaulted and commented; a historical
Core lifecycle row was backfilled. An immediate repeat returned `current` for
all four domains, and all four temporary databases were removed.

The focused mutable-write gate passed 194 tests, the deployment/module boundary
gate passed 27 tests, and the final full Python gate passed 1922 tests with 27
environment skips and zero failures in 464.97 seconds.

Production retained three unleased `WAITING_USER` Turns and one unleased
`PAUSED` Turn through the maintenance window. Their identities and states were
unchanged after PlatformWorker recovered at leader generation 129. The
migration itself changed Accounts/Core/Media/Sites once and returned `current`
for all four on its immediate repeat. The final physical audit found all 51 new
columns non-null, defaulted and commented, and zero missing column comments
across the four business authorities.

Affected real case XDB07 passed on the deployed timestamp release in 0.514
seconds: all three concurrent Core-to-Media commands returned their exact
receipts, exactly three Drafts existed and duplicate count was zero. Cleanup
removed its Core Thread/Turn and Media Drafts; its eight retained lifecycle
Outbox receipts were all acknowledged. Evidence:
`.data/evidence/audit-timestamps-XDB07-5846cf4.json`.

## Selected Releases

- API: `14a28fc9439bf7d9a9fed8243724967c2c81657bf6c7e5835887c0d2a4c12732`
- PlatformWorker: `9e637d5f8a16ea7fe704b870efbc87bd19b22f2cd11a4265fe6256aa7e244ded`
- TaskProjector: `ca99796618908d57596c59da52e32954e0dbcda341c7c56ed02b3dd7346e9848`
- Task Client: `62c1f87df24bf948b420e84596f55be222212515c303f969d5bc84175598add0`
- Sandbox Gateway: `d645ed9c6242acd43f8ac27bd4d822b5264923d1e3fcf7bea2785f72a10b45e3`
- JobWorker: `0dc70e3e75386bcf63196bb2ba5ba8910a56567ee8f3b744c5f84e01f6a0ae69`
- AllocationWorker: `2f5ec65b39e6a6d78e6d9663d6b01249eaa609da156903ca1e9cf00f76ad90ff`
- ControlledWorker: `11a64ba230592f8daf7959959217c93a682cc58bb18add6f6e3c97174a8ae06b`
- MediaWorker: `6afc658de7a4a25a05841fb66b7ed6b10db34532054b330cbb9e7612a1eb4c73`
- SiteWorker: `afedfddc449df626152289cb785a1ca218dff34aba6f1852751c553ed120605c`
- GPU Scheduler: `eb6bdf10b4733038062ff99697b8519c900c1cabf99a6a26e0c866b09453208e`
