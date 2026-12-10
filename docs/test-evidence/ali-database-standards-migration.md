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

- API: `335ce6737026249e7fef07f023dc699173f09862280251eb6e31ef8f339af29d`
- PlatformWorker: `8cff56b2f7fbb3961316e402f4ba5f62e023faa17d105455ab823d0f06a21eae`
- TaskProjector: `68f44abe8feb52b001bd96529f0e01ef142a3f7204a90cdfe900b01c4810a5ed`
- Task Client: `62c1f87df24bf948b420e84596f55be222212515c303f969d5bc84175598add0`
- Sandbox Gateway: `5a6d6361759bdf161c42fe75a1d55dd8f078022a434872aa7d2cf079b2ea7079`
- JobWorker: `dcca1cec97bc93d1dda736164def551bceae4040666772465cfc56b9f1108053`
- AllocationWorker: `225e3e4760249e45e717e0580efa519c227f4493afe7e8d8c182dd4c059f1ff7`
- ControlledWorker: `4fc72916663cfbabaab4c6e8fc449e185bfb9994d2f6b63a8612b61c7e8b4962`
- MediaWorker: `11acefd79a5add08f1694dba7d14d1cd21f20a9917c683c70a172f5c1f2a6f41`
- SiteWorker: `886bfcd178b5fd71cd54209cd76ecfb5af68d24008994c06c76aec7f3607d2de`
- GPU Scheduler: `473fe4d2103dbf35d0ca8c23721008d6474a84c0333b51969ccbbe23364255e5`
