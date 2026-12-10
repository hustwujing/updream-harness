#!/usr/bin/env python3
import asyncio
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.upload_identity_migration import migrate_upload_identity


async def main():
    url=DatabaseSettings().for_service('allocation-worker')['core']
    print('migrated' if await migrate_upload_identity(url) else 'current')


if __name__=='__main__':asyncio.run(main())
