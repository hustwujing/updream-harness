from __future__ import annotations

import asyncio
import os
from pathlib import Path
import signal

from sandbox_harness.common.configuration.config import (Settings, load_settings)
from sandbox_harness.common.configuration.databases import (DatabaseSettings)
from sandbox_harness.services.controlled_worker.controlled_media_adapter import (ControlledMediaOperationAdapter)
from sandbox_harness.common.execution.job_worker import (JobWorker)
from sandbox_harness.common.storage.objects import (object_store)
from sandbox_harness.common.observability.observability import (configure)
from sandbox_harness.common.scheduling.gpu_client import (GPUSchedulerClient)
from sandbox_harness.common.db.core import (CoreRepository)


REQUIRED_RUNTIME_PATHS=(
    'envs/sam3/bin/python','envs/face-makeup/bin/python','lib-director-vF/src',
    'models/sam3/sam3.pt','models/ZIM/zim-anything-vitl/zim_vit_l_2092',
    'envs/media-foundation/bin/python','models/media-foundation/faster-whisper-small/model.bin',
    'models/sam3/sam3/__init__.py','models/ZIM/source/zim_anything/__init__.py',
    'models/ZIM/source/zim_config/__init__.py',
)


def validate_runtime(settings:Settings)->Path:
    declared=settings.controlled_runtime_root.absolute();data_root=settings.data_root.resolve()
    if not declared.is_relative_to(data_root) or declared==data_root:
        raise ValueError('Controlled Runtime entry must remain below Parallel data root')
    root=declared.resolve()
    if settings.backend!='fake' and not root.is_relative_to(Path('/data/wujing02')):
        raise ValueError('Controlled Runtime target must remain below /data/wujing02')
    if not settings.controlled_runtime_digest:raise ValueError('controlled_runtime_digest_required')
    missing=[value for value in REQUIRED_RUNTIME_PATHS if not (root/value).exists()]
    if missing:raise ValueError('Controlled Runtime is incomplete: '+','.join(missing))
    return root


async def serve(settings:Settings,*,stop_event:asyncio.Event|None=None)->None:
    if os.geteuid()!=0:raise RuntimeError('controlled_worker_requires_root')
    runtime=validate_runtime(settings)
    database_url=DatabaseSettings().for_service("controlled-worker")["core"]
    store=CoreRepository(database_url,settings.redis_url,settings.redis_prefix,
        namespace=settings.namespace,**settings.handoff_options)
    objects=object_store(settings);scheduler=GPUSchedulerClient(
        settings.gpu_scheduler_url,settings.gpu_scheduler_token,
        owner_service='controlled-worker')
    adapter=ControlledMediaOperationAdapter(scheduler=scheduler,store=store,objects=objects,
        settings=settings,gpu_health=None)
    worker=JobWorker(store,{'image.segment':adapter,'audio.transcribe':adapter},
        node_id=settings.controlled_node_id,concurrency=settings.controlled_worker_concurrency,
        recovery_concurrency=settings.job_recovery_concurrency,
        lease_seconds=settings.job_lease_seconds)
    await store.initialize()
    stop=stop_event or asyncio.Event();loop=asyncio.get_running_loop()
    if stop_event is None:
        for name in (signal.SIGTERM,signal.SIGINT):
            try:loop.add_signal_handler(name,stop.set)
            except NotImplementedError:pass
    worker_task=asyncio.create_task(worker.run(),name='controlled-job-worker')
    stop_task=asyncio.create_task(stop.wait(),name='controlled-service-stop')
    try:
        done,_=await asyncio.wait((worker_task,stop_task),return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task is not stop_task and task.exception():raise task.exception()
    finally:
        worker.stop_event.set();stop.set()
        await asyncio.gather(worker_task,return_exceptions=True)
        stop_task.cancel();await asyncio.gather(stop_task,return_exceptions=True)
        await store.close()


def run()->None:
    settings=load_settings();configure('controlled-worker',settings.data_root/'logs',settings)
    asyncio.run(serve(settings))


if __name__ == "__main__":
    run()
