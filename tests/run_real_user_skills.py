#!/usr/bin/env python3
"""Real owner-scoped private Skill discovery, execution, upgrade and deletion case."""
import argparse,asyncio,json,os,subprocess,time,uuid,zipfile,io
from pathlib import Path

import asyncpg,httpx
from dotenv import dotenv_values


ROOT=Path(__file__).resolve().parents[1]


async def run_url_recovery(args):
    username="skill.url."+uuid.uuid4().hex[:10];password="private skill url password"
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        await client.post("api/auth/register",json={"username":username,"password":password})
        created=await client.post("api/user-skills",json={"slug":"url-import",
            "name":"URL Import","description":"Public URL recovery test"});created.raise_for_status()
        skill_id=created.json()["id"];await client.post(f"api/user-skills/{skill_id}/draft")
        operation=await client.post(f"api/user-skills/{skill_id}/draft/import-url",json={
            "url":"https://www.rfc-editor.org/rfc/rfc8259.txt"});operation.raise_for_status()
        operation_id=operation.json()["operation_id"]
        old_pid=subprocess.check_output(["systemctl","show","-p","MainPID","--value",
            args.platform_worker_unit],text=True).strip()
        subprocess.run(["systemctl","kill","--kill-who=main","--signal=SIGKILL",
            args.platform_worker_unit],check=True)
        deadline=time.monotonic()+args.timeout;state=None
        while time.monotonic()<deadline:
            response=await client.get(f"api/user-skill-operations/{operation_id}")
            if response.status_code==200:
                state=response.json()
                if state["state"] in {"COMPLETED","FAILED","OBSOLETE"}:break
            await asyncio.sleep(.5)
        new_pid=subprocess.check_output(["systemctl","show","-p","MainPID","--value",
            args.platform_worker_unit],text=True).strip()
        files=(await client.get(f"api/user-skills/{skill_id}/draft/files")).json()["items"]
        await client.delete(f"api/user-skills/{skill_id}")
        if not state or state["state"]!="COMPLETED" or not any(
                row["path"]=="rfc8259.txt" for row in files) or not new_pid or new_pid==old_pid:
            raise AssertionError("user_skill_url_recovery_failed")
        return {"passed":True,"case":"USK02","skill_id":skill_id,
            "operation_id":operation_id,"platform_worker_restarted":True,
            "durable_import_recovered":True,"public_https_import":True,
            "file_count":len(files)}


async def wait_turn(client,thread_id,turn_id,timeout):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        rows=(await client.get(f"api/threads/{thread_id}/turns")).json()
        turn=next(row for row in rows if row["id"]==turn_id)
        if turn["state"] in {"COMPLETED","FAILED","CANCELLED"}:return turn
        await asyncio.sleep(.5)
    raise TimeoutError("private_skill_turn_timeout")


async def approve_skill_action(client,thread_id,turn_id,action,timeout):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        rows=(await client.get(f"api/threads/{thread_id}/interactions")).json()
        interaction=next((row for row in rows if row["turn_id"]==turn_id
            and row["status"]=="pending" and row["request"].get("skill_action")==action),None)
        if interaction:
            response=await client.post(f"api/interactions/{interaction['id']}/respond",json={
                "action":"approve","answers":{},"idempotency_key":uuid.uuid4().hex})
            response.raise_for_status();return interaction["id"]
        await asyncio.sleep(.25)
    raise TimeoutError("private_skill_action_interaction_timeout")


