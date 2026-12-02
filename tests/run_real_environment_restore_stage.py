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


def require_environment_phase_sequence(phases:list[str])->None:
    candidates=(
        ["allocating_sandbox","configuring_runtime","materializing_project_files",
            "materializing_input","starting_harness"],
        ["allocating_sandbox","configuring_runtime","mounting_project_files",
            "materializing_input","starting_harness"],
    )
    for required in candidates:
        positions=[phases.index(value) if value in phases else -1 for value in required]
        if positions==sorted(positions) and all(value>=0 for value in positions):return
    raise AssertionError("environment_restore_phase_sequence_missing:"+repr(phases))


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
    raise TimeoutError("environment_restore_cleanup_timeout")


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--report",default=".data/evidence/environment-restore-stage-real.json")
    args=parser.parse_args();thread_id="";started=time.monotonic();seen=[];observed=[]
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get("api/session")
        try:
            response=await client.post("api/threads",json={"harness":"codex","model":"gpt-5.6",
                "reasoning_level":"standard","title":"Environment restore stage gate"})
            response.raise_for_status();thread_id=response.json()["id"]
            response=await client.post(f"api/threads/{thread_id}/turns",json={
                "message":"不要调用工具。只回复：环境恢复阶段验证完成。","attachments":[],
                "idempotency_key":"environment-restore-"+uuid.uuid4().hex,"delivery_mode":"start"})
            response.raise_for_status();turn_id=response.json()["id"]
            deadline=time.monotonic()+900;final=None
            while time.monotonic()<deadline:
                current=await client.get(f"api/turns/{turn_id}");current.raise_for_status()
                final=current.json();stage=final.get("execution_stage")
                if stage and stage not in seen:
                    seen.append(stage);observed.append({"stage":stage,
                        "elapsed_seconds":round(time.monotonic()-started,3)})
                if final["state"] in TERMINAL:break
                await asyncio.sleep(.1)
            if not final or final["state"]!="COMPLETED":
                raise AssertionError("environment_restore_turn_failed")
            required=["sandbox_wait","environment_restore","harness","completed"]
            positions=[seen.index(value) if value in seen else -1 for value in required]
            if positions!=sorted(positions) or any(value<0 for value in positions):
                raise AssertionError("environment_restore_stage_sequence_missing:"+repr(seen))
            history=await client.get(f"api/turns/{turn_id}/events/history",params={"limit":500})
            history.raise_for_status();phases=[]
            for event in history.json():
                phase=(event.get("payload") or {}).get("environment_phase")
                if phase and (not phases or phases[-1]!=phase):phases.append(phase)
            require_environment_phase_sequence(phases)
            report={"passed":True,"revision":subprocess.check_output(
                ["git","rev-parse","HEAD"],text=True).strip(),
                "started_at":datetime.now(timezone.utc).isoformat(),"thread_id":thread_id,
                "turn_id":turn_id,"stages":observed,"environment_phases":phases,
                "elapsed_seconds":round(
                    time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if thread_id:await remove_thread(client,thread_id)


if __name__=="__main__":asyncio.run(main())
