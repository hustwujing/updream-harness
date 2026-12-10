from datetime import datetime,timezone

import pytest
from sqlalchemy import CheckConstraint,DateTime,UniqueConstraint,select,update
from sqlalchemy.schema import DropIndex

from sandbox_harness.common.db.account_models import AccountBase
from sandbox_harness.common.db.audit_timestamp_migration import (
    migrate_audit_timestamps,previous_audit_timestamp_shape)
from sandbox_harness.common.db.domain_database import (
    DomainBarrier,DomainDatabase,DomainIdentity,ProtocolBase)
from sandbox_harness.common.db.media_models import MediaAuthorityBase
from sandbox_harness.common.db.models import Base,canonical_digest
from sandbox_harness.common.db.ownership_models import OwnershipBase
from sandbox_harness.common.db.schema_conventions import (
    MUTABLE_AUDIT_TIMESTAMP_ADDITIONS,TIMESTAMP_EXEMPTIONS,apply_metadata_conventions)
from sandbox_harness.common.db.schema_conventions_migration import (
    legacy_convention_shape,migrate_schema_conventions)
from sandbox_harness.common.db.upload_identity_migration import (
    migrate_upload_identity,previous_upload_identity_shape)
from sandbox_harness.services.gpu_scheduler.repository import GPUBase


def test_every_fresh_table_and_column_is_documented_and_explicitly_named():
    timestamp_exemptions=set()
    mutable_tables={}
    for metadata in (Base.metadata,AccountBase.metadata,OwnershipBase.metadata,
                     MediaAuthorityBase.metadata,ProtocolBase.metadata,GPUBase.metadata):
        apply_metadata_conventions(metadata)
        for table in metadata.tables.values():
            mutable_tables[table.name]=table
            assert table.comment
            assert all(column.comment for column in table.columns)
            assert "持久化记录" not in table.comment
            assert all(not column.comment.endswith(" 字段") for column in table.columns)
            assert table.primary_key.name and table.primary_key.name.startswith("pk_")
            assert all(constraint.name and constraint.name.startswith("uk_")
                for constraint in table.constraints if isinstance(constraint,UniqueConstraint))
            assert all(constraint.name and constraint.name.startswith("ck_")
                for constraint in table.constraints if isinstance(constraint,CheckConstraint))
            assert all(index.name.startswith("idx_") for index in table.indexes)
            assert all(column.server_default is not None for column in table.columns
                if isinstance(column.type,DateTime) and not column.nullable and not column.primary_key)
            if "created_at" not in table.c or "updated_at" not in table.c:
                timestamp_exemptions.add(table.name)
            if "updated_at" in table.c:
                assert table.c.updated_at.onupdate is not None
    assert timestamp_exemptions==set(TIMESTAMP_EXEMPTIONS)
    assert all(reason.strip() for reason in TIMESTAMP_EXEMPTIONS.values())
    for table_name in MUTABLE_AUDIT_TIMESTAMP_ADDITIONS:
        table=mutable_tables[table_name]
        assert {"created_at","updated_at"}<=set(table.c.keys())


async def test_schema_convention_migration_is_exact_and_idempotent_on_sqlite(tmp_path):
    url="sqlite+aiosqlite:///"+str(tmp_path/"core.db")
    database=DomainDatabase("core",url);await database.initialize()
    legacy=legacy_convention_shape(database)
    try:
        async with database.engine.begin() as connection:
            for table_name,table in database.tables.items():
                for index in list(table.indexes):
                    await connection.execute(DropIndex(index))
                for name,columns,unique in legacy[table_name]["indexes"]:
                    await connection.exec_driver_sql("CREATE "+("UNIQUE " if unique else "")+
                        f'INDEX "{name}" ON "{table_name}" ('+
                        ",".join(f'"{column}"' for column in columns)+")")
            await connection.execute(update(DomainIdentity.__table__).where(
                DomainIdentity.id==1).values(schema_digest=canonical_digest(legacy)))
    finally:await database.close()
    assert await migrate_schema_conventions("core",url)
    assert not await migrate_schema_conventions("core",url)


