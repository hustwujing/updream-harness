"""Materialized image inference must use the central GPU Scheduler."""
import importlib.util
from pathlib import Path
import shutil
import sys

import pytest


ROOT=Path(__file__).resolve().parents[1]
SERVICE=ROOT/'.data/services/image-layered'
pytestmark=pytest.mark.skipif(not (SERVICE/'media_core/scheduler.py').is_file(),
    reason='requires the locally materialized inference service')


def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module
    spec.loader.exec_module(module);return module


def test_image_inference_overlay_uses_central_scheduler_and_is_idempotent(tmp_path):
    service=tmp_path/'service-root'
    for relative in ['media_core/scheduler.py','service/worker.py']:
        target=service/relative;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(SERVICE/relative,target)
    module=load('isolate_image_service',ROOT/'deploy/ali/isolate-image-service.py')
    module.isolate(service);module.isolate(service)
    scheduler=(service/'media_core/scheduler.py').read_text()
    client=(service/'media_core/gpu_scheduler_client.py').read_text()
    inventory=(service/'media_core/gpu.py').read_text()
    worker=(service/'service/worker.py').read_text()
    assert 'from .gpu_scheduler_client import GPULease, GPULeaseGroup' in scheduler
    assert '.media-gpu-leases' not in scheduler
    assert 'job_id=job["id"]' in scheduler and 'generation=int(job.get("attempt", 0))+1' in scheduler
    assert '/v1/reservations' in client and 'SANDBOX_HARNESS_GPU_SCHEDULER_TOKEN' in client
    assert 'fcntl' not in inventory and 'GPULease' not in inventory
    assert '"--user-directory", str(user_dir)' in worker
    compile(scheduler,str(service/'media_core/scheduler.py'),'exec')
    compile(client,str(service/'media_core/gpu_scheduler_client.py'),'exec')
    compile(inventory,str(service/'media_core/gpu.py'),'exec')
