from __future__ import annotations

import asyncio

from sandbox_harness.common.execution.internal_task_view import internal_task_view
from sandbox_harness.common.execution.task_projection import (
    TERMINAL_TASK_STATUSES, bounded_projection)
from sandbox_harness.common.execution.task_projection_cache import (
    TaskProjectionCacheUnavailable)
from sandbox_harness.common.observability.observability import event


def process_concurrency(processes: int, global_concurrency: int, index: int) -> int:
    if not 1 <= processes <= global_concurrency or not 0 <= index < processes:
        raise ValueError("task_projection_process_allocation_invalid")
    base, remainder = divmod(global_concurrency, processes)
    return base + (1 if index < remainder else 0)


class TaskProjector:
    def __init__(self, store, cache, settings, *, process_index: int, owner: str):
        self.store, self.cache, self.settings = store, cache, settings
        self.owner = owner
        self.concurrency = process_concurrency(settings.task_projection_processes,
            settings.task_projection_global_concurrency, process_index)
        self.stop_event = asyncio.Event()
        self.running: set[asyncio.Task] = set()

    async def _project(self, claim):
        completed = False
        retry_seconds = 1
        generation = claim["generation"]
        try:
            source = await self.store.core.task_projection_source(claim["task_id"])
            if source is None:
                completed = True
                return
            generation = source["generation"]
            value = await internal_task_view(self.store, source["task_id"], source["owner_id"],
                self.settings.turn_priority_levels, include_result=False,
                recent_steps_limit=self.settings.task_projection_recent_steps_limit,
                latest_message_max_characters=(
                    self.settings.task_projection_latest_message_max_characters),
                pending_actions_limit=self.settings.task_projection_pending_actions_limit,
                include_queue_index=True)
            projection = bounded_projection(value, self.settings, generation=generation,
                policy_digest=self.cache.policy_digest)
            ttl = (self.settings.task_projection_terminal_ttl_seconds
                if projection["status"] in TERMINAL_TASK_STATUSES
                else self.settings.task_projection_active_ttl_seconds)
            await self.cache.write(source["owner_id"], source["task_id"], generation,
                projection, ttl=ttl)
            await self.store.core.record_internal_task_projected(source["task_id"],generation,
                projection["status"])
            completed = True
        except asyncio.CancelledError:
            raise
        except TaskProjectionCacheUnavailable as exc:
            retry_seconds=self.settings.task_projection_redis_retry_seconds
            event("task.projection.redis_unavailable", level=30,
                thread_id=claim["task_id"], exc=exc)
        except Exception as exc:
            event("task.projection.failed", level=40, thread_id=claim["task_id"], exc=exc)
        finally:
            try:
                outcome = await self.store.core.finish_internal_task_projection(
                    claim["task_id"], claim["claim_id"], generation,
                    completed=completed, retry_seconds=0 if completed else retry_seconds)
                if outcome == "updated":
                    event("task.projection.changed_during_build", thread_id=claim["task_id"])
            except Exception as exc:
                event("task.projection.claim_finish_failed", level=40,
                    thread_id=claim["task_id"], exc=exc)

    async def run(self):
        event("task.projector.started", worker_id=self.owner, capacity_limit=self.concurrency)
        try:
            while not self.stop_event.is_set():
                self.running = {task for task in self.running if not task.done()}
                available = self.concurrency - len(self.running)
                claims = []
                if available > 0:
                    claims = await self.store.core.claim_internal_task_projections(self.owner,
                        limit=available,
                        lease_seconds=self.settings.task_projection_claim_lease_seconds)
                    for claim in claims:
                        task = asyncio.create_task(self._project(claim),
                            name="task-projection-" + claim["task_id"])
                        self.running.add(task)
                if claims:
                    await asyncio.sleep(0)
                    continue
                try:
                    await asyncio.wait_for(self.stop_event.wait(),
                        timeout=self.settings.task_projection_dirty_poll_seconds)
                except asyncio.TimeoutError:
                    pass
        finally:
            if self.running:
                await asyncio.gather(*self.running, return_exceptions=True)
            event("task.projector.stopped", worker_id=self.owner)
