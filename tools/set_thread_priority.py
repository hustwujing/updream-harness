#!/usr/bin/env python3
import argparse
import asyncio

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.core import CoreRepository


async def main():
    parser = argparse.ArgumentParser(description="Set an existing Thread's dispatch priority.")
    parser.add_argument("thread_id")
    parser.add_argument("priority", type=int)
    values = parser.parse_args()
    settings = Settings()
    if not 1 <= values.priority <= settings.turn_priority_levels:
        parser.error(f"priority must be between 1 and {settings.turn_priority_levels}")
    url = DatabaseSettings().core_database_url
    if url is None:
        parser.error("SANDBOX_HARNESS_CORE_DATABASE_URL is required")
    store = CoreRepository(url.get_secret_value(), settings.redis_url, settings.redis_prefix,
                           namespace=settings.namespace)
    try:
        await store.initialize()
        active_turn_id = await store.set_thread_priority(values.thread_id, values.priority)
        if store.events and active_turn_id:
            await store.events.publish_turn_ready(active_turn_id)
        print(f"{values.thread_id} priority={values.priority}")
    finally:
        await store.close()


if __name__ == "__main__":
    asyncio.run(main())
