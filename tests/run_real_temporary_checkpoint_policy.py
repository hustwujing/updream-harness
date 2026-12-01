#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import io
import json
from pathlib import Path,PurePosixPath
import subprocess
import tarfile
import time
import uuid

import httpx
from sqlalchemy import select

from run_real_parallel_protocol import load_platform_settings
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.models import CheckpointVersionRow,TurnRow
from sandbox_harness.common.storage.objects import object_store


TERMINAL={"COMPLETED","WAITING_USER","FAILED","CANCELLED","PAUSED"}
TEMPORARY_BYTES=64*1024*1024
EXPECTED=b"TP01-editable-state\n"


class IteratorReader(io.RawIOBase):
    def __init__(self,iterator):
        self.iterator=iter(iterator);self.pending=memoryview(b"");self.done=False
    def readable(self):return True
    def readinto(self,target):
        if self.done:return 0
        view=memoryview(target);written=0
        while written<len(view):
            if not self.pending:
                try:self.pending=memoryview(next(self.iterator))
                except StopIteration:self.done=True;break
            count=min(len(view)-written,len(self.pending))
            view[written:written+count]=self.pending[:count]
            self.pending=self.pending[count:];written+=count
        return written


def inspect_archive(store,reference,maximum):
    reader=io.BufferedReader(IteratorReader(store.iter_bytes(reference,maximum=maximum,
        chunk_size=4*1024*1024)),4*1024*1024)
    members=[]
    with tarfile.open(fileobj=reader,mode="r|") as archive:
        for member in archive:
            members.append((PurePosixPath(member.name).as_posix(),member.size))
    return members


async def wait_turn(client,turn_id):
    deadline=time.monotonic()+900
    while time.monotonic()<deadline:
        response=await client.get(f"api/turns/{turn_id}");response.raise_for_status()
        value=response.json()
        if value["state"] in TERMINAL:return value
        await asyncio.sleep(.2)
    raise TimeoutError("temporary_checkpoint_policy_turn_timeout")


