#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

import httpx

from run_real_parallel_protocol import load_platform_settings
from sandbox_harness.common.storage.objects import object_store


TERMINAL={"COMPLETED","WAITING_USER","FAILED","CANCELLED","PAUSED"}


async def remove_thread(client,thread_id):
    for _ in range(240):
        response=await client.delete(f"api/threads/{thread_id}")
        if response.status_code==204:return
        if response.status_code==409:await asyncio.sleep(.5);continue
        response.raise_for_status();value=response.json()
        if value.get("state")!="pending":return
        operation=value["operation_id"]
        for _ in range(240):
            current=await client.get(f"api/lifecycle/{operation}");current.raise_for_status()
            state=current.json()["state"]
            if state=="completed":return
            if state=="refused":raise RuntimeError(current.json().get("error_code"))
            await asyncio.sleep(.5)
    raise TimeoutError("incremental_reuse_cleanup_timeout")


async def wait_turn(client,turn_id):
    deadline=time.monotonic()+900
    while time.monotonic()<deadline:
        response=await client.get(f"api/turns/{turn_id}");response.raise_for_status()
        value=response.json()
        if value["state"] in TERMINAL:return value
        await asyncio.sleep(.2)
    raise TimeoutError("incremental_reuse_turn_timeout")


async def phases(client,turn_id):
    response=await client.get(f"api/turns/{turn_id}/events/history",params={"limit":500})
    response.raise_for_status();result=[]
    for event in response.json():
        phase=(event.get("payload") or {}).get("environment_phase")
        if phase and (not result or result[-1]!=phase):result.append(phase)
    return result


async def main():
    parser=argparse.ArgumentParser();parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--mib",type=int,default=4)
    parser.add_argument("--report",default=".data/evidence/project-file-incremental-reuse-real.json")
    args=parser.parse_args();settings=load_platform_settings();objects=object_store(settings)
    identity=uuid.uuid4().hex;thread_id="";references=[];current={};started=time.monotonic()
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get("api/session")
        async def upload(path,index,version):
            size=args.mib*1024*1024;block=hashlib.sha256(
                f"{identity}:{index}:{version}".encode()).digest();data=(block*(size//32+1))[:size]
            digest=hashlib.sha256(data).hexdigest();response=await client.post(
                f"api/threads/{thread_id}/project-files",params={"path":path,
                    "mime":"application/octet-stream"},content=data)
            response.raise_for_status();value=response.json();references.append("sha256:"+digest)
            if value["sha256"]!=digest:raise AssertionError("upload_digest_mismatch")
            current[path]={"id":value["id"],"sha256":digest,"size":size};return value
        async def submit(label,verify=False):
            expected="\n".join(f"{row['sha256']}  /workspace/project/{path}"
                for path,row in sorted(current.items()))
            message=(("必须实际使用 sha256sum 校验下列文件，全部匹配后只回复 "+label+
                "；任一不匹配则明确报错。\n"+expected) if verify else
                "不要调用工具。只回复："+label)
            response=await client.post(f"api/threads/{thread_id}/turns",json={"message":message,
                "attachments":[],"idempotency_key":label.lower()+"-"+uuid.uuid4().hex,
                "delivery_mode":"start"});response.raise_for_status()
            return await wait_turn(client,response.json()["id"])
        try:
            response=await client.post("api/threads",json={"harness":"codex","model":"gpt-5.6",
                "reasoning_level":"standard","title":"Incremental Project File reuse gate"})
            response.raise_for_status();thread_id=response.json()["id"]
            for index in range(4):await upload(f"assets/file-{index}.bin",index,1)
            first=await submit("PF03-FIRST")
            if first["state"]!="COMPLETED":raise AssertionError("first_turn_failed")
            second=await submit("PF03-REUSED")
            if second["state"]!="COMPLETED" or second["sandbox_id"]!=first["sandbox_id"]:
                raise AssertionError("retained_sandbox_not_reused")
            second_phases=await phases(client,second["id"])
            if "mounting_project_files" not in second_phases or any(value in second_phases for value in
                    ("materializing_project_files","updating_project_files","adding_project_files",
                     "deleting_project_files","reusing_project_files")):
                raise AssertionError("unchanged_snapshot_was_not_lazy:"+repr(second_phases))

            await upload("assets/file-1.bin",1,2)
            await upload("assets/file-added.bin",9,1)
            deleted=current.pop("assets/file-3.bin")
            response=await client.delete(f"api/project-files/{deleted['id']}");response.raise_for_status()
            third=await submit("PF03-DIFF-OK",verify=True)
            if third["state"]!="COMPLETED" or third["sandbox_id"]!=first["sandbox_id"]:
                raise AssertionError("incremental_turn_failed")
            third_phases=await phases(client,third["id"])
            if "mounting_project_files" not in third_phases or any(value in third_phases for value in
                    ("materializing_project_files","updating_project_files","adding_project_files",
                     "deleting_project_files","reusing_project_files")):
                raise AssertionError("lazy_manifest_phase_set_invalid:"+repr(third_phases))
            items=await client.get(f"api/threads/{thread_id}/items");items.raise_for_status()
            if not any(row.get("turn_id")==third["id"] and "PF03-DIFF-OK" in row.get("summary","")
                    for row in items.json() if row.get("type")=="agent_message"):
                raise AssertionError("harness_digest_verification_missing")
            report={"passed":True,"revision":subprocess.check_output(
                ["git","rev-parse","HEAD"],text=True).strip(),
                "started_at":datetime.now(timezone.utc).isoformat(),"thread_id":thread_id,
                "sandbox_id":first["sandbox_id"],"turn_ids":[first["id"],second["id"],third["id"]],
                "unchanged_phases":second_phases,"diff_phases":third_phases,
                "files":len(current),"bytes":sum(row["size"] for row in current.values()),
                "elapsed_seconds":round(time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id:await remove_thread(client,thread_id)
            for reference in references:await asyncio.to_thread(objects.delete,reference)


if __name__=="__main__":asyncio.run(main())
