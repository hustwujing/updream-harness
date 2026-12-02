#!/usr/bin/env python3
"""PF08: real staged publish survives PlatformWorker SIGKILL without duplicate version."""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import uuid

import httpx

from run_real_parallel_protocol import load_platform_settings
from sandbox_harness.common.storage.objects import object_store


TERMINAL={"COMPLETED","WAITING_USER","FAILED","CANCELLED","PAUSED"}


async def wait_turn(client,turn_id,timeout=900):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        response=await client.get(f"api/turns/{turn_id}");response.raise_for_status();value=response.json()
        if value["state"] in TERMINAL:return value
        await asyncio.sleep(.25)
    raise TimeoutError("projectfs_publish_recovery_timeout")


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
            if current.json()["state"]=="completed":return
            if current.json()["state"]=="refused":raise RuntimeError(current.json().get("error_code"))
            await asyncio.sleep(.5)
    raise TimeoutError("projectfs_publish_recovery_cleanup_timeout")


def kill_restart(unit):
    old=int(subprocess.check_output(["systemctl","show",unit,"-p","MainPID","--value"],
        text=True).strip() or 0)
    if old<=0:raise RuntimeError("platform_worker_pid_missing")
    os.kill(old,signal.SIGKILL);deadline=time.monotonic()+60
    while time.monotonic()<deadline:
        current=int(subprocess.check_output(["systemctl","show",unit,"-p","MainPID","--value"],
            text=True).strip() or 0)
        if current>0 and current!=old and subprocess.run(
                ["systemctl","is-active","--quiet",unit]).returncode==0:return old,current
        time.sleep(.25)
    raise TimeoutError("platform_worker_restart_timeout")


async def main():
    parser=argparse.ArgumentParser();parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--platform-worker-unit",default="sandbox-harness-parallel-ali-platform-worker.service")
    parser.add_argument("--report",default=".data/evidence/projectfs-publish-recovery-real.json")
    args=parser.parse_args();settings=load_platform_settings();objects=object_store(settings)
    identity=uuid.uuid4().hex;thread_id="";references=[];started=time.monotonic()
    original=("PF08-BASE-"+identity+"\n").encode();edited=("PF08-EDITED-"+identity+"\n").encode()
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get("api/session")
        try:
            response=await client.post("api/threads",json={"harness":"codex","model":"gpt-5.6",
                "reasoning_level":"standard","title":"ProjectFS publish recovery gate"})
            response.raise_for_status();thread_id=response.json()["id"]
            response=await client.post(f"api/threads/{thread_id}/project-files",
                params={"path":"assets/source.txt","mime":"text/plain"},content=original)
            response.raise_for_status();references.append("sha256:"+response.json()["sha256"])
            script=("set -euo pipefail\n"
                "checkout_json=\"$(sandbox-file checkout --source assets/source.txt --role editable --name source.txt)\"\n"
                "work=$(python -c 'import json,sys; print(json.loads(sys.argv[1])[\"path\"])' \"$checkout_json\")\n"
                f"printf '%s\\n' '{edited.decode().strip()}' >\"$work\"\n"
                "sandbox-file publish --source assets/source.txt >/dev/null\n"
                "printf ready >/workspace/project/work/pf08-ready\n"
                "sleep 20\n")
            prompt=f'''使用 commandExecution 原样执行下面脚本，不要拆分：
```bash
{script}
```
成功后只回复 PF08-RECOVERED。'''
            response=await client.post(f"api/threads/{thread_id}/turns",json={"message":prompt,
                "attachments":[],"idempotency_key":"pf08-"+identity,"delivery_mode":"start"})
            response.raise_for_status();turn_id=response.json()["id"]
            deadline=time.monotonic()+300;ready=False
            while time.monotonic()<deadline:
                marker=await client.get(f"api/threads/{thread_id}/sandbox/file",
                    params={"path":"project/work/pf08-ready"})
                if marker.status_code==200 and marker.content==b"ready":ready=True;break
                await asyncio.sleep(.25)
            if not ready:raise AssertionError("pf08_publish_stage_not_observed")
            old_pid,new_pid=await asyncio.to_thread(kill_restart,args.platform_worker_unit)
            final=await wait_turn(client,turn_id)
            if final["state"]!="COMPLETED":raise AssertionError("pf08_turn_not_recovered")
            response=await client.get(f"api/threads/{thread_id}/project-files/history",
                params={"path":"assets/source.txt"});response.raise_for_status();history=response.json()
            if (len(history)!=2 or [row["version"] for row in history]!=[2,1]
                    or history[0]["sha256"]!=hashlib.sha256(edited).hexdigest()):
                raise AssertionError("pf08_duplicate_or_missing_version:"+repr(history))
            references.extend("sha256:"+row["sha256"] for row in history)
            report={"passed":True,"revision":subprocess.check_output(
                ["git","rev-parse","HEAD"],text=True).strip(),
                "started_at":datetime.now(timezone.utc).isoformat(),"thread_id":thread_id,
                "turn_id":turn_id,"sandbox_id":final["sandbox_id"],"old_pid":old_pid,
                "new_pid":new_pid,"versions":[row["version"] for row in history],
                "published_sha256":history[0]["sha256"],
                "elapsed_seconds":round(time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id:await remove_thread(client,thread_id)
            for reference in set(references):
                try:await asyncio.to_thread(objects.delete,reference)
                except Exception:pass


if __name__=="__main__":asyncio.run(main())
