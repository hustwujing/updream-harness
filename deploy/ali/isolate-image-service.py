#!/usr/bin/env python3
"""Constrain and connect the materialized inference dependency."""
import shutil
from pathlib import Path


def replace_verified(source: str, before: str, after: str, count: int) -> str:
    if source.count(before)==count:return source.replace(before,after)
    if source.count(before)==0 and source.count(after)==count:return source
    raise RuntimeError('image_service_dependency_shape_changed')


def isolate(service_root: Path) -> None:
    root=Path(__file__).resolve().parents[2]
    client=root/'deploy/ali/image-inference-gpu-scheduler.py'
    inventory=root/'deploy/ali/image-inference-gpu-inventory.py'
    shutil.copyfile(client,service_root/'media_core'/'gpu_scheduler_client.py')
    shutil.copyfile(inventory,service_root/'media_core'/'gpu.py')
    scheduler=service_root/'media_core'/'scheduler.py';source=scheduler.read_text()
    source=replace_verified(source,'from .gpu import GPULease, GPULeaseGroup',
        'from .gpu_scheduler_client import GPULease, GPULeaseGroup',1)
    source=replace_verified(source,
        'GPULeaseGroup(Path("/data/wujing03/.media-gpu-leases"), self.gpu_indices, min_vram_mb, gpu_count)',
        'GPULeaseGroup(None, self.gpu_indices, min_vram_mb, gpu_count, job_id=job["id"], generation=int(job.get("attempt", 0))+1)',1)
    source=replace_verified(source,
        'GPULease(Path("/data/wujing03/.media-gpu-leases"), self.gpu_indices, min_vram_mb)',
        'GPULease(None, self.gpu_indices, min_vram_mb, job_id=job["id"], generation=int(job.get("attempt", 0))+1)',1)
    compile(source,str(scheduler),'exec')
    if scheduler.read_text()!=source:scheduler.write_text(source)
    worker=service_root/'service'/'worker.py';source=worker.read_text()
    source=replace_verified(source,
        '    for directory in (input_dir, comfy_output, temp_dir):',
        '    user_dir = ctx.job_dir / "comfy-user"\n'
        '    for directory in (input_dir, comfy_output, temp_dir, user_dir):',1)
    source=replace_verified(source,
        '        "--extra-model-paths-config", str(EXTRA_MODELS),',
        '        "--user-directory", str(user_dir), "--extra-model-paths-config", str(EXTRA_MODELS),',1)
    compile(source,str(worker),'exec')
    if worker.read_text()!=source:worker.write_text(source)


if __name__=='__main__':
    root=Path(__file__).resolve().parents[2]
    if root!=Path('/data/wujing02/sandbox-harness-platform-parallel-ali').resolve():
        raise RuntimeError('unexpected_project_root')
    isolate(root/'.data/services/image-layered')
