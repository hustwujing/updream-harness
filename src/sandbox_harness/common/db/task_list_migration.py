"""Add the bounded status field and keyset index for task-list pagination."""
from sqlalchemy import select,text,update

from sandbox_harness.common.contracts.domain import TERMINAL
from .domain_database import DomainDatabase,DomainIdentity
from .models import SCHEMA_INITIALIZATION_LOCK_ID,TurnRow,canonical_digest


INDEX_NAME="idx_internal_tasks_owner_created"
RETENTION_INDEX_NAME="idx_internal_tasks_retention"


def previous_task_list_shape(database):
    shape=dict(database.shape)
    table=shape["internal_tasks"]
    shape["internal_tasks"]={**table,
        "columns":{key:value for key,value in table["columns"].items()
                   if key!="projected_status"},
        "indexes":[value for value in table["indexes"]
                   if value[0] not in {INDEX_NAME,RETENTION_INDEX_NAME}]}
    return shape


async def migrate_task_list(database_url:str)->bool:
    database=DomainDatabase("core",database_url);old_shape=previous_task_list_shape(database)
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name=="postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                    {"id":SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name=="sqlite":
                await connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:raise RuntimeError("task_list_migration_dialect_invalid")
            identity=(await connection.execute(select(DomainIdentity.__table__))).mappings().all()
            if (len(identity)!=1 or identity[0]["domain"]!="core"
                    or identity[0]["version"]!=database.schema_version):
                raise RuntimeError("task_list_migration_identity_invalid")
            if identity[0]["schema_digest"]==database.schema_digest:
                await connection.run_sync(database._check_shape);return False
            if identity[0]["schema_digest"]!=canonical_digest(old_shape):
                raise RuntimeError("task_list_migration_schema_unknown")
            await connection.run_sync(database._check_shape,old_shape)
            if connection.dialect.name=="postgresql":
                await connection.exec_driver_sql(
                    "LOCK TABLE turns, internal_tasks IN ACCESS EXCLUSIVE MODE")
            active=(await connection.execute(select(TurnRow.id).where(TurnRow.state.not_in(
                [state.value for state in TERMINAL])).limit(1))).scalar_one_or_none()
            if active:raise RuntimeError("task_list_migration_active_turns")
            await connection.exec_driver_sql(
                "ALTER TABLE internal_tasks ADD COLUMN projected_status VARCHAR(32) DEFAULT 'QUEUED' NOT NULL")
            await connection.exec_driver_sql(
                "UPDATE internal_tasks SET projected_status=CASE "
                "WHEN cancel_requested_at IS NOT NULL THEN 'CANCELLED' "
                "WHEN finished_at IS NOT NULL THEN 'SUCCEEDED' ELSE 'QUEUED' END")
            await connection.exec_driver_sql(
                "CREATE INDEX "+INDEX_NAME+" ON internal_tasks (owner_id,created_at,id)")
            await connection.exec_driver_sql(
                "CREATE INDEX "+RETENTION_INDEX_NAME+
                " ON internal_tasks (projected_status,finished_at,id)")
            await connection.run_sync(database._check_shape)
            await connection.execute(update(DomainIdentity.__table__).where(
                DomainIdentity.id==1).values(schema_digest=database.schema_digest))
            return True
    finally:await database.close()
