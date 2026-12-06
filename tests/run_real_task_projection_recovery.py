#!/usr/bin/env python3
"""Real B-side cache-miss and TaskProjector SIGKILL recovery without task replay."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import uuid

import asyncpg
import httpx
from redis.asyncio import Redis

from sandbox_harness.common.db.models import canonical_digest


ROOT=Path(__file__).resolve().parents[1]


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://127.0.0.1:24768/")
    parser.add_argument("--report",required=True)
    parser.add_argument("--timeout",type=int,default=900)
    args=parser.parse_args();started=time.monotonic();task_id=""
    credential=json.loads((ROOT/".data/config/internal-task-e2e.json").read_text())
    extern_user_id="projection-recovery-"+uuid.uuid4().hex[:12]
    headers={"X-Extern-User-Id":extern_user_id}
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        try:
            request={"message":(
                "以独占创建模式创建 projection-recovery.marker，然后运行一个 45 秒的前台等待。"
                "等待结束后在 /workspace/outputs/projection-recovery.json 写入 "
                "{\"executions\":1,\"result\":\"completed\"}。不要删除或覆盖 marker；"
                "读取并验证结果后再回复。"),"idempotency_key":uuid.uuid4().hex,"harness":"codex"}
            response=await client.post("api/tasks",json=request,headers=headers);response.raise_for_status()
            task_id=response.json()["task_id"];deadline=time.monotonic()+args.timeout
            before=None
            while time.monotonic()<deadline:
                response=await client.get(f"api/tasks/{task_id}",headers=headers)
                if response.status_code==202:await asyncio.sleep(.2);continue
                response.raise_for_status();value=response.json()
                if value["status"]=="RUNNING":before=value;break
                await asyncio.sleep(.2)
            if before is None:raise TimeoutError("task_did_not_start")

            core=os.environ["SANDBOX_HARNESS_CORE_DATABASE_URL"].replace("+asyncpg","")
            db=await asyncpg.connect(core)
            try:
                active=await db.fetchval("SELECT count(*) FROM turns WHERE state NOT IN ('COMPLETED','FAILED','CANCELLED')")
            finally:await db.close()
            if active!=1:raise RuntimeError(f"projection_recovery_requires_one_active_turn:{active}")

            unit="sandbox-harness-parallel-ali-task-projector.service"
            old_pid=int(subprocess.check_output(["systemctl","show","-p","MainPID","--value",unit],text=True))
            os.kill(old_pid,signal.SIGKILL)
            owner_id=canonical_digest(["internal-task-client",credential["appid"],extern_user_id])
            redis=Redis.from_url(os.environ["SANDBOX_HARNESS_REDIS_URL"],decode_responses=True)
            key=os.environ["SANDBOX_HARNESS_REDIS_PREFIX"]+f"task-projection:{owner_id}:{task_id}"
            try:await redis.delete(key)
            finally:await redis.aclose()
            missing=await client.get(f"api/tasks/{task_id}",headers=headers)
            if missing.status_code!=202:raise AssertionError(f"cache_miss_not_pending:{missing.status_code}")

            recovered=None;new_pid=old_pid
            while time.monotonic()<deadline:
                raw=subprocess.check_output(["systemctl","show","-p","MainPID","--value",unit],text=True).strip()
                new_pid=int(raw or 0)
                response=await client.get(f"api/tasks/{task_id}",headers=headers)
                if response.status_code==200:
                    value=response.json()
                    if value["generation"]>=before["generation"] and new_pid and new_pid!=old_pid:
                        recovered=value;break
                await asyncio.sleep(.25)
            if recovered is None:raise TimeoutError("projection_did_not_recover")

            final=recovered
            while time.monotonic()<deadline and final["status"] not in {"SUCCEEDED","FAILED","CANCELLED"}:
                await asyncio.sleep(1)
                response=await client.get(f"api/tasks/{task_id}",headers=headers)
                if response.status_code==200:final=response.json()
            if final["status"]!="SUCCEEDED":raise AssertionError("task_not_successful_after_projector_kill")
            result=(await client.get(f"api/tasks/{task_id}/result",headers=headers)).json()
            artifact=next(row for row in result["artifacts"] if row["path"]=="projection-recovery.json")
            content=(await client.get(f"api/tasks/{task_id}/artifacts/{artifact['id']}",headers=headers)).json()
            if content!={"executions":1,"result":"completed"}:raise AssertionError("task_replayed")
            report={"passed":True,"task_id":task_id,"old_projector_pid":old_pid,
                "new_projector_pid":new_pid,"generation_before":before["generation"],
                "generation_after":recovered["generation"],"cache_miss_202":True,
                "execution_replayed":False,"elapsed_seconds":round(time.monotonic()-started,3),
                "revision":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip()}
            target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
            print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
        finally:
            if task_id:
                for _ in range(120):
                    response=await client.delete(f"api/tasks/{task_id}",headers=headers)
                    if response.status_code==404:break
                    listed=await client.get("api/tasks",headers=headers)
                    if listed.status_code==200 and not any(row["task_id"]==task_id for row in listed.json()["items"]):break
                    await asyncio.sleep(.5)


if __name__=="__main__":asyncio.run(main())
