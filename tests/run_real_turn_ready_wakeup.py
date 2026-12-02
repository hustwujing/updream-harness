#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
import time
import uuid

import httpx


TERMINAL={"COMPLETED","WAITING_USER","FAILED","CANCELLED","PAUSED"}


async def remove_thread(client:httpx.AsyncClient,thread_id:str)->None:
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
            if current.json()["state"]=="completed":return
            if current.json()["state"]=="refused":raise RuntimeError(
                current.json().get("error_code"))
            await asyncio.sleep(.5)
    raise TimeoutError("turn_ready_cleanup_timeout")


async def main()->None:
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--report",required=True);parser.add_argument("--timeout",type=float,default=900)
    args=parser.parse_args();thread_id="";started_at=datetime.now(timezone.utc).isoformat()
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get("api/session")
        try:
            response=await client.post("api/threads",json={"harness":"deepseek",
                "model":"deepseek-v4.1-flash","reasoning_level":"standard",
                "title":"QW01 immediate Turn wakeup"})
            response.raise_for_status();thread_id=response.json()["id"]
            response=await client.post(f"api/threads/{thread_id}/turns",json={
                "message":"不要调用工具，只回复 QW01-OK。","attachments":[],
                "idempotency_key":"turn-ready-"+uuid.uuid4().hex,"delivery_mode":"start"})
            response.raise_for_status();turn_id=response.json()["id"];accepted=time.monotonic()
            first_state="QUEUED";queue_seconds=None;final=None;deadline=accepted+args.timeout
            while time.monotonic()<deadline:
                response=await client.get(f"api/turns/{turn_id}");response.raise_for_status()
                final=response.json()
                if queue_seconds is None and final["state"]!="QUEUED":
                    queue_seconds=time.monotonic()-accepted;first_state=final["state"]
                if final["state"] in TERMINAL:break
                await asyncio.sleep(.02 if queue_seconds is None else .2)
            if queue_seconds is None or queue_seconds>=2:
                raise AssertionError("turn_ready_wakeup_too_slow:"+str(queue_seconds))
            if not final or final["state"]!="COMPLETED":
                raise AssertionError("turn_ready_turn_failed:"+str(final))
            response=await client.get(f"api/threads/{thread_id}/items",params={"limit":500})
            response.raise_for_status();public="\n".join(str(row.get("summary") or "")
                for row in response.json() if row.get("type")=="agent_message")
            if "QW01-OK" not in public:raise AssertionError("turn_ready_reply_missing")
            report={"passed":True,"case":"QW01","thread_id":thread_id,"turn_id":turn_id,
                "first_state":first_state,"queue_seconds":round(queue_seconds,3),
                "state":final["state"],"revision":subprocess.check_output(
                    ["git","rev-parse","HEAD"],text=True).strip(),"started_at":started_at}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id:await remove_thread(client,thread_id)


if __name__=="__main__":asyncio.run(main())
