"""Ordered schema migrations owned by the independent GPU authority."""
from sandbox_harness.common.db.migration_runner import MigrationStep,_apply_migrations
from .repository import GPUSchemaIdentity,GPUSchemaMigration


GPU_MIGRATIONS:tuple[MigrationStep,...]=()


async def apply_gpu_migrations(database_url:str,steps:tuple[MigrationStep,...]|None=None):
    return await _apply_migrations(database_url,GPU_MIGRATIONS if steps is None else steps,
        GPUSchemaIdentity.__table__,GPUSchemaMigration.__table__,baseline_version=2)
