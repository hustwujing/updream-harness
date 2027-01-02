"""Ordered, transactional migration ledger for post-baseline schema changes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Awaitable,Callable

from sqlalchemy import select,text,update
from sqlalchemy.ext.asyncio import create_async_engine

from .domain_database import DomainIdentity,SchemaMigration,MEDIA_V5_DESCRIPTION
from .media_status_migration import widen_media_status, verify_media_status, V5_DIGEST
from .models import SCHEMA_INITIALIZATION_LOCK_ID


MigrationAction=Callable[[object],Awaitable[None]]


@dataclass(frozen=True)
class MigrationStep:
    version:int
    digest:str
    description:str
    apply:MigrationAction
    sqlite_digest:str|None=None
    verify:MigrationAction|None=None


DOMAIN_MIGRATIONS:dict[str,tuple[MigrationStep,...]]={
    "accounts":(),"core":(),"sites":(),
    "media":(MigrationStep(5,V5_DIGEST["postgresql"],MEDIA_V5_DESCRIPTION,widen_media_status,
                           sqlite_digest=V5_DIGEST["sqlite"],verify=verify_media_status),),
}


async def _apply_migrations(database_url,steps,identity_table,history_table,expected_domain=None,
                            baseline_version=3):
    ordered=tuple(sorted(steps,key=lambda value:value.version))
    if tuple(value.version for value in ordered)!=tuple(range(
            baseline_version+1,baseline_version+1+len(ordered))):
        raise ValueError("schema_migration_sequence_invalid")
    engine=create_async_engine(database_url)
    try:
        applied=[]
        for step in ordered:
            async with engine.begin() as connection:
                digest=step.digest
                if connection.dialect.name=="sqlite":
                    await connection.exec_driver_sql("BEGIN IMMEDIATE")
                    digest=step.sqlite_digest or step.digest
                if connection.dialect.name=="postgresql":
                    await connection.execute(text("SET LOCAL lock_timeout = '3s'"))
                    await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                        {"id":SCHEMA_INITIALIZATION_LOCK_ID})
                identity=(await connection.execute(select(identity_table))).mappings().one()
                history=list((await connection.execute(select(history_table).order_by(
                    history_table.c.version))).mappings())
                if ((expected_domain is not None and identity["domain"]!=expected_domain)
                        or not history or history[-1]["version"]!=identity["version"]
                        or history[-1]["digest"]!=identity["schema_digest"]):
                    raise RuntimeError("schema_migration_history_invalid")
                existing=next((row for row in history if row["version"]==step.version),None)
                if existing:
                    if (existing["digest"]!=digest
                            or existing["description"]!=step.description):
                        raise RuntimeError("schema_migration_identity_conflict")
                    if step.verify and identity["version"]==step.version:
                        await step.verify(connection)
                    continue
                if identity["version"]!=step.version-1:
                    raise RuntimeError("schema_migration_predecessor_missing")
                await step.apply(connection)
                if step.verify:
                    await step.verify(connection)
                await connection.execute(update(identity_table).where(identity_table.c.id==1).values(
                    version=step.version,schema_digest=digest))
                await connection.execute(history_table.insert().values(
                    version=step.version,digest=digest,description=step.description))
                applied.append(step.version)
        return tuple(applied)
    finally:await engine.dispose()


async def apply_domain_migrations(database_url:str,domain:str,steps:tuple[MigrationStep,...]|None=None):
    return await _apply_migrations(database_url,DOMAIN_MIGRATIONS[domain] if steps is None else steps,
        DomainIdentity.__table__,SchemaMigration.__table__,domain,4)