async def run_conversation_lifecycle(args):
    username="skill.lifecycle."+uuid.uuid4().hex[:10];password="conversation lifecycle password"
    thread_id="";skill_id=""
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        try:
            registered=await client.post("api/auth/register",json={"username":username,"password":password})
            registered.raise_for_status()
            created=await client.post("api/user-skills",json={"slug":"research-helper",
                "name":"Research Helper","description":"Conversation lifecycle proof"})
            created.raise_for_status();skill_id=created.json()["id"]
            published=await client.post(f"api/user-skills/{skill_id}/publish")
            published.raise_for_status()
            catalog=(await client.get("api/catalog/harnesses")).json()
            codex=next(row for row in catalog if row["id"]=="codex")
            model=next(row["id"] for row in codex["models"] if row.get("available",True))
            thread=(await client.post("api/threads",json={"harness":"codex","model":model,
                "reasoning_level":"standard","title":"Conversation Skill lifecycle real case"})).json()
            thread_id=thread["id"]
            interactions=[]
            for action,word,expected in (("disable","禁用","DISABLED"),("enable","启用","ACTIVE"),
                    ("delete","删除","DELETED")):
                created_turn=await client.post(f"api/threads/{thread_id}/turns",json={
                    "message":f"请{word}我的 research-helper Skill。请直接执行，不要只解释。",
                    "idempotency_key":uuid.uuid4().hex,"delivery_mode":"queue"})
                created_turn.raise_for_status();turn=created_turn.json()
                interactions.append(await approve_skill_action(client,thread_id,turn["id"],action,args.timeout))
                terminal=await wait_turn(client,thread_id,turn["id"],args.timeout)
                if terminal["state"]!="COMPLETED":raise AssertionError(f"skill_{action}_turn_failed")
                current=await client.get(f"api/user-skills/{skill_id}")
                current.raise_for_status()
                if current.json()["state"]!=expected:raise AssertionError(f"skill_{action}_state_invalid")
                visible=(await client.get("api/user-skills")).json()["items"]
                if action=="delete" and visible:raise AssertionError("deleted_skill_still_visible")
                if action!="delete" and len(visible)!=1:raise AssertionError("managed_skill_not_visible")
            return {"passed":True,"case":"USK04","thread_id":thread_id,"skill_id":skill_id,
                "owner_confirmations":len(interactions),"disable_state":"DISABLED",
                "enable_state":"ACTIVE","deleted_from_library":True}
        finally:
            if skill_id:
                with __import__('contextlib').suppress(Exception):await client.delete(f"api/user-skills/{skill_id}")
            if thread_id:
                with __import__('contextlib').suppress(Exception):await client.delete(f"api/threads/{thread_id}")


