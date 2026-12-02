#!/usr/bin/env python3
"""PF06: real Ali lazy read, checkout overlay, publish and next-Turn version."""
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


async def wait_turn(client,turn_id):
    deadline=time.monotonic()+900
    while time.monotonic()<deadline:
        response=await client.get(f"api/turns/{turn_id}");response.raise_for_status();value=response.json()
        if value["state"] in TERMINAL:return value
        await asyncio.sleep(.2)
    raise TimeoutError("projectfs_lazy_turn_timeout")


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
    raise TimeoutError("projectfs_lazy_cleanup_timeout")


async def phases(client,turn_id):
    response=await client.get(f"api/turns/{turn_id}/events/history",params={"limit":500})
    response.raise_for_status();result=[]
    for row in response.json():
        phase=(row.get("payload") or {}).get("environment_phase")
        if phase and (not result or result[-1]!=phase):result.append(phase)
    return result


async def main():
    parser=argparse.ArgumentParser();parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--report",default=".data/evidence/projectfs-lazy-checkout-real.json")
    args=parser.parse_args();settings=load_platform_settings();objects=object_store(settings)
    identity=uuid.uuid4().hex;thread_id="";references=[];started=time.monotonic()
    original=("PF06-BASE-"+identity+"\n").encode();edited=("PF06-EDITED-"+identity+"\n").encode()
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get("api/session")
        try:
            response=await client.post("api/threads",json={"harness":"codex","model":"gpt-5.6",
                "reasoning_level":"standard","title":"Lazy ProjectFS checkout gate"})
            response.raise_for_status();thread_id=response.json()["id"]
            response=await client.post(f"api/threads/{thread_id}/project-files",
                params={"path":"assets/source.txt","mime":"text/plain"},content=original)
            response.raise_for_status();uploaded=response.json();references.append("sha256:"+uploaded["sha256"])
            script=("set -euo pipefail\n"
                "cache=/workspace/tmp/projectfs-cache/objects\n"
                "before=$(find \"$cache\" -type f 2>/dev/null | wc -l)\n"
                "stat /workspace/project/assets/source.txt >/dev/null\n"
                "after_stat=$(find \"$cache\" -type f 2>/dev/null | wc -l)\n"
                "test \"$before\" = \"$after_stat\"\n"
                f"test \"$(cat /workspace/project/assets/source.txt)\" = \"{original.decode().strip()}\"\n"
                "after_read=$(find \"$cache\" -type f 2>/dev/null | wc -l)\n"
                "test \"$after_read\" -eq $((before+1))\n"
                "checkout_json=\"$(sandbox-file checkout --source assets/source.txt --role editable --name source.txt)\"\n"
                "work=$(python -c 'import json,sys; print(json.loads(sys.argv[1])[\"path\"])' \"$checkout_json\")\n"
                f"printf '%s\\n' '{edited.decode().strip()}' >\"$work\"\n"
                f"test \"$(cat /workspace/project/assets/source.txt)\" = \"{edited.decode().strip()}\"\n"
                "publish_json=\"$(sandbox-file publish --source assets/source.txt)\"\n"
                "python -c 'import json,sys; value=json.loads(sys.argv[1]); assert value[\"staged\"] is True' \"$publish_json\"")
            prompt=f'''使用 commandExecution 原样执行下面脚本，不要改写、拆分或省略：
```bash
{script}
```
任一步失败时明确报告失败；全部成功后只回复 PF06-PUBLISHED。'''
            response=await client.post(f"api/threads/{thread_id}/turns",json={"message":prompt,
                "attachments":[],"idempotency_key":"pf06-first-"+identity,"delivery_mode":"start"})
            response.raise_for_status();first=await wait_turn(client,response.json()["id"])
            if first["state"]!="COMPLETED":raise AssertionError("pf06_first_turn_failed")
            first_phases=await phases(client,first["id"])
            if "mounting_project_files" not in first_phases or any(value in first_phases for value in (
                    "materializing_project_files","updating_project_files","adding_project_files")):
                raise AssertionError("pf06_lazy_phase_invalid:"+repr(first_phases))
            response=await client.get(f"api/threads/{thread_id}/project-files");response.raise_for_status()
            current=next(row for row in response.json() if row["path"]=="assets/source.txt")
            if current["version"]!=2 or current["sha256"]!=hashlib.sha256(edited).hexdigest():
                raise AssertionError("pf06_published_version_mismatch")
            references.append("sha256:"+current["sha256"])
            response=await client.get(f"api/project-files/{current['id']}");response.raise_for_status()
            if response.content!=edited:raise AssertionError("pf06_published_content_mismatch")
            verify=("set -euo pipefail\n"
                f"test \"$(cat /workspace/project/assets/source.txt)\" = \"{edited.decode().strip()}\"")
            response=await client.post(f"api/threads/{thread_id}/turns",json={"message":
                f"使用 commandExecution 原样执行：```bash\n{verify}\n```；成功后只回复 PF06-RESTORED。",
                "attachments":[],"idempotency_key":"pf06-second-"+identity,"delivery_mode":"start"})
            response.raise_for_status();second=await wait_turn(client,response.json()["id"])
            if second["state"]!="COMPLETED" or second["sandbox_id"]!=first["sandbox_id"]:
                raise AssertionError("pf06_next_turn_version_failed")
            report={"passed":True,"revision":subprocess.check_output(
                ["git","rev-parse","HEAD"],text=True).strip(),
                "started_at":datetime.now(timezone.utc).isoformat(),"thread_id":thread_id,
                "turn_ids":[first["id"],second["id"]],"sandbox_id":first["sandbox_id"],
                "first_phases":first_phases,"published_version":current["version"],
                "published_sha256":current["sha256"],"elapsed_seconds":round(time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id:await remove_thread(client,thread_id)
            for reference in set(references):
                try:await asyncio.to_thread(objects.delete,reference)
                except Exception:pass


if __name__=="__main__":asyncio.run(main())
