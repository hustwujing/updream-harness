#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import time
import uuid

import httpx
from sqlalchemy import select

from run_real_parallel_protocol import load_platform_settings
from run_real_temporary_checkpoint_policy import remove_thread, wait_turn
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.models import EventRow, TurnRow


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--report",default=".data/evidence/background-service-stop-real.json")
    args=parser.parse_args()
    settings=load_platform_settings()
    databases=DatabaseSettings().for_service("platform-worker")
    core=CoreRepository(databases["core"],settings.redis_url,settings.redis_prefix,
        namespace=settings.namespace)
    thread_id=""
    report=None
    started=time.monotonic()
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get("api/session")
        try:
            response=await client.post("api/threads",json={"harness":"codex","model":"gpt-5.6",
                "reasoning_level":"standard","title":"Preview service stop gate"})
            response.raise_for_status();thread_id=response.json()["id"]
            prompt=("Run exactly these steps in order. Start a temporary preview service with "
                "`sandbox-preview start --name preview --port 8765 --timeout 3600 -- python -m http.server "
                "8765 --bind 0.0.0.0`. Save the job ID from its JSON output. "
                "Ask `sandbox-interact question --prompt 'Preview ready for inspection' "
                "--question inspected='Was preview checked?' --option yes` and wait for its answer. "
                "After the answer, run `sandbox-preview stop JOB_ID` using the saved ID, "
                "verify JSON status `stopped`, and reply briefly. Do not leave the server running.")
            response=await client.post(f"api/threads/{thread_id}/turns",json={"message":prompt,
                "attachments":[],"idempotency_key":"service-stop-"+uuid.uuid4().hex,
                "delivery_mode":"start"})
            response.raise_for_status();turn_id=response.json()["id"]
            interaction=None;job=None;deadline=time.monotonic()+300
            while time.monotonic()<deadline:
                jobs=await client.get(f"api/turns/{turn_id}/background-jobs")
                jobs.raise_for_status()
                job=next((item for item in jobs.json() if item.get("name")=="preview"
                    and item.get("status")=="running" and item.get("lifecycle")=="service"
                    and item.get("preview_port")==8765),None)
                interactions=await client.get(f"api/threads/{thread_id}/interactions")
                interactions.raise_for_status()
                interaction=next((item for item in interactions.json()
                    if item["status"]=="pending"),None)
                if job and interaction:break
                current=await client.get(f"api/turns/{turn_id}")
                current.raise_for_status()
                if current.json()["state"] in {"COMPLETED","FAILED","CANCELLED","WAITING_USER"}:
                    raise AssertionError("service_stop_turn_ended_before_preview")
                await asyncio.sleep(.25)
            if not job or not interaction:raise TimeoutError("preview_not_ready")
            grant_response=await client.post(f"api/threads/{thread_id}/sandbox/ports/8765/grant")
            grant_response.raise_for_status();grant=grant_response.json()
            if grant["preview_url"]!=f"api/sandbox-preview/{grant['id']}/":
                raise AssertionError("preview_url_not_application_relative")
            preview=await client.get(grant["preview_url"])
            preview.raise_for_status()
            if "text/html" not in preview.headers.get("content-type",""):
                raise AssertionError("preview_proxy_content_type_mismatch")
            revoked=await client.delete(f"api/sandbox-preview/{grant['id']}")
            revoked.raise_for_status()
            answer=await client.post(f"api/interactions/{interaction['id']}/respond",
                json={"idempotency_key":"preview-checked-"+uuid.uuid4().hex,
                    "action":"answer","answers":{"inspected":"yes"}})
            answer.raise_for_status()
            turn=await wait_turn(client,turn_id)
            if turn["state"]!="COMPLETED":
                raise AssertionError("service_stop_turn_failed:"+str(turn.get("error_code")))
            async with core.connections() as db:
                row=await db.get(TurnRow,turn["id"])
                events=list((await db.scalars(select(EventRow).where(
                    EventRow.turn_id==turn["id"],EventRow.kind=="step_finished"))).all())
            if not row or row.runtime_code_bundle_digest!=settings.runtime_code_bundle_digest:
                raise AssertionError("service_stop_code_bundle_mismatch")
            payloads=[json.loads(event.payload_json) for event in events]
            stopped=[payload for payload in payloads
                if payload.get("background_job_id") and payload.get("status")=="stopped"]
            if len(stopped)!=1:
                raise AssertionError("service_stop_supervisor_receipt_missing")
            report={"passed":True,"revision":subprocess.check_output(
                ["git","rev-parse","HEAD"],text=True).strip(),"thread_id":thread_id,
                "turn_id":turn["id"],"job_id":stopped[0]["background_job_id"],
                "terminal":turn["state"],"background_status":"stopped",
                "preview_http_status":preview.status_code,
                "runtime_code_bundle_digest":row.runtime_code_bundle_digest,
                "elapsed_seconds":round(time.monotonic()-started,3)}
        finally:
            try:
                if thread_id:
                    await remove_thread(client,thread_id)
            finally:
                await core.close()
    if report is not None:
        report["cleanup"]=True
        target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
        print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)


if __name__=="__main__":asyncio.run(main())