async def test_upload_identity_migration_replaces_large_composite_primary_key(tmp_path):
    url="sqlite+aiosqlite:///"+str(tmp_path/"uploads.db")
    database=DomainDatabase("core",url);await database.initialize()
    previous=previous_upload_identity_shape(database)
    try:
        async with database.engine.begin() as connection:
            await connection.exec_driver_sql("DROP TABLE uploads")
            await connection.exec_driver_sql("CREATE TABLE uploads (owner_id VARCHAR(64) NOT NULL, "
                "object_ref TEXT NOT NULL, sha256 VARCHAR(64) NOT NULL, size INTEGER NOT NULL, "
                "name VARCHAR(255) NOT NULL, mime VARCHAR(200) NOT NULL, created_at DATETIME NOT NULL, "
                "PRIMARY KEY (owner_id,object_ref))")
            await connection.exec_driver_sql("INSERT INTO uploads VALUES "
                "('owner','sha256:abc','abc',3,'a.bin','application/octet-stream',CURRENT_TIMESTAMP)")
            await connection.execute(update(DomainIdentity.__table__).where(
                DomainIdentity.id==1).values(schema_digest=canonical_digest(previous)))
    finally:await database.close()
    assert await migrate_upload_identity(url)
    assert not await migrate_upload_identity(url)
    database=DomainDatabase("core",url)
    try:
        await database.initialize()
        async with database.engine.connect() as connection:
            row=(await connection.exec_driver_sql(
                "SELECT id,owner_id,object_ref FROM uploads")).one()
            assert len(row.id)==64 and row.owner_id=="owner" and row.object_ref=="sha256:abc"
    finally:await database.close()


async def test_audit_timestamp_migration_backfills_mutable_rows_and_is_idempotent(tmp_path):
    for domain in ("accounts","core","media","sites"):
        url="sqlite+aiosqlite:///"+str(tmp_path/f"{domain}-audit.db")
        database=DomainDatabase(domain,url);await database.initialize()
        previous=previous_audit_timestamp_shape(database)
        try:
            async with database.engine.begin() as connection:
                for table_name,column_names in MUTABLE_AUDIT_TIMESTAMP_ADDITIONS.items():
                    if table_name not in database.tables:continue
                    for column_name in reversed(column_names):
                        await connection.exec_driver_sql(
                            f'ALTER TABLE "{table_name}" DROP COLUMN "{column_name}"')
                await connection.execute(update(DomainIdentity.__table__).where(
                    DomainIdentity.id==1).values(schema_digest=canonical_digest(previous)))
                if domain=="core":
                    await connection.exec_driver_sql("INSERT INTO domain_barriers "
                        "(id,proposal_json,state,error_code) VALUES ('legacy','{}','open','')")
                    await connection.exec_driver_sql("INSERT INTO turns "
                        "(id,thread_id,idempotency_key,message,public_message,harness,model,"
                        "reasoning_level,reasoning_effort,delivery_mode,state,created_at,updated_at) "
                        "VALUES ('active','thread','key','message','message','codex','model',"
                        "'medium','medium','fresh','RUNNING',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)")
        finally:await database.close()
        if domain=="core":
            with pytest.raises(RuntimeError,match="audit_timestamp_migration_active_core_work"):
                await migrate_audit_timestamps(domain,url)
            database=DomainDatabase(domain,url)
            try:
                async with database.engine.begin() as connection:
                    await connection.exec_driver_sql(
                        "UPDATE turns SET state='WAITING_USER' WHERE id='active'")
            finally:await database.close()
        assert await migrate_audit_timestamps(domain,url)
        assert not await migrate_audit_timestamps(domain,url)
        database=DomainDatabase(domain,url)
        try:
            await database.initialize()
            if domain=="core":
                async with database.transaction() as session:
                    legacy=await session.get(DomainBarrier,"legacy")
                    assert legacy.created_at is not None and legacy.updated_at is not None
                    old=datetime(2000,1,1,tzinfo=timezone.utc)
                    session.add(DomainBarrier(id="updates",proposal_json="{}",state="open",
                        error_code="",created_at=old,updated_at=old))
                async with database.transaction() as session:
                    await session.execute(update(DomainBarrier).where(
                        DomainBarrier.id=="updates").values(state="closed"))
                async with database.connections() as session:
                    changed=await session.scalar(select(DomainBarrier).where(
                        DomainBarrier.id=="updates"))
                    assert changed.updated_at.year>2000
        finally:await database.close()