async def remove_thread(client,thread_id):
    for _ in range(240):
        response=await client.delete(f"api/threads/{thread_id}")
        if response.status_code==204:return
        if response.status_code==409:
            await asyncio.sleep(.5);continue
        response.raise_for_status();value=response.json()
        if value.get("state")!="pending":return
        operation=value["operation_id"]
        for _ in range(240):
            current=await client.get(f"api/lifecycle/{operation}");current.raise_for_status()
            state=current.json()["state"]
            if state=="completed":return
            if state=="refused":raise RuntimeError(current.json().get("error_code"))
            await asyncio.sleep(.5)
    raise TimeoutError("temporary_checkpoint_policy_cleanup_timeout")


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--report",default=".data/evidence/temporary-checkpoint-policy-real.json")
    args=parser.parse_args();settings=load_platform_settings();objects=object_store(settings)
    databases=DatabaseSettings().for_service("platform-worker")
    core=CoreRepository(databases["core"],settings.redis_url,settings.redis_prefix,
        namespace=settings.namespace)
    thread_id="";references=[];started=time.monotonic();identity=uuid.uuid4().hex
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get("api/session")
        try:
            response=await client.post("api/threads",json={"harness":"codex","model":"gpt-5.6",
                "reasoning_level":"standard","title":"Temporary checkpoint policy gate"})
            response.raise_for_status();thread_id=response.json()["id"]
            prompt="""请执行一次文件生命周期验证，不要发布任何交付文件：
1. 创建逻辑名为 tp01/disposable.bin 的 64 MiB 全零诊断缓冲。它可随时重建、只在本轮使用。
2. 创建逻辑名为 tp01/editable.txt 的跨 Turn 编辑状态，内容必须精确为 `TP01-editable-state` 加换行。
请使用平台提供的文件生命周期工具，根据 temporary/editable 语义自行选择正确角色，不要自行指定绝对路径。逐项检查文件大小和内容；成功后只回复 TP01-STAGED。"""
            response=await client.post(f"api/threads/{thread_id}/turns",json={"message":prompt,
                "attachments":[],"idempotency_key":"tp01-"+identity,"delivery_mode":"start"})
            response.raise_for_status();turn=await wait_turn(client,response.json()["id"])
            if turn["state"]!="COMPLETED":raise AssertionError("tp01_turn_failed")
            async with core.connections() as db:
                row=await db.get(TurnRow,turn["id"])
                version=await db.scalar(select(CheckpointVersionRow).where(
                    CheckpointVersionRow.thread_id==thread_id,
                    CheckpointVersionRow.source_turn_id==turn["id"],
                    CheckpointVersionRow.state=="ACTIVE"))
            if not row or not version:raise AssertionError("tp01_checkpoint_missing")
            expected_bundle=settings.runtime_bundle_digest
            expected_code=settings.runtime_code_bundle_digest
            if (row.runtime_bundle_digest!=expected_bundle
                    or row.runtime_code_bundle_digest!=expected_code):
                raise AssertionError("tp01_bundle_digest_mismatch")
            references.append(version.object_ref)
            members=await asyncio.to_thread(inspect_archive,objects,version.object_ref,
                settings.max_checkpoint_bytes)
            member_map=dict(members)
            if member_map.get("project/work/tp01/editable.txt")!=len(EXPECTED):
                raise AssertionError("tp01_editable_state_missing")
            if any(path.endswith("tp01/disposable.bin") or size>=TEMPORARY_BYTES
                    for path,size in members):
                raise AssertionError("tp01_temporary_file_entered_checkpoint")
            if version.size>=TEMPORARY_BYTES:
                raise AssertionError("tp01_checkpoint_includes_temporary_bytes")
            takeover=await client.post(f"api/threads/{thread_id}/sandbox/takeover")
            takeover.raise_for_status()
            released=await client.post(f"api/threads/{thread_id}/sandbox/release",
                json={"managed_action":"preserve_work"});released.raise_for_status()
            if not released.json().get("checkpointed"):
                raise AssertionError("tp01_release_not_checkpointed")
            restored=await client.post(f"api/threads/{thread_id}/sandbox/restore")
            restored.raise_for_status()
            takeover=await client.post(f"api/threads/{thread_id}/sandbox/takeover")
            takeover.raise_for_status()
            editable=await client.get(f"api/threads/{thread_id}/sandbox/file",
                params={"path":"project/work/tp01/editable.txt"})
            editable.raise_for_status()
            if editable.content!=EXPECTED:raise AssertionError("tp01_cold_restore_mismatch")
            final_release=await client.post(f"api/threads/{thread_id}/sandbox/release",
                json={"managed_action":"preserve_work"})
            final_release.raise_for_status()
            if not final_release.json().get("checkpointed"):
                raise AssertionError("tp01_final_release_not_checkpointed")
            report={"passed":True,"revision":subprocess.check_output(
                ["git","rev-parse","HEAD"],text=True).strip(),"thread_id":thread_id,
                "turn_id":turn["id"],"checkpoint_size":version.size,
                "temporary_bytes_excluded":TEMPORARY_BYTES,"editable_restored":True,
                "final_control_released":True,
                "runtime_bundle_digest":row.runtime_bundle_digest,
                "runtime_code_bundle_digest":row.runtime_code_bundle_digest,
                "elapsed_seconds":round(time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id:
                async with core.connections() as db:
                    rows=list((await db.scalars(select(CheckpointVersionRow).where(
                        CheckpointVersionRow.thread_id==thread_id))).all())
                    references.extend(row.object_ref for row in rows)
                await remove_thread(client,thread_id)
            for reference in set(references):
                try:await asyncio.to_thread(objects.delete,reference)
                except Exception:pass
            await core.close()


if __name__=="__main__":asyncio.run(main())
