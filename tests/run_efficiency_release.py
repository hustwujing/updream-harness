"""Ali release smoke. Creates and removes one guest Thread using real model calls."""
import argparse
import asyncio
import json
import subprocess
import time
import uuid
from pathlib import Path

import asyncpg
import httpx
from dotenv import dotenv_values
from run_real_environment_restore_stage import remove_thread


def verify_runtime(started,version,turn):
    corrections=set()
    seen=False
    for path in Path('.data/logs').glob('*.jsonl'):
        if path.stat().st_mtime<started:
            continue
        with path.open('rb') as stream:
            for line in stream:
                if turn.encode() not in line:
                    continue
                try:
                    row=json.loads(line)
                except ValueError:
                    continue
                attributes=row.get('attributes') or {}
                resource=row.get('resource') or {}
                if (row.get('signal')!='log' or resource.get('service.name')!='runtime'
                        or attributes.get('updream.turn_id')!=turn):
                    continue
                assert resource.get('service.version')==version
                seen=True
                if row.get('event_name')=='runtime.output_check.correction':
                    corrections.add(attributes.get('updream.source_event_id') or row.get('event_id'))
    assert seen and len(corrections)==1 and None not in corrections
    print('Runtime version and single correction verified',version[:12])


async def submit(client,thread,message):
    from traffic_registry import record
    record(thread,"acceptance")
    response=await client.post(f'api/threads/{thread}/turns',json={
        'message':message,'delivery_mode':'start','idempotency_key':uuid.uuid4().hex})
    return response.raise_for_status().json()['id']


async def followups(client,thread,db):
    # A random marker must come from the previous native session.
    marker=uuid.uuid4().hex
    for message,expected in [
        (f'记住本次验收标记 {marker}，只回复收到，无需调用工具。',None),
        ('只回复我上一条消息中的完整验收标记，不调用工具。',marker),
        ('仅运行一次 sleep 30，等待取消。禁止联网或委派。',None),
    ]:
        turn=await submit(client,thread,message)
        cancel=message.startswith('仅运行')
        requested=False
        for _ in range(180):
            await asyncio.sleep(1)
            state=await db.fetchval('SELECT state FROM turns WHERE id=$1',turn)
            if cancel and not requested and state=='RUNNING':
                (await client.post(f'api/turns/{turn}/cancel')).raise_for_status()
                requested=True
            if state in ('COMPLETED','FAILED','CANCELLED','PAUSED','WAITING_USER'):
                break
        assert state==('CANCELLED' if cancel else 'COMPLETED')
        if cancel:
            assert requested
        if expected:
            assert await db.fetchval("""SELECT position($2 in string_agg(payload_json->>'text','' ORDER BY sequence))>0
                FROM events WHERE turn_id=$1 AND kind='text_delta'""",turn,expected)
    print('Native resume and cancellation verified')


async def main(review=False):
    started=time.time()
    config=dotenv_values('.data/config/platform.env',interpolate=False)
    version=config['SANDBOX_HARNESS_RUNTIME_CODE_BUNDLE_DIGEST']
    content=config['SANDBOX_HARNESS_RUNTIME_BUNDLE_DIGEST']
    for unit in ['api-0','api-1','platform-worker','job-worker']:
        pid=int(subprocess.check_output(['systemctl','show','sandbox-harness-parallel-ali-'+unit,'-p','MainPID','--value']))
        env=Path(f'/proc/{pid}/environ').read_bytes().split(b'\0')
        assert b'SANDBOX_HARNESS_RUNTIME_CODE_BUNDLE_DIGEST='+version.encode() in env
        assert b'SANDBOX_HARNESS_RUNTIME_BUNDLE_DIGEST='+content.encode() in env
    url=config['SANDBOX_HARNESS_CORE_DATABASE_URL']
    async with httpx.AsyncClient(base_url='http://127.0.0.1:24767/',trust_env=False,timeout=25) as h:
        (await h.get('api/session')).raise_for_status()
        thread=(await h.post('api/threads',json={'harness':'codex','model':'gpt-6',
            'reasoning_level':'standard','title':'Efficiency release smoke'})).raise_for_status().json()['id']
        try:
            c=await asyncpg.connect(url.replace('+asyncpg',''),server_settings={
                'default_transaction_read_only':'on','statement_timeout':'5000'})
            try:
                job=await child(h,thread,c,version,content,started)
                if review:
                    await verify_review(h,thread,c,job)
                await followups(h,thread,c)
            finally:
                await c.close()
        finally:
            await remove_thread(h,thread)
        print('Test thread cleanup verified')