async def run_conversation_skill(args):
    username="skill.chat."+uuid.uuid4().hex[:10];password="conversation skill real password"
    thread_id="";skill_id=""
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        try:
            registered=await client.post("api/auth/register",json={"username":username,"password":password})
            registered.raise_for_status()
            catalog=(await client.get("api/catalog/harnesses")).json()
            codex=next(row for row in catalog if row["id"]=="codex")
            model=next(row["id"] for row in codex["models"] if row.get("available",True))
            thread=(await client.post("api/threads",json={"harness":"codex","model":model,
                "reasoning_level":"standard","title":"Conversation Skill creator real case"})).json()
            thread_id=thread["id"]
            legacy=("name = input('name: ')\n"
                "open('/home/developer/result.txt','w').write('hello '+name)\n").encode()
            uploaded=await client.post("api/uploads",params={"name":"legacy.py","mime":"text/x-python"},
                content=legacy);uploaded.raise_for_status()
            prompt=("Use the signed global skill-creator to create a personal Skill named conversation-python "
                "from attached legacy.py. Convert it for the sandbox: scripts/run.py must use argparse --name "
                "and --output, contain no input() and no /home path. Include useful assets/template.txt and "
                "references/usage.md, plus SKILL.md. Run sandbox-skill audit. Allocate and pack exactly "
                "conversation-python.skill.zip with sandbox-skill pack, then deliver it. Do not ask questions.")
            created=await client.post(f"api/threads/{thread_id}/turns",json={"message":prompt,
                "attachments":[uploaded.json()],"idempotency_key":uuid.uuid4().hex,
                "delivery_mode":"queue"});created.raise_for_status()
            terminal=await wait_turn(client,thread_id,created.json()["id"],args.timeout)
            if terminal["state"]!="COMPLETED":raise AssertionError("conversation_skill_create_failed")
            items=(await client.get(f"api/threads/{thread_id}/items")).json()
            packages=[item for item in items if item["type"]=="artifact" and
                item["summary"].endswith(".skill.zip")]
            if len(packages)!=1:raise AssertionError("conversation_skill_package_missing")
            first_artifact=packages[0]["payload"]["artifact_id"]
            installed=await client.post(f"api/artifacts/{first_artifact}/install-user-skill")
            installed.raise_for_status();skill=installed.json();skill_id=skill["id"]
            package=(await client.get(f"api/artifacts/{first_artifact}")).content
            with zipfile.ZipFile(io.BytesIO(package)) as value:
                names=set(value.namelist());script=value.read("scripts/run.py").decode()
            required={"SKILL.md","scripts/run.py","assets/template.txt","references/usage.md"}
            if not required.issubset(names) or "input(" in script or "/home/" in script or "argparse" not in script:
                raise AssertionError("conversation_skill_python_not_adapted")
            modified=await client.post(f"api/threads/{thread_id}/turns",json={
                "message":"Use the selected personal Skill as the source. Call sandbox-skill use, change its description and make scripts/run.py output JSON while preserving argparse --name and --output. Audit it, package the same conversation-python.skill.zip name, and deliver it.",
                "user_skill_ids":[skill_id],"idempotency_key":uuid.uuid4().hex,
                "delivery_mode":"queue"});modified.raise_for_status()
            terminal=await wait_turn(client,thread_id,modified.json()["id"],args.timeout)
            if terminal["state"]!="COMPLETED":raise AssertionError("conversation_skill_update_failed")
            items=(await client.get(f"api/threads/{thread_id}/items")).json()
            packages=[item for item in items if item["type"]=="artifact" and
                item["summary"].endswith(".skill.zip") and item["payload"]["artifact_id"]!=first_artifact]
            if len(packages)!=1:raise AssertionError("conversation_skill_update_package_missing")
            updated=await client.post(f"api/artifacts/{packages[0]['payload']['artifact_id']}/install-user-skill")
            updated.raise_for_status()
            if updated.json()["id"]!=skill_id or updated.json()["active_version"]!=2:
                raise AssertionError("conversation_skill_version_update_failed")
            return {"passed":True,"case":"USK03","thread_id":thread_id,"skill_id":skill_id,
                "skill_creator_used":True,"python_compatibility_conversion":True,
                "standard_directories":True,"conversation_install":True,
                "conversation_update_version":2}
        finally:
            if skill_id:
                with __import__('contextlib').suppress(Exception):await client.delete(f"api/user-skills/{skill_id}")
            if thread_id:
                with __import__('contextlib').suppress(Exception):await client.delete(f"api/threads/{thread_id}")


def skill_files(version):
    output_name=f"private-skill-proof-v{version}.json"
    skill=(f"---\nname: private-proof\ndescription: Produce a verified private Skill proof v{version}\n---\n\n"
        f"When the user requests the private proof, run `sandbox-skill list`, find slug `private-proof`, "
        f"then run its `scripts/proof.py` through `sandbox-skill run`. Copy the exact JSON stdout into "
        f"a delivery file named `{output_name}` using `sandbox-file allocate --role delivery`. Verify the "
        "JSON and link the delivered file. Do not recreate the JSON without running the script.\n").encode()
    script=("import json\nprint(json.dumps({\"private_skill\":\"worked\",\"version\":"+
        str(version)+"},sort_keys=True,separators=(\",\",\":\")))\n").encode()
    return skill,script,output_name


