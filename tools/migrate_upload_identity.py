#!/usr/bin/env python3
import asyncio
from sandbox_harness.common.configuration.migration_databases import migration_database_urls
from sandbox_harness.common.db.upload_identity_migration import migrate_upload_identity


async def main():
    url=migration_database_urls()['core']
    print('migrated' if await migrate_upload_identity(url) else 'current')


if __name__=='__main__':asyncio.run(main())
