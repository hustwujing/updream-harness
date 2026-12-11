import pytest
from sqlalchemy import text

from sandbox_harness.common.db.domain_database import DomainDatabase
from sandbox_harness.common.db.migration_runner import MigrationStep,apply_domain_migrations


async def test_migration_runner_requires_contiguous_identity_and_is_idempotent(tmp_path):
    url="sqlite+aiosqlite:///"+str(tmp_path/"migration.db")
    database=DomainDatabase("core",url);await database.initialize();await database.close()
    async def apply(connection):
        await connection.execute(text("CREATE TABLE migration_probe(id INTEGER PRIMARY KEY)"))
    step=MigrationStep(5,"f"*64,"probe",apply)
    assert await apply_domain_migrations(url,"core",(step,))==(5,)
    assert await apply_domain_migrations(url,"core",(step,))==()
    conflict=MigrationStep(5,"e"*64,"probe",apply)
    with pytest.raises(RuntimeError,match="schema_migration_identity_conflict"):
        await apply_domain_migrations(url,"core",(conflict,))
