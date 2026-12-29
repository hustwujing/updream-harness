from __future__ import annotations

import asyncio
import hashlib
import uuid
from sandbox_harness.common.observability.observability import event
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from sandbox_harness.common.scheduling.scheduler import (GPUInventory, NodeInventory, NodeProfile)


def discover_gpus() -> tuple[GPUInventory, ...]:
    executable=shutil.which('nvidia-smi')
    if not executable:return ()
    try:
        result=subprocess.run([executable,
            '--query-gpu=index,name,memory.total,memory.free,utilization.gpu,compute_mode,mig.mode.current',
            '--format=csv,noheader,nounits'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
            timeout=10,check=False)
    except (OSError,subprocess.SubprocessError):
        return ()
    if result.returncode:return ()
    values={}
    for line in result.stdout.splitlines():
        parts=[item.strip() for item in line.split(',')]
        if len(parts)!=7:continue
        index,name,memory,memory_free,utilization,compute_mode,mig_mode=parts
        try:
            memory_mb=int(memory);memory_free_mb=int(memory_free);utilization_percent=int(utilization)
            mode=('mig' if mig_mode.lower() in {'enabled','enable'} else
                'exclusive' if 'exclusive' in compute_mode.lower() else 'shared')
            value=GPUInventory(id='gpu-'+index,type=name,memory_mb=memory_mb,
                memory_free_mb=memory_free_mb,utilization_percent=utilization_percent,mode=mode)
        except ValueError:continue
        values.setdefault(value.id,value)
    return tuple(values.values())


def disk_capacity_mb(path: Path) -> int:
    return int(shutil.disk_usage(path).free//(1024*1024))


class NodeAgent:
    def __init__(self,scheduler,*,node_id:str,generation:int,profiles:tuple[NodeProfile,...],
                 data_root:Path,cpu_total:int,memory_mb_total:int,heartbeat_seconds:float=10,
                 cached_bundle_digests:tuple[str,...]=(),
                 gpu_provider:Callable[[],tuple[GPUInventory,...]]|None=None):
        self.scheduler=scheduler;self.node_id=node_id;self.generation=generation;self.profiles=profiles
        self.data_root=data_root;self.cpu_total=cpu_total;self.memory_mb_total=memory_mb_total
        self.heartbeat_seconds=heartbeat_seconds;self.cached_bundle_digests=cached_bundle_digests
        self.gpu_provider=gpu_provider or discover_gpus
        self.stop_event=asyncio.Event()

    def inventory(self)->NodeInventory:
        try:load=__import__('os').getloadavg()[0]/max(1,self.cpu_total)
        except OSError:load=0
        try:gpus=self.gpu_provider()
        except (OSError,subprocess.SubprocessError,ValueError):gpus=()
        return NodeInventory(node_id=self.node_id,generation=self.generation,cpu_total=self.cpu_total,
            memory_mb_total=self.memory_mb_total,disk_mb_total=disk_capacity_mb(self.data_root),
            load=max(0,load),profiles=self.profiles,gpus=gpus,
            cached_bundle_digests=self.cached_bundle_digests)

    async def run_once(self)->NodeInventory:
        value=await asyncio.to_thread(self.inventory);await self.scheduler.register_node(value);return value

    async def run(self)->None:
        while not self.stop_event.is_set():
            await self.run_once()
            try:await asyncio.wait_for(self.stop_event.wait(),timeout=self.heartbeat_seconds)
            except asyncio.TimeoutError:pass

class NodeRegistrar:
    """Elect a single inventory writer independently of Job execution claims."""
    def __init__(self,node):
        self.node=node
        self.store=node.scheduler.store
        self.owner="node-"+uuid.uuid4().hex
        self.identity="job-node-"+hashlib.sha256(node.node_id.encode()).hexdigest()[:48]
        self.lease_seconds=max(12,int(node.heartbeat_seconds*3))
        self.epoch=None

    async def heartbeat(self):
        epoch=await self.store.claim_platform_leader(self.identity,self.owner,self.lease_seconds)
        if epoch is None:
            self.epoch=None
            return False
        first=self.epoch!=epoch
        inventory=await asyncio.to_thread(self.node.inventory)
        generation=await self.node.scheduler.register_node(inventory,
            registration=(self.identity,self.owner,epoch),takeover=first)
        if generation is None:
            self.epoch=None
            return False
        self.node.generation=generation
        self.epoch=epoch
        if first:
            event("scheduler.registrar.acquired",node_id=self.node.node_id,generation=generation)
            try:
                live=await self.store.pending_job_cleanup_ids()
                released=await self.node.scheduler.reap_stale_reservations(
                    self.node.node_id,generation,live)
                if released:event("scheduler.stale_reservations.released",count=len(released),node_id=self.node.node_id)
            except Exception as exc:
                event("scheduler.stale_reservations.reconcile_failed",level=40,node_id=self.node.node_id,exc=exc)
        return True

    async def run(self):
        try:
            while not self.node.stop_event.is_set():
                try:
                    await asyncio.wait_for(self.node.stop_event.wait(),timeout=self.node.heartbeat_seconds)
                    break
                except asyncio.TimeoutError:
                    pass
                try:
                    await self.heartbeat()
                except Exception as exc:
                    event("scheduler.registrar.failed",level=40,node_id=self.node.node_id,exc=exc)
        finally:
            if self.epoch is not None:
                await self.store.release_platform_leader(self.identity,self.owner,self.epoch)
