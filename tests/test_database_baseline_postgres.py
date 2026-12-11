import os

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from sandbox_harness.common.db.domain_database import DomainDatabase,SchemaMigration
from sandbox_harness.common.db.models import OwnerAdmissionRow


async def test_postgres_v2_baseline_constraints_indexes_and_history():
    url=os.getenv("PARALLEL_TEST_POSTGRES_URL")
    if not url:pytest.skip("disposable PostgreSQL URL is not configured")
    database=DomainDatabase("core",url);await database.initialize()
    try:
        async with database.engine.connect() as connection:
            indexes=await connection.run_sync(lambda sync:{row["name"] for row in
                inspect(sync).get_indexes("domain_inbox")})
            checks=await connection.run_sync(lambda sync:{row["name"] for row in
                inspect(sync).get_check_constraints("persistent_workspace_operations")})
            history=(await connection.execute(SchemaMigration.__table__.select())).mappings().all()
            tables=await connection.run_sync(lambda sync:set(inspect(sync).get_table_names()))
            operation_indexes=await connection.run_sync(lambda sync:{row["name"] for row in
                inspect(sync).get_indexes("user_skill_operations")})
        assert "idx_domain_inbox_retention" in indexes
        assert {"ck_persistent_workspace_operations_state_format",
                "ck_persistent_workspace_operations_phase_format"}<=checks
        assert len(history)==1 and history[0]["version"]==4
        assert {"user_skills","user_skill_versions","user_skill_files","turn_user_skills",
                "turn_user_skill_usage"}<=tables
        assert "idx_user_skill_operations_claim" in operation_indexes
        with pytest.raises(IntegrityError):
            async with database.engine.begin() as connection:
                await connection.execute(OwnerAdmissionRow.__table__.insert().values(
                    id="invalid-priority",priority=0))
    finally:await database.close()
