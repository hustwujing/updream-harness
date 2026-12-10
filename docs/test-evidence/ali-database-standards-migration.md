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

- API: `9713a563fac486c8cbfc207fd8d2fc67a3370ebe413676ecddc632cfdd6002a2`
- PlatformWorker: `18243678023f75837a9fc286d56c97d2798f14c0cae03b57f2b047a180553769`
- TaskProjector: `d8adbc17ec627c065e0fce48a3b98d6644228c111845d585df125a72dab69e5e`
- Task Client: `62c1f87df24bf948b420e84596f55be222212515c303f969d5bc84175598add0`
- Sandbox Gateway: `bcf32ec0797648f8397b06cd1cc0608119368c1f53a325a491a49e5b3fd936aa`
- JobWorker: `2d76bd38401bcfbe467f648efd04b6d4297c4c3d2b5f1f9a10d1cb521e158033`
- AllocationWorker: `2996126ec870c88a608ef548f47868fd4d9df4a9c3ebe5053740302e7e846f2e`
- ControlledWorker: `9670022ecec6e15e5bfdc2002b5b09b7c541246ec959b6d7d0e270eef7cbd6a4`
- MediaWorker: `26cdd1b7e0115c0af2337c5151dce1fd235cd4cb124ac022aa68212fa7fb1039`
- SiteWorker: `fe1868052a17aa87a919450df552f0568f22b8f57649480d1915c475bcd079a7`
- GPU Scheduler: `473fe4d2103dbf35d0ca8c23721008d6474a84c0333b51969ccbbe23364255e5`
