import asyncio

from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.task_projection_migration import migrate_task_projections


if __name__ == "__main__":
    url = DatabaseSettings().for_service("api")["core"]
    print({"migrated": asyncio.run(migrate_task_projections(url))})