async def child(h,thread,c,version,content,started):
    spec={"tasks":[{"id":"local-check","objective":"隔离的成果校验测试。首次处理只在 /workspace/project/work 写一个包含 verified 的 result.txt，然后立即结束本次输入，暂不复制到输出目录。若当前会话随后收到 Local output check 纠正提示，将这个现有文件复制到 /workspace/outputs/result.txt 作为唯一候选，结束。不可联网、委派或调用其他服务。","inputs":[],"result_mode":"artifacts","output_disposition":"candidate","max_items":1,"mime_patterns":["text/plain"]}],"suppress_continuation":True}
    message=("隔离的子任务交付验收，请直接执行一条 sandbox-job delegate --request '"
        +json.dumps(spec,ensure_ascii=False,separators=(",",":"))+
        "' 。请按原始 JSON 执行一次，保留 suppress_continuation。禁止重新提交、外部生成、联网或替代执行。提交后不轮询，回复已提交并结束。")
    turn=await submit(h,thread,message)
    digest=await c.fetchrow("select runtime_code_bundle_digest,runtime_bundle_digest from turns where id=$1",turn)
    assert digest[0]==version and digest[1]==content
    print('frozen',version[:12],content[:12],flush=True)
    prev=None
    for _ in range(240):
     await asyncio.sleep(1)
     state=await c.fetchval("select state from turns where id=$1",turn)
     jobs=await c.fetch("select id,state,kind from jobs where origin_turn_id=$1",turn)
     stages=[state]+[r["state"] for r in jobs]
     if prev!=stages:print('stages',stages,flush=True);prev=stages
     if state in {"FAILED","CANCELLED","WAITING_USER"}:break
     if state=="COMPLETED" and jobs and all(r["state"] in {"SUCCEEDED","FAILED","CANCELLED","BLOCKED","UNKNOWN"} for r in jobs):break
     if state=="COMPLETED" and not jobs and _>40:break
    assert len(jobs)==1 and jobs[0]["kind"]=="harness"
    job=jobs[0]["id"]
    count=await c.fetchval("select count(distinct external_execution_id) from job_attempts where job_id=$1 and accepted_at is not null",job)
    files=await c.fetch("select size,state,output_disposition from job_artifacts where job_id=$1",job)
    print('accepted executions',count,'artifacts',[(r[0],r[1],r[2]) for r in files],flush=True)
    assert state=="COMPLETED" and jobs[0]["state"]=="SUCCEEDED" and count==1
    assert len(files)==1 and files[0][0]>0 and files[0][2]=="candidate"
    graph=(await h.get(f"api/threads/{thread}/execution-graph")).raise_for_status().json()
    child=next(n for n in graph["nodes"] if n.get("job_id")==job and n["type"]=="job")
    print("child model requests",len(child.get("model_rounds",[])),"artifact count",child["artifact_count"],flush=True)
    assert child["artifact_count"]==1
    verify_runtime(started,version,turn)
    return job


async def verify_review(h,thread,c,job):
    artifact=await c.fetchval("SELECT artifact_id FROM job_artifacts WHERE job_id=$1",job)
    request=json.dumps(dict(artifact_ids=[artifact],rubric="只核验 result.txt 去掉空白后为 verified，禁止网络和修改。",
        idempotency_key='gate-'+uuid.uuid4().hex),ensure_ascii=False,separators=(',',':'))
    review=await submit(h,thread,"本次独立审核验收已授权。只提交一次 sandbox-review --request '"
                        +request+"'。提交后结束，不联网、不轮询。")
    for _ in range(180):
        await asyncio.sleep(1)
        rows=await c.fetch("""SELECT state,result_json::jsonb->'review'->>'verdict' verdict
            FROM jobs WHERE origin_turn_id=$1 AND adapter='reviewer-harness'""",review)
        if rows and rows[0]['state'] in ('SUCCEEDED','FAILED','CANCELLED','BLOCKED','UNKNOWN'):
            break
        state=await c.fetchval('SELECT state FROM turns WHERE id=$1',review)
        if state in ('FAILED','WAITING_USER','CANCELLED') or (state=='COMPLETED' and not rows):
            break
    if len(rows)!=1 or rows[0]['state']!='SUCCEEDED' or rows[0]['verdict']!='PASS':
        raise RuntimeError('independent_review_failed')
    print('Independent reviewer PASS')
    for _ in range(90):
        await asyncio.sleep(1)
        if not await c.fetchval("""SELECT count(*) FROM turns WHERE thread_id=$1
             AND state NOT IN ('COMPLETED','FAILED','CANCELLED')""",thread):
            return
    raise TimeoutError('review_continuation_pending')


if __name__=="__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser=argparse.ArgumentParser()
    parser.add_argument('--review',action='store_true',help='Run an additional real independent review')
    asyncio.run(main(parser.parse_args().review))
