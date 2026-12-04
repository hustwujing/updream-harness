#!/usr/bin/env python3
"""Real deployed task-mode cases covering Agent, Provider, Operation and control flows."""
import argparse
import asyncio
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import time
import uuid
import wave

import httpx


ROOT = Path(__file__).resolve().parents[1]
CASES = {value["id"]: value for value in json.loads(
    (ROOT / "web/src/task-cases.json").read_text())}
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


def fixture_bytes(value):
    if value.get("fixture") != "tone":
        return value.get("content", "").encode()
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(16000)
        wav.writeframes(b"".join(struct.pack("<h", round(6000 * math.sin(
            2 * math.pi * 330 * index / 16000))) for index in range(32000)))
    return output.getvalue()


async def cleanup(client, task_id):
    for _ in range(120):
        response = await client.delete(f"api/tasks/{task_id}")
        if response.status_code == 404:
            return
        if response.status_code == 202:
            operation = response.json().get("operation_id")
            if not operation:
                return
            for _ in range(120):
                state = await client.get(f"api/lifecycle/{operation}")
                if state.status_code == 404:
                    return
                state.raise_for_status()
                if state.json()["state"] == "completed":
                    return
                await asyncio.sleep(.5)
        await asyncio.sleep(.5)
    raise TimeoutError("task_cleanup_timeout")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, choices=sorted(CASES))
    parser.add_argument("--base-url", default="http://127.0.0.1:24767/")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--report", required=True)
    parser.add_argument("--harness", default="codex")
    args = parser.parse_args();case=CASES[args.case];task_id="";seen_actions=[];started=time.monotonic()
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.get("api/session")
        try:
            attachments=[]
            for source in case["files"]:
                response=await client.post("api/uploads",params={"name":source["name"],
                    "mime":source["type"]},content=fixture_bytes(source))
                response.raise_for_status();attachments.append(response.json())
            request={"message":case["input"],"idempotency_key":uuid.uuid4().hex,
                "harness":args.harness,"attachments":attachments}
            if operation:=case.get("operation"):
                catalog=(await client.get("api/tasks/catalog")).json()["operations"]
                descriptor=next(row for row in catalog
                    if row["descriptor_id"]==operation["descriptor_id"])
                request.update(operation={**operation,**descriptor,"idempotency_key":uuid.uuid4().hex},
                    input_roles=case.get("inputRoles",{}))
            response=await client.post("api/tasks",json=request);response.raise_for_status()
            task_id=response.json()["task_id"];deadline=time.monotonic()+args.timeout
            pause_requested=False;resumed=False;cancel_requested=False;final=None
            while time.monotonic()<deadline:
                response=await client.get(f"api/tasks/{task_id}");response.raise_for_status();final=response.json()
                for action in final.get("pending_actions",[]):
                    identity=(action["action_id"],action["version"])
                    if identity in seen_actions:continue
                    seen_actions.append(identity)
                    answers={question["id"]:(question.get("options") or ["继续"])[0]
                             for question in action.get("questions",[])}
                    decision="answer" if "answer" in action["decisions"] else "approve"
                    replied=await client.post(f"api/tasks/{task_id}/actions/{action['action_id']}/respond",
                        json={"idempotency_key":uuid.uuid4().hex,"version":action["version"],
                              "action":decision,"answers":answers})
                    replied.raise_for_status()
                if args.case=="cancel-drill" and final["status"]=="RUNNING" and not cancel_requested:
                    cancelled=await client.post(f"api/tasks/{task_id}/cancel");cancelled.raise_for_status()
                    cancel_requested=True
                if args.case=="pause-resume-drill" and final["status"]=="RUNNING" and not pause_requested:
                    paused=await client.post(f"api/tasks/{task_id}/pause");paused.raise_for_status()
                    pause_requested=True
                if args.case=="pause-resume-drill" and final["status"]=="PAUSED" and not resumed:
                    resumed_response=await client.post(f"api/tasks/{task_id}/resume",
                        json={"pause_generation":final["pause_generation"]})
                    resumed_response.raise_for_status();resumed=True
                if final["status"] in TERMINAL:
                    break
                await asyncio.sleep(.5)
            else:raise TimeoutError("task_case_timeout")
            if args.case=="cancel-drill":
                if final["status"]!="CANCELLED" or final.get("result",{}).get("artifacts"):
                    raise AssertionError("cancel_task_contract_failed")
            elif final["status"]!="SUCCEEDED":
                raise AssertionError("task_not_successful:"+json.dumps(final.get("error",{}),ensure_ascii=False))
            artifacts={row["path"] for row in final.get("result",{}).get("artifacts",[])}
            if args.case=="data-audit" and not {"report.md","clean-orders.csv","region-totals.json"}<=artifacts:
                raise AssertionError("data_audit_artifacts_missing:"+repr(artifacts))
            if args.case=="media-kit":
                kinds={row["kind"] for row in final["result"]["media"]}
                if not {"image","video","audio","model3d"}<=kinds:
                    raise AssertionError("media_kinds_missing:"+repr(kinds))
            if args.case=="site-release" and not any(
                    site["status"]=="active" and site["public_url"] for site in final["result"]["sites"]):
                raise AssertionError("published_site_missing")
            if args.case=="audio-pipeline" and not {"processed-tone.mp3"}<=artifacts:
                raise AssertionError("audio_operation_output_missing:"+repr(artifacts))
            if args.case=="pause-resume-drill":
                if not pause_requested or not resumed:
                    raise AssertionError("pause_resume_not_exercised")
                artifact=next((row for row in final["result"]["artifacts"]
                    if row["path"]=="pause-resume.json"),None)
                if not artifact:raise AssertionError("pause_result_missing")
                value=(await client.get(f"api/tasks/{task_id}/artifacts/{artifact['id']}")).json()
                if value!={"executions":1,"result":"resumed"}:raise AssertionError("pause_replayed")
            report={"passed":True,"case":args.case,"task_id":task_id,"status":final["status"],
                "actions":len(seen_actions),"paused":pause_requested,"resumed":resumed,
                "revision":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                "elapsed_seconds":round(time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if task_id:await cleanup(client,task_id)


if __name__=="__main__":asyncio.run(main())
