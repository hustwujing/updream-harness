#!/usr/bin/env python3
import asyncio
import json

from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.persistent_workspace_migration import (
    migrate_persistent_workspaces)


async def main():
    database_url=DatabaseSettings().for_service('allocation-worker')['core']
    print(json.dumps(await migrate_persistent_workspaces(database_url),sort_keys=True))


if __name__=='__main__':asyncio.run(main())
