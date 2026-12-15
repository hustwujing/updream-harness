"""Expand the private-Skill lifecycle constraint with the DISABLED state."""
from sqlalchemy import select,text

from .domain_database import DomainDatabase,DomainIdentity
from .models import SCHEMA_INITIALIZATION_LOCK_ID


CONSTRAINT_NAME="ck_user_skills_state"


async def migrate_user_skill_states(database_url:str)->bool:
    database=DomainDatabase("core",database_url)
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name!="postgresql":
                raise RuntimeError("user_skill_state_migration_dialect_invalid")
            await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                {"id":SCHEMA_INITIALIZATION_LOCK_ID})
            identity=(await connection.execute(select(DomainIdentity.__table__))).mappings().all()
            if (len(identity)!=1 or identity[0]["domain"]!="core"
                    or identity[0]["version"]!=database.schema_version
                    or identity[0]["schema_digest"]!=database.schema_digest):
                raise RuntimeError("user_skill_state_migration_identity_invalid")
            definition=await connection.scalar(text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid='user_skills'::regclass AND conname=:name"),
                {"name":CONSTRAINT_NAME})
            if definition and "DISABLED" in definition:
                await connection.run_sync(database._check_shape);return False
            if not definition or "ACTIVE" not in definition or "DELETED" not in definition:
                raise RuntimeError("user_skill_state_constraint_unknown")
            await connection.exec_driver_sql(
                f'ALTER TABLE user_skills DROP CONSTRAINT "{CONSTRAINT_NAME}"')
            await connection.exec_driver_sql(
                f'ALTER TABLE user_skills ADD CONSTRAINT "{CONSTRAINT_NAME}" '
                "CHECK (state IN ('ACTIVE','DISABLED','DELETED'))")
            await connection.run_sync(database._check_shape)
            return True
    finally:
        await database.close()
