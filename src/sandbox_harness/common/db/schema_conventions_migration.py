"""Idempotent migration from the legacy SQLAlchemy DDL to shared conventions."""
from __future__ import annotations

from copy import deepcopy

from sqlalchemy import CheckConstraint,UniqueConstraint,inspect,select,text,update
from sqlalchemy.schema import CreateIndex,SetColumnComment,SetTableComment

from sandbox_harness.common.contracts.domain import TERMINAL
from sandbox_harness.common.contracts.job_contracts import TERMINAL_JOB_STATES
from .domain_database import DomainDatabase,DomainIdentity
from .models import (JobRow,MediaJobRow,SCHEMA_INITIALIZATION_LOCK_ID,
                     SiteDeployJobRow,TurnRow,canonical_digest)
from .schema_conventions import ADDITIONAL_INDEXES,CanonicalJSONString,REDUNDANT_INDEXES


def legacy_convention_shape(database:DomainDatabase):
    shape=deepcopy(database.shape)
    for table_name,table in shape.items():
        table.pop("checks",None)
        if database.engine.dialect.name=="postgresql":
            source=database.tables[table_name]
            for column in source.columns:
                if isinstance(column.type,CanonicalJSONString):
                    _,nullable,primary=table["columns"][column.name]
                    table["columns"][column.name]=({"type":"String"},nullable,primary)
        indexes=[]
        for name,columns,unique in table["indexes"]:
            if any(name==added for added,_ in ADDITIONAL_INDEXES.get(table_name,())):
                continue
            legacy=("ix_"+name[4:] if name.startswith("idx_") else name)
            indexes.append((legacy,columns,unique))
        for redundant_table,columns in REDUNDANT_INDEXES:
            if redundant_table==table_name:
                candidate=("ix_"+table_name+"_"+"_".join(columns),columns,False)
                if candidate not in indexes:indexes.append(candidate)
        table["indexes"]=sorted(indexes)
    return shape


def _quoted(connection,value):return connection.dialect.identifier_preparer.quote(value)


async def _assert_idle(connection,domain):
    if domain=="core":
        active_turn=await connection.scalar(select(TurnRow.id).where(TurnRow.state.not_in(
            [state.value for state in TERMINAL])).limit(1))
        active_job=await connection.scalar(select(JobRow.id).where(JobRow.state.not_in(
            [state.value for state in TERMINAL_JOB_STATES])).limit(1))
        if active_turn or active_job:raise RuntimeError("schema_conventions_migration_active_core_work")
    elif domain=="media":
        active=await connection.scalar(select(MediaJobRow.id).where(MediaJobRow.status.not_in(
            ["succeeded","failed","cancelled","unknown"])).limit(1))
        if active:raise RuntimeError("schema_conventions_migration_active_media_work")
    elif domain=="sites":
        active=await connection.scalar(select(SiteDeployJobRow.id).where(
            SiteDeployJobRow.status.not_in(["succeeded","failed","cancelled","retry_exhausted"])
            ).limit(1))
        if active:raise RuntimeError("schema_conventions_migration_active_site_work")


