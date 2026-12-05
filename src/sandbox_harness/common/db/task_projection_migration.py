"""Add the task projection generation and durable dirty queue."""
from sqlalchemy import select, text, update

from sandbox_harness.common.contracts.domain import TERMINAL
from .domain_database import DomainDatabase, DomainIdentity
from .models import SCHEMA_INITIALIZATION_LOCK_ID, TurnRow, canonical_digest


async def migrate_task_projections(url):
    database = DomainDatabase("core", url)
    old_shape = {name: value for name, value in database.shape.items()
                 if name != "task_projection_dirty"}
    old_shape["internal_tasks"] = {**old_shape["internal_tasks"], "columns": {
        key: value for key, value in old_shape["internal_tasks"]["columns"].items()
        if key != "projection_generation"}}
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name == "postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                    {"id": SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name == "sqlite":
                await connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                raise RuntimeError("task_projection_migration_dialect_invalid")
            identity = (await connection.execute(select(DomainIdentity.__table__))).mappings().one()
            if identity["domain"] != "core" or identity["version"] != database.schema_version:
                raise RuntimeError("task_projection_migration_identity_invalid")
            if identity["schema_digest"] == database.schema_digest:
                await connection.run_sync(database._check_shape)
                return False
            if identity["schema_digest"] != canonical_digest(old_shape):
                raise RuntimeError("task_projection_migration_schema_unknown")
            await connection.run_sync(database._check_shape, old_shape)
            if (await connection.execute(select(TurnRow.id).where(
                    TurnRow.state.not_in([state.value for state in TERMINAL])).limit(1))).scalar_one_or_none():
                raise RuntimeError("task_projection_migration_active_turns")
            await connection.exec_driver_sql(
                "ALTER TABLE internal_tasks ADD COLUMN projection_generation BIGINT DEFAULT 0 NOT NULL")
            await connection.run_sync(database.tables["task_projection_dirty"].create)
            await connection.run_sync(database._check_shape)
            await connection.execute(update(DomainIdentity.__table__).where(DomainIdentity.id == 1)
                .values(schema_digest=database.schema_digest))
            return True
    finally:
        await database.close()
