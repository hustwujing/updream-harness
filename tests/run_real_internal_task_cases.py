#!/usr/bin/env python3
"""Real deployed task-mode cases covering Agent, Provider, Operation and control flows."""
import argparse
import asyncio
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import time
import uuid
import wave

import httpx
import asyncpg
from dotenv import dotenv_values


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


async def cleanup(client, task_id, headers):
    for _ in range(120):
        response = await client.delete(f"api/tasks/{task_id}",headers=headers)
        if response.status_code == 404:
            return
        if response.status_code == 202:
            listed=await client.get("api/tasks",headers=headers)
            listed.raise_for_status()
            if not any(row["task_id"]==task_id for row in listed.json()["items"]):return
        await asyncio.sleep(.5)
    raise TimeoutError("task_cleanup_timeout")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, choices=sorted(CASES))
    parser.add_argument("--base-url", default="http://127.0.0.1:24768/")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--report", required=True)
    parser.add_argument("--harness", default="codex")
    args = parser.parse_args();case=CASES[args.case];task_id="";seen_actions=[];started=time.monotonic()
    extern_user_id="real-task-"+args.case+"-"+uuid.uuid4().hex[:12]
    b_headers={"X-Extern-User-Id":extern_user_id}
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        try:
            attachments=[]
            for source in case["files"]:
                response=await client.post("api/uploads",params={"name":source["name"],
                    "mime":source["type"]},content=fixture_bytes(source),headers=b_headers)
                response.raise_for_status();attachments.append(response.json())
            request={"message":case["input"],"idempotency_key":uuid.uuid4().hex,
                "harness":args.harness,"attachments":attachments}
            if case.get("deliverables"):request["deliverables"]=case["deliverables"]
            if operation:=case.get("operation"):
                catalog=(await client.get("api/tasks/catalog",headers=b_headers)).json()["operations"]
                descriptor=next(row for row in catalog
                    if row["descriptor_id"]==operation["descriptor_id"])
                request.update(operation={**operation,**descriptor,"idempotency_key":uuid.uuid4().hex},
                    input_roles=case.get("inputRoles",{}))
            response=await client.post("api/tasks",json=request,headers=b_headers);response.raise_for_status()
            task_id=response.json()["task_id"];deadline=time.monotonic()+args.timeout
            pause_requested=False;resumed=False;cancel_requested=False;final=None;status_history=[]
            pending_observed=False;generations=[]
            while time.monotonic()<deadline:
                response=await client.get(f"api/tasks/{task_id}",headers=b_headers)
                if response.status_code==202:
                    pending_observed=True
                    await asyncio.sleep(response.json().get("retry_after_ms",1000)/1000)
                    continue
                response.raise_for_status();final=response.json()
                status_history.append(final["status"])
                if "generation" in final:
                    if generations and final["generation"]<generations[-1]:
                        raise AssertionError("projection_generation_regressed")
                    generations.append(final["generation"])
                for action in final.get("pending_actions",[]):
                    identity=(action["action_id"],action["version"])
                    if identity in seen_actions:continue
                    seen_actions.append(identity)
                    answers={question["id"]:(question.get("options") or ["继续"])[0]
                             for question in action.get("questions",[])}
                    decision="answer" if "answer" in action["decisions"] else "approve"
                    replied=await client.post(f"api/tasks/{task_id}/actions/{action['action_id']}/respond",
                        json={"idempotency_key":uuid.uuid4().hex,"version":action["version"],
                              "action":decision,"answers":answers},headers=b_headers)
                    replied.raise_for_status()
                if args.case=="cancel-drill" and final["status"]=="RUNNING" and not cancel_requested:
                    cancelled=await client.post(f"api/tasks/{task_id}/cancel",headers=b_headers);cancelled.raise_for_status()
                    cancel_requested=True
                if args.case=="pause-resume-drill" and final["status"]=="RUNNING" and not pause_requested:
                    paused=await client.post(f"api/tasks/{task_id}/pause",headers=b_headers);paused.raise_for_status()
                    pause_requested=True
                if args.case=="pause-resume-drill" and final["status"]=="PAUSED" and not resumed:
                    resumed_response=await client.post(f"api/tasks/{task_id}/resume",
                        json={"pause_generation":final["pause_generation"]},headers=b_headers)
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
            result_response=await client.get(f"api/tasks/{task_id}/result",headers=b_headers)
            result_response.raise_for_status();final["result"]=result_response.json()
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
                value=(await client.get(f"api/tasks/{task_id}/artifacts/{artifact['id']}",headers=b_headers)).json()
                if value!={"executions":1,"result":"resumed"}:raise AssertionError("pause_replayed")
            if args.case=="confirmation-drill":
                if not seen_actions:raise AssertionError("confirmation_not_observed")
                artifact=next((row for row in final["result"]["artifacts"]
                    if row["path"]=="confirmation-result.json"),None)
                if not artifact:raise AssertionError("confirmation_result_missing")
                value=(await client.get(f"api/tasks/{task_id}/artifacts/{artifact['id']}",headers=b_headers)).json()
                if value!={"confirmed":True,"source":"external-b-client"}:
                    raise AssertionError("confirmation_result_invalid")
            if args.case=="completion-contract-drill":
                artifact=next((row for row in final["result"]["artifacts"]
                    if row["path"]=="completion-proof.json"),None)
                if not artifact:raise AssertionError("completion_proof_missing")
                value=(await client.get(f"api/tasks/{task_id}/artifacts/{artifact['id']}",
                    headers=b_headers)).json()
                if value!={"phase":2,"continued":True}:raise AssertionError(
                    "completion_proof_invalid")
                deployed=dotenv_values(ROOT/".data/config/platform.env")
                database=str(deployed.get("SANDBOX_HARNESS_CORE_DATABASE_URL","")).replace(
                    "+asyncpg","")
                connection=await asyncpg.connect(database)
                try:
                    turns=await connection.fetch("SELECT id,internal,task_decision FROM turns "
                        "WHERE thread_id=$1 ORDER BY created_at",task_id)
                    task=await connection.fetchrow("SELECT completion_state,continuation_count "
                        "FROM internal_tasks WHERE id=$1",task_id)
                finally:await connection.close()
                if (len(turns)!=2 or turns[0]["task_decision"]!="continue"
                        or turns[1]["task_decision"]!="complete" or not turns[1]["internal"]
                        or task["completion_state"]!="SUCCEEDED" or task["continuation_count"]!=1):
                    raise AssertionError("completion_turn_contract_invalid")
            continuation_evidence={}
            if args.case=="podcast-to-social-video":
                deployed=dotenv_values(ROOT/".data/config/platform.env")
                database=str(deployed.get("SANDBOX_HARNESS_CORE_DATABASE_URL", ""))
                database=database.replace("+asyncpg","")
                if not database:raise AssertionError("core_database_unavailable_for_continuation_evidence")
                connection=await asyncpg.connect(database)
                try:
                    turns=await connection.fetch("SELECT id,internal,runtime_code_bundle_digest FROM turns WHERE thread_id=$1 ORDER BY created_at",task_id)
                    jobs=await connection.fetch("SELECT descriptor_id,origin_turn_id,state FROM jobs WHERE thread_id=$1 ORDER BY created_at",task_id)
                    errors=await connection.fetch("SELECT summary FROM items WHERE thread_id=$1 AND type='error'",task_id)
                finally:await connection.close()
                internal_ids={row["id"] for row in turns if row["internal"]}
                operation_rows=[row for row in jobs if row["descriptor_id"] in {
                    "audio.process","audio.transcribe"}]
                if [row["descriptor_id"] for row in operation_rows] != ["audio.process","audio.transcribe"]:
                    raise AssertionError("continuation_operations_missing")
                if any(row["origin_turn_id"] not in internal_ids or row["state"]!="SUCCEEDED"
                       for row in operation_rows):
                    raise AssertionError("continuation_operation_identity_invalid")
                if len({row["origin_turn_id"] for row in operation_rows})!=2:
                    raise AssertionError("continuation_turn_identity_reused")
                expected=str(deployed.get("SANDBOX_HARNESS_RUNTIME_CODE_BUNDLE_DIGEST", ""))
                if not expected or any(row["runtime_code_bundle_digest"]!=expected for row in turns):
                    raise AssertionError("continuation_code_bundle_not_frozen")
                if any("capability" in row["summary"].lower() for row in errors):
                    raise AssertionError("continuation_capability_error")
                continuation_evidence={"turn_count":len(turns),
                    "operation_origins":[row["origin_turn_id"] for row in operation_rows],
                    "runtime_code_bundle_digest":expected}
            report={"passed":True,"case":args.case,"task_id":task_id,"status":final["status"],
                "actions":len(seen_actions),"paused":pause_requested,"resumed":resumed,
                "projection_pending_observed":pending_observed,
                "projection_generations":generations,
                "status_history":status_history,
                "extern_user_id":extern_user_id,
                **continuation_evidence,
                "revision":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                "elapsed_seconds":round(time.monotonic()-started,3)}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if task_id:await cleanup(client,task_id,b_headers)


if __name__=="__main__":asyncio.run(main())
