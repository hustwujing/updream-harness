from __future__ import annotations

import asyncio
import multiprocessing
import os
import signal
import time

from sandbox_harness.common.configuration.config import load_settings
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.media_repository import MediaRepository
from sandbox_harness.common.db.site_repository import SiteRepository
from sandbox_harness.common.db.task_projection_repositories import TaskProjectionRepositories
from sandbox_harness.common.execution.task_projection_cache import (
    TaskProjectionCache, projection_policy_digest)
from sandbox_harness.common.observability.observability import configure
from .task_projector import TaskProjector


async def serve_process(settings, process_index: int, stop_event: asyncio.Event | None = None):
    databases = DatabaseSettings().for_service("task-projector")
    core = CoreRepository(databases["core"], settings.redis_event_url or settings.redis_url, settings.redis_prefix,
        namespace=settings.namespace,
        task_projection_coalesce_milliseconds=settings.task_projection_coalesce_milliseconds,
        **settings.handoff_options)
    store = TaskProjectionRepositories(core, MediaRepository(databases["media"], pool_service="task-projector",
        **settings.handoff_options), SiteRepository(databases["sites"], pool_service="task-projector",
        **settings.handoff_options))
    cache = TaskProjectionCache(settings.task_projection_redis_url or settings.redis_url,
        settings.redis_prefix, policy_digest=projection_policy_digest(settings),
        failure_threshold=settings.task_projection_redis_failure_threshold,
        circuit_seconds=settings.task_projection_redis_circuit_seconds,
        terminal_status_ttl_seconds=settings.task_status_terminal_ttl_seconds)
    await store.initialize()
    await cache.initialize()
    await cache.mark_queue_index_valid_if_empty(await core.internal_task_queue_empty())
    projector = TaskProjector(store, cache, settings, process_index=process_index,
        owner=f"task-projector-{process_index}-{os.getpid()}-{int(time.time())}")
    stop = stop_event or asyncio.Event()
    loop = asyncio.get_running_loop()
    if stop_event is None:
        for name in (signal.SIGTERM, signal.SIGINT):
            try: loop.add_signal_handler(name, stop.set)
            except NotImplementedError: pass
    run_task = asyncio.create_task(projector.run())
    stop_task = asyncio.create_task(stop.wait())
    try:
        done, _ = await asyncio.wait((run_task, stop_task),
            return_when=asyncio.FIRST_COMPLETED)
        if run_task in done and run_task.exception():
            raise run_task.exception()
    finally:
        projector.stop_event.set()
        await asyncio.gather(run_task, return_exceptions=True)
        stop_task.cancel()
        await asyncio.gather(stop_task, return_exceptions=True)
        await cache.close()
        await store.close()


def _child(index: int):
    settings = load_settings()
    configure("task-projector", settings.data_root / "logs", settings)
    asyncio.run(serve_process(settings, index))


def assigned_indices(settings):
    slots=range(settings.service_instance_index,settings.task_projection_processes,
        settings.service_instance_count)
    if not slots:raise RuntimeError("task_projection_replica_without_slot")
    return slots


def run():
    settings = load_settings()
    if not settings.task_projection_enabled:
        raise RuntimeError("task_projection_disabled")
    configure("task-projector", settings.data_root / "logs", settings)
    context = multiprocessing.get_context("spawn")
    children = [context.Process(target=_child, args=(index,),
        name=f"task-projector-{index}") for index in assigned_indices(settings)]
    stopping = False
    def stop(*_):
        nonlocal stopping
        stopping = True
        for child in children:
            if child.is_alive(): child.terminate()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    for child in children: child.start()
    try:
        while not stopping:
            for child in children:
                child.join(timeout=.25)
                if child.exitcode is not None:
                    raise RuntimeError(f"task_projector_child_exited:{child.name}:{child.exitcode}")
    finally:
        stop()
        for child in children: child.join(timeout=10)


if __name__ == "__main__":
    run()
