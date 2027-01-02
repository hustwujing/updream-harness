import pytest
from sqlalchemy import text

from sandbox_harness.common.db.domain_database import DomainDatabase
from sandbox_harness.common.db.migration_runner import MigrationStep,apply_domain_migrations


async def test_migration_runner_requires_contiguous_identity_and_is_idempotent(tmp_path):
    url="sqlite+aiosqlite:///"+str(tmp_path/"migration.db")
    database=DomainDatabase("core",url);await database.initialize();await database.close()
    async def apply(connection):
        await connection.execute(text("CREATE TABLE migration_probe(id INTEGER PRIMARY KEY)"))
    step=MigrationStep(5,"f"*64,"probe",apply)
    assert await apply_domain_migrations(url,"core",(step,))==(5,)
    assert await apply_domain_migrations(url,"core",(step,))==()
    conflict=MigrationStep(5,"e"*64,"probe",apply)
    with pytest.raises(RuntimeError,match="schema_migration_identity_conflict"):
        await apply_domain_migrations(url,"core",(conflict,))


async def test_media_v5_upgrades_populated_v4_and_reopens(tmp_path, monkeypatch):
    import os
    from sqlalchemy import inspect, select
    from sqlalchemy.exc import DBAPIError
    from sandbox_harness.common.contracts.domain import now
    from sandbox_harness.common.db.models import MediaBatchRow
    from sandbox_harness.common.db.media_status_migration import V4_DIGEST, V5_DIGEST

    url = os.getenv("MEDIA_WIDTH_TEST_POSTGRES_URL") or "sqlite+aiosqlite:///" + str(tmp_path/"media.db")
    with monkeypatch.context() as patch:
        patch.setattr(MediaBatchRow.status.type, "length", 20)
        old = DomainDatabase("media", url)
        old.schema_version = 4
        dialect = old.engine.dialect.name
        assert old.schema_digest == V4_DIGEST[dialect]
        try:
            await old.initialize()
            async with old.transaction() as session:
                for status in ["waiting_resume", "sealed", "continued"]:
                    session.add(MediaBatchRow(turn_id=status, thread_id="thread", owner_id="owner",
                        status=status, attempt_count=3, created_at=now(), updated_at=now()))
        finally:
            await old.close()
    new = DomainDatabase("media", url)
    try:
        assert new.schema_digest == V5_DIGEST[dialect]
        with pytest.raises(RuntimeError, match="database_schema_mismatch"):
            await new.initialize()
        assert await apply_domain_migrations(url, "media") == (5,)
        assert await apply_domain_migrations(url, "media") == ()
        await new.initialize()
        async with new.engine.begin() as connection:
            columns = await connection.run_sync(lambda c: inspect(c).get_columns("media_batches"))
            assert next(c for c in columns if c["name"]=="status")["type"].length == 64
            rows = await connection.execute(select(MediaBatchRow.status, MediaBatchRow.attempt_count))
            assert dict(rows.all()) == {"waiting_thread_resume":3, "sealed":3, "continued":3}
            await connection.execute(text("UPDATE media_batches SET status=:code WHERE turn_id='sealed'"),
                                     {"code":"x"*64})
            if dialect == "postgresql":
                with pytest.raises(DBAPIError):
                    async with connection.begin_nested():
                        await connection.execute(text("UPDATE media_batches SET status=:code WHERE turn_id='sealed'"),
                                                 {"code":"x"*65})
    finally:
        await new.close()


async def test_fresh_media_v5_is_current_and_rejects_shape_drift(tmp_path):
    url = "sqlite+aiosqlite:///" + str(tmp_path/"media.db")
    db = DomainDatabase("media", url)
    try:
        await db.initialize()
        assert await apply_domain_migrations(url, "media") == ()
        async with db.engine.begin() as connection:
            await connection.execute(text("ALTER TABLE media_batches ADD COLUMN unexpected INTEGER"))
        with pytest.raises(RuntimeError, match="database_schema_mismatch"):
            await apply_domain_migrations(url, "media")
    finally:
        await db.close()
