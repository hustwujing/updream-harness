#!/usr/bin/env python3
import asyncio

from sandbox_harness.common.configuration.migration_databases import migration_database_urls
from sandbox_harness.common.db.domain_database import DomainDatabase
from sandbox_harness.services.gpu_scheduler.repository import GPURepository


async def grant_runtime(engine,domain):
    runtime=f'sandbox_harness_ali_{domain}'
    async with engine.begin() as connection:
        await connection.exec_driver_sql(f'GRANT USAGE ON SCHEMA public TO "{runtime}"')
        await connection.exec_driver_sql(f'GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES '
            f'IN SCHEMA public TO "{runtime}"')
        await connection.exec_driver_sql(f'GRANT USAGE,SELECT,UPDATE ON ALL SEQUENCES '
            f'IN SCHEMA public TO "{runtime}"')
        await connection.exec_driver_sql(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT '
            f'SELECT,INSERT,UPDATE,DELETE ON TABLES TO "{runtime}"')
        await connection.exec_driver_sql(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT '
            f'USAGE,SELECT,UPDATE ON SEQUENCES TO "{runtime}"')


async def main():
    urls=migration_database_urls()
    for domain in ("accounts","core","media","sites"):
        database=DomainDatabase(domain,urls[domain])
        try:
            await database.initialize();await grant_runtime(database.engine,domain)
            print(domain,"initialized")
        finally:await database.close()
    gpu=GPURepository(urls["gpu"])
    try:
        await gpu.initialize();await grant_runtime(gpu.engine,"gpu");print("gpu initialized")
    finally:await gpu.close()


if __name__=="__main__":asyncio.run(main())
