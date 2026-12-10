#!/usr/bin/env python3
import argparse,asyncio

from sandbox_harness.common.configuration.migration_databases import migration_database_urls
from sandbox_harness.common.db.audit_timestamp_migration import migrate_audit_timestamps


async def main():
    parser=argparse.ArgumentParser();parser.add_argument("--domain",choices=(
        "accounts","core","media","sites","all"),default="all")
    args=parser.parse_args();values=migration_database_urls()
    domains=("accounts","core","media","sites") if args.domain=="all" else (args.domain,)
    for domain in domains:
        print(domain,"migrated" if await migrate_audit_timestamps(
            domain,values[domain]) else "current")


if __name__=="__main__":asyncio.run(main())
