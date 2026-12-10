import pytest
from sqlalchemy import text,update

from sandbox_harness.common.contracts.domain import now
from sandbox_harness.common.db.domain_database import DomainDatabase,DomainIdentity
from sandbox_harness.common.db.models import ThreadRow,canonical_digest
from sandbox_harness.common.db.task_list_migration import (
    INDEX_NAME,RETENTION_INDEX_NAME,migrate_task_list,previous_task_list_shape)


async def old_database(url):
    database=DomainDatabase("core",url);await database.initialize()
    old_shape=previous_task_list_shape(database)
    async with database.engine.begin() as connection:
        await connection.exec_driver_sql("DROP INDEX "+INDEX_NAME)
        await connection.exec_driver_sql("DROP INDEX "+RETENTION_INDEX_NAME)
        await connection.exec_driver_sql(
            "ALTER TABLE internal_tasks DROP COLUMN projected_status")
        await connection.execute(update(DomainIdentity.__table__).values(
            schema_digest=canonical_digest(old_shape)))
    await database.close()


async def test_task_list_migration_is_additive_and_idempotent(tmp_path):
    url="sqlite+aiosqlite:///"+str(tmp_path/"old.db");await old_database(url)
    assert await migrate_task_list(url)
    assert not await migrate_task_list(url)
    database=DomainDatabase("core",url)
    try:await database.initialize()
    finally:await database.close()


async def test_task_list_migration_refuses_active_turn(tmp_path):
    url="sqlite+aiosqlite:///"+str(tmp_path/"active.db");await old_database(url)
    database=DomainDatabase("core",url);timestamp=now()
    try:
        async with database.engine.begin() as connection:
            await connection.execute(ThreadRow.__table__.insert().values(id="t"*32,
                owner_id="o"*64,harness="codex",model="gpt-5.6",reasoning_level="standard",
                reasoning_effort="medium",title="active",checkpoint_ref="",native_thread_id="",
                active_turn_id="u"*32,last_read_turn_id="",next_item_sequence=0,
                archived_at=None,created_at=timestamp,updated_at=timestamp))
            await connection.execute(text("""INSERT INTO turns (
                id,thread_id,idempotency_key,message,public_message,attachments_json,harness,model,
                reasoning_level,reasoning_effort,delivery_mode,network_access,internal,task_mode,state,
                sandbox_id,sandbox_handle_json,error_code,error_detail,lease_owner,lease_expires_at,
                recovery_generation,runtime_sequence,runtime_execution_id,runtime_image_digest,
                runtime_code_bundle_digest,runtime_bundle_digest,capability_nonce,submit_traceparent,
                last_traceparent,cancel_requested,pending_final_state,project_files_frozen,created_at,updated_at
                ) VALUES (:id,:thread_id,'active','run','run','[]','codex','gpt-5.6','standard',
                'medium','start','restricted',false,false,'RUNNING','','','','','',NULL,0,0,'','','',
                '','','','',false,'',false,:created_at,:updated_at)"""),{
                    "id":"u"*32,"thread_id":"t"*32,
                    "created_at":timestamp,"updated_at":timestamp})
    finally:await database.close()
    with pytest.raises(RuntimeError,match="task_list_migration_active_turns"):
        await migrate_task_list(url)
