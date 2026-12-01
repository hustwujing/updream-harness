"""Explicit additive migration for persistent workspace bindings and operations."""
from __future__ import annotations

from sqlalchemy import func,inspect,select,text,update

from sandbox_harness.common.contracts.domain import TERMINAL
from .domain_database import DomainDatabase,DomainIdentity
from .models import TurnRow,canonical_digest
from .ownership_models import (
    PersistentWorkspaceBindingRow,PersistentWorkspaceOperationRow)


TABLES={'persistent_workspace_bindings','persistent_workspace_operations'}


async def migrate_persistent_workspaces(database_url:str)->dict:
    database=DomainDatabase('core',database_url)
    old_shape={name:value for name,value in database.shape.items() if name not in TABLES}
    old_digest=canonical_digest(old_shape);new_digest=database.schema_digest;created=[]
    try:
        async with database.engine.begin() as connection:
            if connection.dialect.name=='postgresql':
                await connection.execute(text('SELECT pg_advisory_xact_lock(:id)'),
                    {'id':0x5057535041434553})
            existing=await connection.run_sync(lambda value:set(inspect(value).get_table_names()))
            old_tables=database.owned_tables-TABLES
            if existing not in {old_tables,database.owned_tables}:
                raise RuntimeError('persistent_workspace_migration_schema_unknown')
            identity=(await connection.execute(select(DomainIdentity.__table__))).mappings().all()
            if (len(identity)!=1 or identity[0]['domain']!='core'
                    or identity[0]['version']!=database.schema_version
                    or identity[0]['schema_digest'] not in {old_digest,new_digest}):
                raise RuntimeError('persistent_workspace_migration_identity_mismatch')
            if existing==old_tables and identity[0]['schema_digest']!=old_digest:
                raise RuntimeError('persistent_workspace_migration_identity_mismatch')
            active=int((await connection.execute(select(func.count()).select_from(
                TurnRow.__table__).where(TurnRow.state.not_in(
                    [state.value for state in TERMINAL])))).scalar_one())
            if active:raise RuntimeError('persistent_workspace_migration_active_turns')
            for table in (PersistentWorkspaceBindingRow.__table__,
                    PersistentWorkspaceOperationRow.__table__):
                if table.name not in existing:
                    await connection.run_sync(table.create);created.append(table.name)
            await connection.execute(update(DomainIdentity.__table__).where(
                DomainIdentity.id==1).values(schema_digest=new_digest))
        await database.initialize()
        return {'created':created,'schema_digest':new_digest}
    finally:await database.close()
