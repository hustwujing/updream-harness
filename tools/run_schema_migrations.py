#!/usr/bin/env python3
import asyncio

from sandbox_harness.common.configuration.migration_databases import migration_database_urls
from sandbox_harness.common.db.migration_runner import apply_domain_migrations
from sandbox_harness.services.gpu_scheduler.migration_runner import apply_gpu_migrations


async def main():
    urls=migration_database_urls()
    for domain in ("accounts","core","media","sites"):
        print(domain,list(await apply_domain_migrations(urls[domain],domain)))
    print("gpu",list(await apply_gpu_migrations(urls["gpu"])))


if __name__=="__main__":asyncio.run(main())
