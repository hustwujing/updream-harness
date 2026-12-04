#!/usr/bin/env python3
import asyncio
import json

from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.turn_admission_migration import migrate_turn_admission


if __name__ == "__main__":
    url = DatabaseSettings().core_database_url
    if url is None:
        raise SystemExit("SANDBOX_HARNESS_CORE_DATABASE_URL is required")
    print(json.dumps({"migrated": asyncio.run(migrate_turn_admission(url.get_secret_value()))}))
