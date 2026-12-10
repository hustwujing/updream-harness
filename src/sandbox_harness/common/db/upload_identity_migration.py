"""Replace the uploads TEXT composite primary key with a fixed digest identity."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime

from sqlalchemy import inspect,select,text,update
from sqlalchemy.schema import SetColumnComment

from .domain_database import DomainDatabase,DomainIdentity
from .files import FilesTransactions
from .jsonb_migration import previous_json_text_shape
from .models import SCHEMA_INITIALIZATION_LOCK_ID,UploadRow,canonical_digest
from .schema_conventions_migration import _assert_idle,_quoted


def previous_upload_identity_shape(database,source_shape=None):
    shape=deepcopy(source_shape or database.shape);table=shape["uploads"]
    table["columns"].pop("id")
    for name in ("owner_id","object_ref"):
        type_shape,nullable,_=table["columns"][name]
        table["columns"][name]=(type_shape,nullable,True)
    table["indexes"]=[row for row in table["indexes"] if row[0]!="idx_uploads_owner_id"]
    return shape


async def _postgresql_upload_identity(connection,database):
    table=database.tables["uploads"];quoted=_quoted(connection,"uploads")
    await connection.exec_driver_sql(f"ALTER TABLE {quoted} ADD COLUMN id VARCHAR(64)")
    rows=(await connection.execute(text(
        "SELECT owner_id,object_ref FROM uploads ORDER BY owner_id,object_ref"))).all()
    for owner_id,object_ref in rows:
        await connection.execute(text("UPDATE uploads SET id=:id WHERE owner_id=:owner "
            "AND object_ref=:object_ref"),{"id":FilesTransactions.upload_identity(
                owner_id,object_ref),"owner":owner_id,"object_ref":object_ref})
    await connection.exec_driver_sql(f"ALTER TABLE {quoted} ALTER COLUMN id SET NOT NULL")
    primary=await connection.run_sync(lambda value:inspect(value).get_pk_constraint("uploads"))
    await connection.exec_driver_sql(f"ALTER TABLE {quoted} DROP CONSTRAINT "
        f"{_quoted(connection,primary['name'])}")
    await connection.exec_driver_sql(f"ALTER TABLE {quoted} ADD CONSTRAINT pk_uploads PRIMARY KEY (id)")
    await connection.exec_driver_sql(f"CREATE INDEX idx_uploads_owner_id ON {quoted} (owner_id)")
    await connection.execute(SetColumnComment(table.c.id))


async def _sqlite_upload_identity(connection,database):
    rows=(await connection.execute(text(
        "SELECT owner_id,object_ref,sha256,size,name,mime,created_at FROM uploads"))).all()
    await connection.exec_driver_sql("ALTER TABLE uploads RENAME TO uploads_legacy")
    await connection.run_sync(lambda value:database.tables["uploads"].create(value))
    for row in rows:
        values=dict(row._mapping);values["id"]=FilesTransactions.upload_identity(
            values["owner_id"],values["object_ref"])
        if isinstance(values["created_at"],str):
            values["created_at"]=datetime.fromisoformat(values["created_at"])
        await connection.execute(UploadRow.__table__.insert().values(**values))
    await connection.exec_driver_sql("DROP TABLE uploads_legacy")


async def migrate_upload_identity(database_url):
    database=DomainDatabase("core",database_url)
    final_shape=database.shape;text_target=previous_json_text_shape(database)
    text_previous=previous_upload_identity_shape(database,text_target)
    json_previous=previous_upload_identity_shape(database,final_shape)
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name=="postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                    {"id":SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name=="sqlite":await connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:raise RuntimeError("upload_identity_migration_dialect_invalid")
            identity=(await connection.execute(select(DomainIdentity.__table__))).mappings().all()
            if len(identity)!=1 or identity[0]["domain"]!="core":
                raise RuntimeError("upload_identity_migration_identity_invalid")
            current=identity[0]["schema_digest"]
            if current==database.schema_digest:
                await connection.run_sync(database._check_shape);return False
            if current==canonical_digest(text_target):
                await connection.run_sync(database._check_shape,text_target);return False
            if current==canonical_digest(text_previous):
                previous,target=text_previous,text_target
            elif current==canonical_digest(json_previous):
                previous,target=json_previous,final_shape
            else:
                raise RuntimeError("upload_identity_migration_schema_unknown")
            await connection.run_sync(database._check_shape,previous);await _assert_idle(connection,"core")
            if connection.dialect.name=="postgresql":
                await _postgresql_upload_identity(connection,database)
            else:await _sqlite_upload_identity(connection,database)
            await connection.run_sync(database._check_shape,target)
            await connection.execute(update(DomainIdentity.__table__).where(
                DomainIdentity.id==1).values(schema_digest=canonical_digest(target)))
            return True
    finally:await database.close()
