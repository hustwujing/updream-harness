"""Explicit migration for the previously unversioned GPU authority."""
from types import SimpleNamespace

from sqlalchemy import inspect,select,text,update

from sandbox_harness.common.db.jsonb_migration import (
    migrate_postgresql_json_columns,previous_json_text_shape)
from sandbox_harness.common.db.models import SCHEMA_INITIALIZATION_LOCK_ID,canonical_digest
from sandbox_harness.common.db.schema_conventions_migration import (
    _postgresql_conventions,_sqlite_indexes,legacy_convention_shape)
from .repository import GPUBase,GPURepository,GPUReservationRow,GPUSchemaIdentity


async def migrate_gpu_schema(database_url:str)->bool:
    repository=GPURepository(database_url)
    previous_json=previous_json_text_shape(repository)
    legacy=legacy_convention_shape(SimpleNamespace(shape=previous_json,
        engine=repository.engine,tables=repository.tables))
    legacy.pop(GPUSchemaIdentity.__tablename__)
    legacy_tables={name:table for name,table in repository.tables.items()
        if name!=GPUSchemaIdentity.__tablename__}
    try:
        async with repository.engine.begin() as connection:
            if connection.dialect.name=='postgresql':
                await connection.execute(text('SELECT pg_advisory_xact_lock(:id)'),
                    {'id':SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name=='sqlite':await connection.exec_driver_sql('BEGIN IMMEDIATE')
            else:raise RuntimeError('gpu_schema_migration_dialect_invalid')
            existing=await connection.run_sync(lambda value:set(inspect(value).get_table_names()))
            if GPUSchemaIdentity.__tablename__ in existing:
                identity=(await connection.execute(select(GPUSchemaIdentity.__table__))).mappings().all()
                if (len(identity)==1 and identity[0]['version']==repository.schema_version
                        and identity[0]['schema_digest']==repository.schema_digest):
                    await connection.run_sync(repository._check_shape);return False
                if (len(identity)!=1 or identity[0]['version']!=repository.schema_version
                        or identity[0]['schema_digest']!=canonical_digest(previous_json)):
                    raise RuntimeError('gpu_schema_migration_identity_invalid')
                await connection.run_sync(repository._check_shape,previous_json)
                active=await connection.scalar(select(GPUReservationRow.id).where(
                    GPUReservationRow.state.in_(['reserved','running'])).limit(1))
                if active:raise RuntimeError('gpu_schema_migration_active_reservations')
                if connection.dialect.name=='postgresql':
                    await migrate_postgresql_json_columns(connection,repository.tables)
                await connection.execute(update(GPUSchemaIdentity.__table__).where(
                    GPUSchemaIdentity.id==1).values(schema_digest=repository.schema_digest))
                await connection.run_sync(repository._check_shape);return True
            await connection.run_sync(repository._check_shape,legacy)
            active=await connection.scalar(select(GPUReservationRow.id).where(
                GPUReservationRow.state.in_(['reserved','running'])).limit(1))
            if active:raise RuntimeError('gpu_schema_migration_active_reservations')
            adapter=SimpleNamespace(tables=legacy_tables)
            if connection.dialect.name=='postgresql':
                await _postgresql_conventions(connection,adapter)
            else:await _sqlite_indexes(connection,adapter)
            if connection.dialect.name=='postgresql':
                await migrate_postgresql_json_columns(connection,legacy_tables)
            await connection.run_sync(lambda value:GPUBase.metadata.create_all(value,
                tables=[GPUSchemaIdentity.__table__]))
            await connection.execute(GPUSchemaIdentity.__table__.insert().values(
                id=1,version=repository.schema_version,schema_digest=repository.schema_digest))
            await connection.run_sync(repository._check_shape)
            return True
    finally:await repository.close()
