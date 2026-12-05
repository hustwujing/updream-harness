"""Explicit Core schema migration for the task API."""
from sqlalchemy import select, text, update

from sandbox_harness.common.contracts.domain import TERMINAL
from .domain_database import DomainDatabase, DomainIdentity
from .models import SCHEMA_INITIALIZATION_LOCK_ID, TurnRow, canonical_digest


TASK_TABLES = ("external_task_principals", "internal_tasks", "internal_task_webhooks",
               "internal_task_nonces", "task_projection_dirty")


async def migrate_internal_tasks(url):
    database = DomainDatabase("core", url)
    old_shape = {name: value for name, value in database.shape.items() if name not in TASK_TABLES}
    old_shape["turns"] = {**old_shape["turns"], "columns": {
        key: value for key, value in old_shape["turns"]["columns"].items() if key != "task_mode"}}
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name == "postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                    {"id": SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name == "sqlite":
                await connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                raise RuntimeError("task_migration_dialect_invalid")
            identity = (await connection.execute(select(DomainIdentity.__table__))).mappings().one()
            if identity["domain"] != "core" or identity["version"] != database.schema_version:
                raise RuntimeError("task_migration_identity_invalid")
            if identity["schema_digest"] == database.schema_digest:
                await connection.run_sync(database._check_shape)
                return False
            if identity["schema_digest"] != canonical_digest(old_shape):
                raise RuntimeError("task_migration_schema_unknown")
            await connection.run_sync(database._check_shape, old_shape)
            if connection.dialect.name == "postgresql":
                await connection.exec_driver_sql("LOCK TABLE turns IN ACCESS EXCLUSIVE MODE")
            if (await connection.execute(select(TurnRow.id).where(
                    TurnRow.state.not_in([state.value for state in TERMINAL])).limit(1))).scalar_one_or_none():
                raise RuntimeError("task_migration_active_turns")
            for name in TASK_TABLES:
                await connection.run_sync(database.tables[name].create)
            await connection.exec_driver_sql("ALTER TABLE turns ADD COLUMN task_mode BOOLEAN DEFAULT FALSE NOT NULL")
            await connection.run_sync(database._check_shape)
            await connection.execute(update(DomainIdentity.__table__).where(DomainIdentity.id == 1)
                .values(schema_digest=database.schema_digest))
            return True
    finally:
        await database.close()
