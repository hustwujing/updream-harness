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
    raise TimeoutError("project_file_parallel_cleanup_timeout")


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--files",type=int,default=4)
    parser.add_argument("--mib",type=int,default=8)
    parser.add_argument("--report",default=".data/evidence/project-file-parallel-turn-real.json")
    args=parser.parse_args()
    if not 2<=args.files<=8 or not 4<=args.mib<=32:raise ValueError("case_shape_invalid")
    settings=load_platform_settings();objects=object_store(settings);thread_id="";references=[]
    identity=uuid.uuid4().hex;started=time.monotonic();stages=[];uploaded=[]
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get("api/session")
        try:
            response=await client.post("api/threads",json={"harness":"codex","model":"gpt-5.6",
                "reasoning_level":"standard","title":"Parallel project file real gate"})
            response.raise_for_status();thread_id=response.json()["id"]
            size=args.mib*1024*1024
            for index in range(args.files):
                block=hashlib.sha256(f"{identity}:{index}".encode()).digest()
                data=(block*(size//len(block)+1))[:size];digest=hashlib.sha256(data).hexdigest()
                path=f"assets/pf02-{index}.bin"
                response=await client.post(f"api/threads/{thread_id}/project-files",
                    params={"path":path,"mime":"application/octet-stream"},content=data)
                response.raise_for_status();value=response.json()
                if value["sha256"]!=digest or value["size"]!=size:
                    raise AssertionError("project_file_upload_receipt_mismatch")
                uploaded.append({"path":path,"sha256":digest,"size":size})
                references.append("sha256:"+digest)
            expected="\n".join(f"{row['sha256']}  /workspace/project/{row['path']}"
                for row in uploaded)
            prompt=("必须实际使用 sha256sum 校验下列文件，全部匹配后只回复 PF02-OK；"
                "任一不匹配则明确报错，不要修改文件。\n"+expected)
            response=await client.post(f"api/threads/{thread_id}/turns",json={"message":prompt,
                "attachments":[],"idempotency_key":"pf02-"+identity,"delivery_mode":"start"})
            response.raise_for_status();turn_id=response.json()["id"]
            deadline=time.monotonic()+900;final=None
            while time.monotonic()<deadline:
                response=await client.get(f"api/turns/{turn_id}");response.raise_for_status()
                final=response.json();stage=final.get("execution_stage")
                if stage and stage not in stages:stages.append(stage)
                if final["state"] in TERMINAL:break
                await asyncio.sleep(.2)
            if not final or final["state"]!="COMPLETED":
                raise AssertionError("project_file_parallel_turn_failed")
            items=await client.get(f"api/threads/{thread_id}/items");items.raise_for_status()
            replies=[row.get("summary","") for row in items.json()
                if row.get("turn_id")==turn_id and row.get("type")=="agent_message"]
            if not any("PF02-OK" in value for value in replies):
                raise AssertionError("project_file_parallel_digest_verification_missing")
            descriptors={}
            for name in ("api","platform-worker"):
                value=json.loads((settings.data_root/"service-current"/(name+".json")).read_text())
                descriptors[name]=value["digest"]
            report={"passed":True,"revision":subprocess.check_output(
                ["git","rev-parse","HEAD"],text=True).strip(),
                "started_at":datetime.now(timezone.utc).isoformat(),"thread_id":thread_id,
                "turn_id":turn_id,"sandbox_id":final["sandbox_id"],"stages":stages,
                "files":args.files,"bytes":sum(row["size"] for row in uploaded),
                "service_releases":descriptors,"elapsed_seconds":round(
                    time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id:await remove_thread(client,thread_id)
            for reference in references:await asyncio.to_thread(objects.delete,reference)


if __name__=="__main__":asyncio.run(main())
