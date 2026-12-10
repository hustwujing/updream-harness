# Ali Database Standards Migration Evidence

## Result

The authoritative Accounts, Core, Media, Sites and GPU PostgreSQL databases
were migrated in two bounded, idle-window phases on 2026-12-10. PostgreSQL
remains authoritative and no cross-domain foreign keys were introduced.

- DDL conventions and migration: `0959bf5`
- JSONB and upload identity migration: `88aad90`
- All migration commands return `current` on an immediate repeat.
- Both API replicas and both Task Client replicas are healthy after rollout.
- PlatformWorker is active and the API reports zero active Turns.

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
| Accounts | 11 | 72 | 6 | 0 | 0 |
| Core | 58 | 654 | 48 | 0 | 0 |
| Media | 17 | 188 | 13 | 0 | 0 |
| Sites | 13 | 117 | 6 | 0 | 0 |
| GPU | 3 | 28 | 4 | 0 | 0 |
| Total | 102 | 1059 | 77 | 0 | 0 |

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

## Selected Releases

- API: `89db32e1f9964fad96b0732fa78b7a0afe3e77fbd323c8dda59067ffd2ecbb05`
- PlatformWorker: `9e50a93f8a5911d99a3b57f5f192d3d8b41f2501c1dd15b042fa5fa66e561bb7`
- TaskProjector: `fa51330d2cd15945bcd57f35544c962c046145dd3e666cf569054d94c52a58cb`
- Task Client: `62c1f87df24bf948b420e84596f55be222212515c303f969d5bc84175598add0`
- Sandbox Gateway: `aeb16fede8e2bee14dd920bb79d2afbaf6c31ac5958442362afe17ab49244db2`
- JobWorker: `8e35e2bb4b4954512afcae6c538bb003214f07c6582a90f8ba5a3212d48eeda6`
- AllocationWorker: `3b79af3e5ea282a1e2e70b2b38a3e8625e4b79bee0031a13fb25f75ae2b33f4c`
- ControlledWorker: `454fa4bb392202ed4dda7c0dadfc7ce65a1011ada9ab8f3202a59204e20afaa9`
- MediaWorker: `1fc38c1984171042952be93f04ac3af5fc1568a884ec0c58d4914f2ca77dda22`
- SiteWorker: `a3a9098d5ece064f1517918fbe3a188325fdaf304d428eff5751f30c4f0d1daa`
- GPU Scheduler: `473fe4d2103dbf35d0ca8c23721008d6474a84c0333b51969ccbbe23364255e5`
