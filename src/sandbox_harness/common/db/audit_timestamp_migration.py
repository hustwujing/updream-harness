"""Add generic audit timestamps to every mutable authoritative row."""
from __future__ import annotations

from copy import deepcopy

from sqlalchemy import inspect,or_,select,text,update
from sqlalchemy.schema import SetColumnComment

from sandbox_harness.common.contracts.domain import TERMINAL
from sandbox_harness.common.contracts.job_contracts import TERMINAL_JOB_STATES
from .domain_database import DomainDatabase,DomainIdentity
from .models import JobRow,SCHEMA_INITIALIZATION_LOCK_ID,TurnRow,canonical_digest
from .schema_conventions import MUTABLE_AUDIT_TIMESTAMP_ADDITIONS
from .schema_conventions_migration import _assert_idle,_quoted


def previous_audit_timestamp_shape(database):
    shape=deepcopy(database.shape)
    for table_name,column_names in MUTABLE_AUDIT_TIMESTAMP_ADDITIONS.items():
        if table_name not in shape:continue
        for column_name in column_names:
            if column_name not in shape[table_name]["columns"]:
                raise RuntimeError(f"audit_timestamp_target_missing:{table_name}.{column_name}")
            shape[table_name]["columns"].pop(column_name)
    return shape


def _affected_tables(database):
    return [(database.tables[name],columns)
        for name,columns in MUTABLE_AUDIT_TIMESTAMP_ADDITIONS.items()
        if name in database.tables]


async def _postgresql_add_columns(connection,database):
    for table,column_names in _affected_tables(database):
        quoted_table=_quoted(connection,table.name)
        for column_name in column_names:
            column=table.c[column_name]
            sql_type=column.type.compile(dialect=connection.dialect)
            await connection.exec_driver_sql(f"ALTER TABLE {quoted_table} ADD COLUMN "
                f"{_quoted(connection,column_name)} {sql_type} NOT NULL DEFAULT CURRENT_TIMESTAMP")
            await connection.execute(SetColumnComment(column))


async def _sqlite_rebuild_tables(connection,database,previous):
    for table,column_names in _affected_tables(database):
        legacy_name=table.name+"__audit_legacy"
        existing=await connection.run_sync(lambda sync:set(inspect(sync).get_table_names()))
        if legacy_name in existing:raise RuntimeError("audit_timestamp_legacy_table_present")
        indexes=await connection.run_sync(lambda sync,name=table.name:inspect(sync).get_indexes(name))
        await connection.exec_driver_sql(f"ALTER TABLE {_quoted(connection,table.name)} RENAME TO "
            f"{_quoted(connection,legacy_name)}")
        for index in indexes:
            if index.get("name"):
                await connection.exec_driver_sql(f"DROP INDEX {_quoted(connection,index['name'])}")
        await connection.run_sync(lambda sync,value=table:value.create(sync))
        old_columns=list(previous[table.name]["columns"])
        target_columns=old_columns+list(column_names)
        quoted_target=",".join(_quoted(connection,name) for name in target_columns)
        selected=",".join([*(_quoted(connection,name) for name in old_columns),
            *("CURRENT_TIMESTAMP" for _ in column_names)])
        await connection.exec_driver_sql(f"INSERT INTO {_quoted(connection,table.name)} "
            f"({quoted_target}) SELECT {selected} FROM {_quoted(connection,legacy_name)}")
        await connection.exec_driver_sql(f"DROP TABLE {_quoted(connection,legacy_name)}")


async def _assert_audit_migration_safe(connection,domain):
    if domain!="core":
        await _assert_idle(connection,domain);return
    # WAITING_USER and PAUSED have no executing Runtime or lease. Preserving
    # them across this additive migration is safer than forcing user work to a
    # terminal state solely for maintenance.
    active_turn=await connection.scalar(select(TurnRow.id).where(
        TurnRow.state.not_in([state.value for state in TERMINAL]),
        or_(TurnRow.state.not_in(["WAITING_USER","PAUSED"]),TurnRow.lease_owner!="")
    ).limit(1))
    active_job=await connection.scalar(select(JobRow.id).where(JobRow.state.not_in(
        [state.value for state in TERMINAL_JOB_STATES])).limit(1))
    if active_turn or active_job:
        raise RuntimeError("audit_timestamp_migration_active_core_work")


async def migrate_audit_timestamps(domain:str,database_url:str)->bool:
    database=DomainDatabase(domain,database_url);previous=previous_audit_timestamp_shape(database)
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name=="postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                    {"id":SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name=="sqlite":
                await connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:raise RuntimeError("audit_timestamp_migration_dialect_invalid")
            identity=(await connection.execute(select(DomainIdentity.id,DomainIdentity.domain,
                DomainIdentity.version,DomainIdentity.schema_digest))).mappings().all()
            if len(identity)!=1 or identity[0]["domain"]!=domain:
                raise RuntimeError("audit_timestamp_migration_identity_invalid")
            if identity[0]["schema_digest"]==database.schema_digest:
                await connection.run_sync(database._check_shape);return False
            if identity[0]["schema_digest"]!=canonical_digest(previous):
                raise RuntimeError("audit_timestamp_migration_schema_unknown")
            await connection.run_sync(database._check_shape,previous)
            await _assert_audit_migration_safe(connection,domain)
            if connection.dialect.name=="postgresql":
                await _postgresql_add_columns(connection,database)
            else:
                await _sqlite_rebuild_tables(connection,database,previous)
            await connection.run_sync(database._check_shape)
            await connection.execute(update(DomainIdentity.__table__).where(
                DomainIdentity.id==1).values(schema_digest=database.schema_digest))
            return True
    finally:await database.close()
