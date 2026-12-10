import asyncio

from sandbox_harness.common.configuration.migration_databases import migration_database_urls
from sandbox_harness.common.db.task_projection_migration import migrate_task_projections


if __name__ == "__main__":
    url = migration_database_urls()["core"]
    print({"migrated": asyncio.run(migrate_task_projections(url))})
