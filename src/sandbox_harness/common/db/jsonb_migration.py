"""Staged PostgreSQL TEXT-to-JSONB migration with canonical string compatibility."""
from __future__ import annotations

from copy import deepcopy

from sqlalchemy import select,text,update

from .domain_database import DomainDatabase,DomainIdentity
from .models import SCHEMA_INITIALIZATION_LOCK_ID,canonical_digest
from .schema_conventions import CanonicalJSONString
from .schema_conventions_migration import _assert_idle,_quoted


def previous_json_text_shape(database):
    shape=deepcopy(database.shape)
    if database.engine.dialect.name!="postgresql":return shape
    for table_name,table in database.tables.items():
        for column in table.columns:
            if not isinstance(column.type,CanonicalJSONString):continue
            _,nullable,primary=shape[table_name]["columns"][column.name]
            shape[table_name]["columns"][column.name]=({"type":"String"},nullable,primary)
    return shape


async def migrate_postgresql_json_columns(connection,tables):
    for table_name,table in tables.items():
        quoted_table=_quoted(connection,table_name)
        for column in table.columns:
            if not isinstance(column.type,CanonicalJSONString):continue
            quoted_column=_quoted(connection,column.name)
            invalid=await connection.scalar(text(
                f"SELECT count(*) FROM {quoted_table} WHERE {quoted_column} IS NOT NULL "
                f"AND {quoted_column} <> '' AND NOT pg_input_is_valid({quoted_column}, 'jsonb')"))
            if invalid:raise RuntimeError(f"jsonb_migration_invalid_value:{table_name}.{column.name}")
            await connection.exec_driver_sql(
                f"ALTER TABLE {quoted_table} ALTER COLUMN {quoted_column} DROP DEFAULT")
            await connection.exec_driver_sql(f"ALTER TABLE {quoted_table} ALTER COLUMN "
                f"{quoted_column} TYPE JSONB USING CASE WHEN {quoted_column} = '' "
                f"THEN '\"\"'::jsonb ELSE {quoted_column}::jsonb END")
            if column.server_default is not None:
                compiler=connection.dialect.ddl_compiler(connection.dialect,None)
                default=compiler.get_column_default_string(column)
                await connection.exec_driver_sql(f"ALTER TABLE {quoted_table} ALTER COLUMN "
                    f"{quoted_column} SET DEFAULT {default}::jsonb")


async def migrate_jsonb(domain,database_url):
    database=DomainDatabase(domain,database_url);previous=previous_json_text_shape(database)
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name=="postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                    {"id":SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name=="sqlite":await connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:raise RuntimeError("jsonb_migration_dialect_invalid")
            identity=(await connection.execute(select(DomainIdentity.__table__))).mappings().all()
            if len(identity)!=1 or identity[0]["domain"]!=domain:
                raise RuntimeError("jsonb_migration_identity_invalid")
            if identity[0]["schema_digest"]==database.schema_digest:
                await connection.run_sync(database._check_shape);return False
            if identity[0]["schema_digest"]!=canonical_digest(previous):
                raise RuntimeError("jsonb_migration_schema_unknown")
            await connection.run_sync(database._check_shape,previous);await _assert_idle(connection,domain)
            if connection.dialect.name=="postgresql":
                await migrate_postgresql_json_columns(connection,database.tables)
            await connection.run_sync(database._check_shape)
            await connection.execute(update(DomainIdentity.__table__).where(
                DomainIdentity.id==1).values(schema_digest=database.schema_digest))
            return True
    finally:await database.close()
