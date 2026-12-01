from sqlalchemy import inspect
import pytest

from sandbox_harness.common.contracts.domain import now
from sandbox_harness.common.db.domain_database import DomainDatabase,DomainIdentity,ProtocolBase
from sandbox_harness.common.db.account_models import AccountBase
from sandbox_harness.common.db.ownership_models import OwnershipBase
from sandbox_harness.common.db.media_models import MediaAuthorityBase
from sandbox_harness.common.db.models import Base,TurnRow,canonical_digest
from sandbox_harness.common.db.persistent_workspace_migration import (
    TABLES,migrate_persistent_workspaces)


async def old_core_database(url):
    database=DomainDatabase('core',url);old_tables=database.owned_tables-TABLES
    old_shape={name:value for name,value in database.shape.items() if name not in TABLES}
    async with database.engine.begin() as connection:
        for metadata in (Base.metadata,AccountBase.metadata,OwnershipBase.metadata,
                MediaAuthorityBase.metadata):
            await connection.run_sync(lambda value,metadata=metadata:metadata.create_all(value,
                tables=[table for name,table in metadata.tables.items() if name in old_tables]))
        await connection.run_sync(ProtocolBase.metadata.create_all)
        await connection.execute(DomainIdentity.__table__.insert().values(id=1,domain='core',
            version=database.schema_version,schema_digest=canonical_digest(old_shape)))
    return database


async def test_migration_adds_exact_tables_and_is_idempotent(tmp_path):
    url='sqlite+aiosqlite:///'+str(tmp_path/'old.db');database=await old_core_database(url)
    await database.close()
    first=await migrate_persistent_workspaces(url)
    assert set(first['created'])==TABLES
    second=await migrate_persistent_workspaces(url)
    assert second['created']==[]
    current=DomainDatabase('core',url)
    try:
        await current.initialize()
        async with current.engine.connect() as connection:
            names=await connection.run_sync(lambda value:set(inspect(value).get_table_names()))
        assert TABLES<=names
    finally:await current.close()


async def test_migration_refuses_active_turn(tmp_path):
    url='sqlite+aiosqlite:///'+str(tmp_path/'active.db');database=await old_core_database(url)
    timestamp=now()
    try:
        async with database.engine.begin() as connection:
            await connection.execute(TurnRow.__table__.insert().values(id='u'*32,
                thread_id='t'*32,idempotency_key='active',message='run',public_message='run',
                attachments_json='[]',harness='codex',model='gpt-5.6',
                reasoning_level='standard',reasoning_effort='medium',delivery_mode='start',
                network_access='restricted',internal=False,state='RUNNING',sandbox_id='',
                sandbox_handle_json='',error_code='',error_detail='',lease_owner='',
                lease_expires_at=None,recovery_generation=0,runtime_sequence=0,
                runtime_execution_id='',runtime_image_digest='',runtime_code_bundle_digest='',
                runtime_bundle_digest='',capability_nonce='',submit_traceparent='',
                last_traceparent='',cancel_requested=False,pending_final_state='',
                project_files_frozen=False,created_at=timestamp,updated_at=timestamp))
    finally:await database.close()
    with pytest.raises(RuntimeError,match='persistent_workspace_migration_active_turns'):
        await migrate_persistent_workspaces(url)
