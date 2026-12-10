#!/usr/bin/env python3
import asyncio
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.services.gpu_scheduler.schema_migration import migrate_gpu_schema


async def main():
    url=DatabaseSettings().for_service('gpu-scheduler')['gpu']
    print('migrated' if await migrate_gpu_schema(url) else 'current')


if __name__=='__main__':asyncio.run(main())
