"""Add public JobGroup titles and task-mode primary activity state."""
from sqlalchemy import select,text,update

from sandbox_harness.common.contracts.domain import TERMINAL
from .domain_database import DomainDatabase,DomainIdentity
from .models import SCHEMA_INITIALIZATION_LOCK_ID,TurnRow,canonical_digest


COLUMNS={
    "turns":("public_activity_code","public_activity_title","public_activity_detail",
             "public_activity_updated_at"),
    "job_group_drafts":("public_title",),
    "job_groups":("public_title",),
}


def previous_public_progress_shape(database):
    shape=dict(database.shape)
    for table,names in COLUMNS.items():
        shape[table]={**shape[table],"columns":{
            key:value for key,value in shape[table]["columns"].items() if key not in names}}
    return shape


async def migrate_task_public_progress(database_url:str)->bool:
    database=DomainDatabase("core",database_url)
    old_shape=previous_public_progress_shape(database)
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name=="postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                    {"id":SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name=="sqlite":
                await connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:raise RuntimeError("task_public_progress_migration_dialect_invalid")
            identity=(await connection.execute(select(DomainIdentity.__table__))).mappings().all()
            if (len(identity)!=1 or identity[0]["domain"]!="core"
                    or identity[0]["version"]!=database.schema_version):
                raise RuntimeError("task_public_progress_migration_identity_invalid")
            if identity[0]["schema_digest"]==database.schema_digest:
                await connection.run_sync(database._check_shape);return False
            if identity[0]["schema_digest"]!=canonical_digest(old_shape):
                raise RuntimeError("task_public_progress_migration_schema_unknown")
            await connection.run_sync(database._check_shape,old_shape)
            if connection.dialect.name=="postgresql":
                await connection.exec_driver_sql(
                    "LOCK TABLE turns, job_group_drafts, job_groups IN ACCESS EXCLUSIVE MODE")
            active=(await connection.execute(select(TurnRow.id).where(TurnRow.state.not_in(
                [state.value for state in TERMINAL])).limit(1))).scalar_one_or_none()
            if active:raise RuntimeError("task_public_progress_migration_active_turns")
            await connection.exec_driver_sql(
                "ALTER TABLE job_group_drafts ADD COLUMN public_title VARCHAR(120) DEFAULT '' NOT NULL")
            await connection.exec_driver_sql(
                "ALTER TABLE job_groups ADD COLUMN public_title VARCHAR(120) DEFAULT '' NOT NULL")
            await connection.exec_driver_sql(
                "ALTER TABLE turns ADD COLUMN public_activity_code VARCHAR(64) DEFAULT '' NOT NULL")
            await connection.exec_driver_sql(
                "ALTER TABLE turns ADD COLUMN public_activity_title VARCHAR(120) DEFAULT '' NOT NULL")
            await connection.exec_driver_sql(
                "ALTER TABLE turns ADD COLUMN public_activity_detail VARCHAR(500) DEFAULT '' NOT NULL")
            timestamp=("TIMESTAMP WITH TIME ZONE" if connection.dialect.name=="postgresql" else "DATETIME")
            await connection.exec_driver_sql(
                "ALTER TABLE turns ADD COLUMN public_activity_updated_at "+timestamp)
            await connection.run_sync(database._check_shape)
            await connection.execute(update(DomainIdentity.__table__).where(
                DomainIdentity.id==1).values(schema_digest=database.schema_digest))
            return True
    finally:await database.close()