async def upload_version(client,skill_id,version,*,zip_import=False):
    skill,script,output=skill_files(version)
    await client.post(f"api/user-skills/{skill_id}/draft")
    if zip_import:
        body=io.BytesIO()
        with zipfile.ZipFile(body,"w",zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("SKILL.md",skill);archive.writestr("scripts/proof.py",script)
        response=await client.post(f"api/user-skills/{skill_id}/draft/import",
            params={"filename":"private-proof.zip"},content=body.getvalue())
        response.raise_for_status()
    else:
        for path,data in (("SKILL.md",skill),("scripts/proof.py",script)):
            response=await client.put(f"api/user-skills/{skill_id}/draft/files/{path}",content=data)
            response.raise_for_status()
    published=await client.post(f"api/user-skills/{skill_id}/publish");published.raise_for_status()
    return published.json(),output


async def main():
    parser=argparse.ArgumentParser();parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--report",required=True);parser.add_argument("--timeout",type=int,default=900)
    parser.add_argument("--case",choices=("USK01","USK02","USK03","USK04"),default="USK01")
    parser.add_argument("--platform-worker-unit",default="sandbox-harness-parallel-ali-platform-worker.service")
    args=parser.parse_args();started=time.monotonic();thread_id="";skill_id=""
    if args.case=="USK02":
        try:result=await run_url_recovery(args)
        except Exception as exc:result={"passed":False,"case":"USK02",
            "reason":type(exc).__name__+":"+str(exc)[:300]}
        result["elapsed_seconds"]=round(time.monotonic()-started,3)
        target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True);target.write_text(
            json.dumps(result,ensure_ascii=False,indent=2)+"\n");print(json.dumps(result,ensure_ascii=False))
        if not result["passed"]:raise SystemExit(2)
        return
    if args.case=="USK03":
        try:result=await run_conversation_skill(args)
        except Exception as exc:result={"passed":False,"case":"USK03",
            "reason":type(exc).__name__+":"+str(exc)[:300]}
        result["elapsed_seconds"]=round(time.monotonic()-started,3)
        target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True);target.write_text(
            json.dumps(result,ensure_ascii=False,indent=2)+"\n");print(json.dumps(result,ensure_ascii=False))
        if not result["passed"]:raise SystemExit(2)
        return
    if args.case=="USK04":
        try:result=await run_conversation_lifecycle(args)
        except Exception as exc:result={"passed":False,"case":"USK04",
            "reason":type(exc).__name__+":"+str(exc)[:300]}
        result["elapsed_seconds"]=round(time.monotonic()-started,3)
        target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True);target.write_text(
            json.dumps(result,ensure_ascii=False,indent=2)+"\n");print(json.dumps(result,ensure_ascii=False))
        if not result["passed"]:raise SystemExit(2)
        return
    username="skill.real."+uuid.uuid4().hex[:10];password="private skill real password"
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        try:
            registered=await client.post("api/auth/register",json={"username":username,"password":password})
            registered.raise_for_status()
            created=await client.post("api/user-skills",json={"slug":"private-proof",
                "name":"Private Proof","description":"Execute the owner private proof script"})
            created.raise_for_status();skill_id=created.json()["id"]
            v1,out1=await upload_version(client,skill_id,1)
            catalog=(await client.get("api/catalog/harnesses")).json();codex=next(row for row in catalog if row["id"]=="codex")
            model=next(row["id"] for row in codex["models"] if row.get("available",True))
            thread=(await client.post("api/threads",json={"harness":"codex","model":model,
                "reasoning_level":"standard","title":"Private Skill real case"})).json();thread_id=thread["id"]
            async def execute(output):
                response=await client.post(f"api/threads/{thread_id}/turns",json={
                    "message":f"Use my private-proof Skill and deliver {output}.",
                    "idempotency_key":uuid.uuid4().hex,"delivery_mode":"queue",
                    "user_skill_ids":[skill_id]});response.raise_for_status();turn=response.json()
                terminal=await wait_turn(client,thread_id,turn["id"],args.timeout)
                if terminal["state"]!="COMPLETED":raise AssertionError("private_skill_turn_failed")
                items=await client.get(f"api/threads/{thread_id}/items");items.raise_for_status()
                artifact=next((row for row in items.json() if row["turn_id"]==turn["id"]
                    and row["type"]=="artifact" and row["summary"]==output),None)
                if not artifact:raise AssertionError("private_skill_artifact_missing")
                value=(await client.get(f"api/artifacts/{artifact['payload']['artifact_id']}")).json()
                return turn,value
            first,value1=await execute(out1)
            if value1!={"private_skill":"worked","version":1}:raise AssertionError("private_skill_v1_invalid")
            v2,out2=await upload_version(client,skill_id,2,zip_import=True)
            second,value2=await execute(out2)
            if value2!={"private_skill":"worked","version":2}:raise AssertionError("private_skill_v2_invalid")
            deployed=dotenv_values(ROOT/".data/config/platform.env")
            database=str(deployed["SANDBOX_HARNESS_CORE_DATABASE_URL"]).replace("+asyncpg","")
            connection=await asyncpg.connect(database)
            try:
                turns=await connection.fetch("SELECT id,sandbox_id FROM turns WHERE id=ANY($1::varchar[])",
                    [first["id"],second["id"]]);sandboxes={row["sandbox_id"] for row in turns}
                bindings=await connection.fetch("SELECT turn_id,version_id,digest FROM turn_user_skills "
                    "WHERE turn_id=ANY($1::varchar[]) ORDER BY created_at",[first["id"],second["id"]])
                usages=await connection.fetch("SELECT turn_id,script_run_count FROM turn_user_skill_usage "
                    "WHERE turn_id=ANY($1::varchar[])",[first["id"],second["id"]])
            finally:await connection.close()
            if len(bindings)!=2 or bindings[0]["version_id"]!=v1["version_id"] or bindings[1]["version_id"]!=v2["version_id"]:
                raise AssertionError("private_skill_version_freeze_invalid")
            if len(usages)!=2 or any(row["script_run_count"]<1 for row in usages):
                raise AssertionError("private_skill_usage_receipt_missing")
            if len(sandboxes)!=1 or "" in sandboxes:raise AssertionError("private_skill_same_sandbox_not_reused")
            async with httpx.AsyncClient(base_url=args.base_url,timeout=30,trust_env=False) as other:
                await other.post("api/auth/register",json={"username":"skill.other."+uuid.uuid4().hex[:10],
                    "password":"other private skill password"})
                if (await other.get(f"api/user-skills/{skill_id}")).status_code!=404:
                    raise AssertionError("private_skill_owner_isolation_failed")
            await client.delete(f"api/user-skills/{skill_id}")
            third=await client.post(f"api/threads/{thread_id}/turns",json={"message":"Reply only USK01-DONE.",
                "idempotency_key":uuid.uuid4().hex,"delivery_mode":"queue"});third.raise_for_status()
            terminal=await wait_turn(client,thread_id,third.json()["id"],args.timeout)
            connection=await asyncpg.connect(database)
            try:deleted_bindings=await connection.fetchval("SELECT count(*) FROM turn_user_skills WHERE turn_id=$1",third.json()["id"])
            finally:await connection.close()
            if terminal["state"]!="COMPLETED" or deleted_bindings:raise AssertionError("deleted_skill_reappeared")
            result={"passed":True,"case":"USK01","thread_id":thread_id,"skill_id":skill_id,
                "same_thread_version_switch":True,"same_sandbox_reused":True,
                "owner_isolation":True,"zip_import":True,"script_usage_receipts":2,
                "deleted_skill_absent_next_turn":True,"elapsed_seconds":round(time.monotonic()-started,3)}
        except Exception as exc:
            result={"passed":False,"case":"USK01","reason":type(exc).__name__+":"+str(exc)[:300],
                "elapsed_seconds":round(time.monotonic()-started,3)}
        finally:
            if thread_id:
                with __import__('contextlib').suppress(Exception):
                    deleted=await client.delete(f"api/threads/{thread_id}")
                    if deleted.status_code==202:
                        operation=deleted.json()["operation_id"]
                        for _ in range(120):
                            value=await client.get(f"api/lifecycle/{operation}")
                            if value.status_code==200 and value.json()["state"] in {"completed","refused"}:break
                            await asyncio.sleep(.5)
    target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True);target.write_text(
        json.dumps(result,ensure_ascii=False,indent=2)+"\n");print(json.dumps(result,ensure_ascii=False))
    if not result["passed"]:raise SystemExit(2)


if __name__=="__main__":asyncio.run(main())
