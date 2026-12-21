"""Explicit additive migration for Thread priority and durable Turn admission."""
from sqlalchemy import select, text, update

from sandbox_harness.common.contracts.domain import TERMINAL
from .schema_conventions import CHECK_EXPRESSIONS
from .domain_database import DomainDatabase, DomainIdentity
from .models import SCHEMA_INITIALIZATION_LOCK_ID, TurnRow, canonical_digest


def previous_admission_shape(database):
    shape = dict(database.shape)
    for table, name in (("threads", "priority"), ("turns", "admitted_at"), ("owner_admission", "priority")):
        shape[table] = {**shape[table], "columns": {
            key: value for key, value in shape[table]["columns"].items() if key != name}}
        if "checks" in shape[table]:
            shape[table]["checks"] = [check for check in shape[table]["checks"]
                                      if check != f"ck_{table}_{name}"]
    return shape


async def migrate_turn_admission(database_url: str) -> bool:
    database = DomainDatabase("core", database_url)
    try:
        old_shape = previous_admission_shape(database)
        async with database.engine.begin() as connection:
            if connection.dialect.name == "postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                                         {"id": SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name == "sqlite":
                await connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                raise RuntimeError("turn_admission_migration_dialect_invalid")
            identities = (await connection.execute(select(DomainIdentity.__table__))).mappings().all()
            if (len(identities) != 1 or identities[0]["domain"] != "core"
                    or identities[0]["version"] != database.schema_version):
                raise RuntimeError("turn_admission_migration_identity_mismatch")
            digest = identities[0]["schema_digest"]
            if digest == database.schema_digest:
                await connection.run_sync(database._check_shape)
                return False
            if digest != canonical_digest(old_shape):
                raise RuntimeError("turn_admission_migration_schema_unknown")
            await connection.run_sync(database._check_shape, old_shape)
            if connection.dialect.name == "postgresql":
                await connection.exec_driver_sql("LOCK TABLE turns, threads, owner_admission IN ACCESS EXCLUSIVE MODE")
            if (await connection.execute(select(TurnRow.id).where(TurnRow.state.not_in(
                    [state.value for state in TERMINAL])).limit(1))).scalar_one_or_none() is not None:
                raise RuntimeError("turn_admission_migration_active_turns")
            await connection.exec_driver_sql("ALTER TABLE threads ADD COLUMN priority INTEGER")
            await connection.exec_driver_sql("ALTER TABLE owner_admission ADD COLUMN priority INTEGER DEFAULT 1 NOT NULL")
            timestamp = ("TIMESTAMP WITH TIME ZONE" if connection.dialect.name == "postgresql"
                         else "DATETIME")
            await connection.exec_driver_sql("ALTER TABLE turns ADD COLUMN admitted_at " + timestamp)
            if connection.dialect.name == "postgresql":
                for table in ("threads", "owner_admission"):
                    for expression, suffix in CHECK_EXPRESSIONS[table]:
                        if suffix == "priority":
                            await connection.exec_driver_sql(
                                f"ALTER TABLE {table} ADD CONSTRAINT ck_{table}_priority CHECK ({expression})")
            await connection.run_sync(database._check_shape)
            await connection.execute(update(DomainIdentity.__table__).where(DomainIdentity.id == 1)
                                     .values(schema_digest=database.schema_digest))
            return True
    finally:
        await database.close()