async def _postgresql_conventions(connection,database):
    for table_name,table in database.tables.items():
        snapshot=await connection.run_sync(lambda sync,name=table_name:{
            "primary":inspect(sync).get_pk_constraint(name),
            "unique":inspect(sync).get_unique_constraints(name),
            "checks":inspect(sync).get_check_constraints(name),
            "indexes":inspect(sync).get_indexes(name)})
        quoted_table=_quoted(connection,table_name)
        await connection.execute(SetTableComment(table))
        for column in table.columns:
            await connection.execute(SetColumnComment(column))
            if column.server_default is not None:
                compiler=connection.dialect.ddl_compiler(connection.dialect,None)
                default=compiler.get_column_default_string(column)
                await connection.exec_driver_sql(
                    f"ALTER TABLE {quoted_table} ALTER COLUMN {_quoted(connection,column.name)} "
                    f"SET DEFAULT {default}")
        primary=snapshot["primary"]
        target_pk=table.primary_key.name
        if primary.get("name") and target_pk and primary["name"]!=target_pk:
            await connection.exec_driver_sql(f"ALTER TABLE {quoted_table} RENAME CONSTRAINT "
                f"{_quoted(connection,primary['name'])} TO {_quoted(connection,target_pk)}")
        target_unique={tuple(column.name for column in constraint.columns):constraint.name
            for constraint in table.constraints if isinstance(constraint,UniqueConstraint)}
        for current in snapshot["unique"]:
            columns=tuple(current["column_names"]);target=target_unique.get(columns)
            if target and current.get("name")!=target:
                await connection.exec_driver_sql(f"ALTER TABLE {quoted_table} RENAME CONSTRAINT "
                    f"{_quoted(connection,current['name'])} TO {_quoted(connection,target)}")
        current_checks={value["name"] for value in snapshot["checks"]}
        for constraint in table.constraints:
            if not isinstance(constraint,CheckConstraint) or constraint.name in current_checks:continue
            expression=str(constraint.sqltext.compile(
                dialect=connection.dialect,
                compile_kwargs={"literal_binds":True,"include_table":False}))
            await connection.exec_driver_sql(f"ALTER TABLE {quoted_table} ADD CONSTRAINT "
                f"{_quoted(connection,constraint.name)} CHECK ({expression}) NOT VALID")
            await connection.exec_driver_sql(f"ALTER TABLE {quoted_table} VALIDATE CONSTRAINT "
                f"{_quoted(connection,constraint.name)}")
        current_indexes={tuple(value["column_names"]):(value["name"],bool(value["unique"]))
            for value in snapshot["indexes"] if not value.get("duplicates_constraint")}
        target_indexes={tuple(column.name for column in index.columns):(index.name,bool(index.unique),index)
            for index in table.indexes}
        for columns,(name,unique) in current_indexes.items():
            target=target_indexes.get(columns)
            if target and target[1]==unique:
                if name!=target[0]:
                    await connection.exec_driver_sql(f"ALTER INDEX {_quoted(connection,name)} "
                        f"RENAME TO {_quoted(connection,target[0])}")
            elif name:
                await connection.exec_driver_sql(f"DROP INDEX {_quoted(connection,name)}")
        for columns,(name,unique,index) in target_indexes.items():
            if columns not in current_indexes:
                await connection.execute(CreateIndex(index))


async def _sqlite_indexes(connection,database):
    for table_name,table in database.tables.items():
        rows=await connection.run_sync(lambda sync,name=table_name:inspect(sync).get_indexes(name))
        current={value["name"]:value for value in rows
            if not value.get("duplicates_constraint")}
        target={index.name:index for index in table.indexes}
        for name in current:
            if name not in target:await connection.exec_driver_sql(f'DROP INDEX "{name}"')
        for name,index in target.items():
            if name not in current:await connection.execute(CreateIndex(index))


async def migrate_schema_conventions(domain:str,database_url:str)->bool:
    database=DomainDatabase(domain,database_url);legacy=legacy_convention_shape(database)
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name=="postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                    {"id":SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name=="sqlite":await connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:raise RuntimeError("schema_conventions_migration_dialect_invalid")
            identity=(await connection.execute(select(DomainIdentity.__table__))).mappings().all()
            if len(identity)!=1 or identity[0]["domain"]!=domain:
                raise RuntimeError("schema_conventions_migration_identity_invalid")
            if identity[0]["schema_digest"]==database.schema_digest:
                await connection.run_sync(database._check_shape);return False
            if identity[0]["schema_digest"]!=canonical_digest(legacy):
                raise RuntimeError("schema_conventions_migration_schema_unknown")
            await connection.run_sync(database._check_shape,legacy)
            await _assert_idle(connection,domain)
            if connection.dialect.name=="postgresql":
                await _postgresql_conventions(connection,database)
                from .jsonb_migration import migrate_postgresql_json_columns
                await migrate_postgresql_json_columns(connection,database.tables)
            else:await _sqlite_indexes(connection,database)
            await connection.run_sync(database._check_shape)
            await connection.execute(update(DomainIdentity.__table__).where(
                DomainIdentity.id==1).values(schema_digest=database.schema_digest))
            return True
    finally:await database.close()
