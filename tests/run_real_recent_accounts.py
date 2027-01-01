"""Release verification with fresh test identities and no external media submission."""
import asyncio
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import time
import uuid
import asyncpg
import httpx
from dotenv import dotenv_values
from redis.asyncio import Redis
from run_real_reference_behavior import telemetry,ROOT,check,remove_thread,record


async def connection(env,domain):
    return await asyncpg.connect(env[f'SANDBOX_HARNESS_{domain}_DATABASE_URL'].replace('+asyncpg',''),
        server_settings={'default_transaction_read_only':'on','statement_timeout':'5000'})


async def trial(case,report):
    batch=case=='HA02'
    env=dotenv_values(ROOT/'.data/config/platform.env',interpolate=False)
    db=await connection(env,'CORE')
    media=await connection(env,'MEDIA')
    cache=Redis.from_url(env['SANDBOX_HARNESS_REDIS_URL'],socket_timeout=3)
    start=time.time()
    tid=turn=None
    base='http://127.0.0.1:'+('24769' if batch else '24767')+'/'
    async with httpx.AsyncClient(trust_env=False,base_url=base,timeout=25) as c:
        async def get(path):
            return (await c.get('api/'+path)).raise_for_status().json()
        async def post(path,body):
            return (await c.post('api/'+path,json=body)).raise_for_status().json()
        async def snapshot():
            scopes=await db.fetch("""select s.owner_id,s.thread_id,s.generation,s.state,s.frozen_by
              from domain_scopes s join threads t on s.owner_id=t.owner_id
              where t.id=$1 and s.thread_id in ('',t.id) order by s.thread_id""",tid)
            current=await db.fetchrow('select recovery_generation,sandbox_id from turns where id=$1',turn)
            check(len(scopes)==2 and all(not r['frozen_by'] for r in scopes),'scopes')
            return scopes,current
        async def batch_state():
            return await media.fetchrow("""select status,origin_finished,owner_id from media_batches
                                        where turn_id=$1 and thread_id=$2""",turn,tid)
        async def wait(states):
            async with asyncio.timeout(300):
                while True:
                    result=await get('turns/'+turn)
                    if result['state'] in states or result['state'] in ('FAILED','COMPLETED','CANCELLED','WAITING_USER'):
                        return result
                    await asyncio.sleep(.4)
        try:
            check(not (await get('session'))['authenticated'],'not_guest')
            report['api']=(await get('health'))['instance']['index']
            model=next(x['default_model'] for x in await get('catalog/harnesses') if x['id']=='codex')
            tid=(await post('threads',dict(harness='codex',model=model,reasoning_level='standard',title='Vela '+case)))['id']
            record(tid,'acceptance')
            scope='threads/'+tid+'/'
            message=('请用 sandbox-media prepare 准备一个 happywan 2 秒 480p 无声视频草稿，内容为橙色纸船缓缓漂动。只准备一条，停下等我确认，不提交生成，不委派。'
                if batch else '请用 Python 在沙箱计算 1 至 50 的整数之和，并生成唯一交付文件 sum.json，内容为仅含 sum 数字字段的对象。实际读取验证文件。不要使用网络、生成媒体或委派。')
            turn=(await post(scope+'turns',dict(message=message,idempotency_key=uuid.uuid4().hex,delivery_mode='start')))['id']
            report.update(stage='awaiting_registration',model=model)
            t=await wait(set() if batch else {'RUNNING'})
            report['before']=t['state']
            check(t['state']==('COMPLETED' if batch else 'RUNNING'),'initial_state')
            if batch:
                async with asyncio.timeout(20):
                    while not (before_batch:=await batch_state()) or before_batch['status']!='sealed':
                        await asyncio.sleep(.25)
                drafts=await get(scope+'media/drafts')
                check(len(drafts)==1 and drafts[0]['status']=='awaiting_confirmation','pending_missing')
            before=await snapshot()
            report['stage']='registration'
            account=dict(username='vela.qa.'+uuid.uuid4().hex[:12],password=secrets.token_urlsafe(25))
            result=await post('auth/register',account)
            check(result.get('authenticated'),'registration_failed')
            after=await snapshot()
            report['after']=(await get('turns/'+turn))['state']
            report['same_owner_and_generations']=before==after
            check(before==after and report['after']==report['before'],'binding_changed')
            report['stage']='retention'
            if batch:
                current=await get(scope+'media/drafts')
                report.update(batch_sealed=before_batch==await batch_state(),
                    draft_retained=drafts==current,media_orders=len(await get(scope+'media/jobs')))
                check(report['batch_sealed'] and report['draft_retained'] and not report['media_orders'],'batch_mutated')
                await post('turns/'+turn+'/media/drafts/cancel',{})
            else:
                t=await wait(set())
                check(t['state']=='COMPLETED','terminal')
                item,=[v for v in await get(scope+'items') if v['type']=='artifact' and v['turn_id']==turn]
                ident=item['payload']['artifact_id']
                data=(await c.get('api/artifacts/'+ident)).raise_for_status().content
                sha=await db.fetchval('select sha256 from artifacts where turn_id=$1 and id=$2',turn,ident)
                report['output_verified']=json.loads(data)=={'sum':1275} and hashlib.sha256(data).hexdigest()==sha
                check(report['output_verified'],'output')
            async with httpx.AsyncClient(base_url=base,trust_env=False,timeout=20) as second:
                (await second.post('api/auth/login',json=account)).raise_for_status()
                rows=(await second.get('api/threads')).raise_for_status().json()
                report['login_retained']=any(x['id']==tid for x in rows)
                check(report['login_retained'],'login')
            await asyncio.sleep(2)
            report.update(telemetry(start,turn,env['SANDBOX_HARNESS_RUNTIME_CODE_BUNDLE_DIGEST']))
            key=env.get('SANDBOX_HARNESS_REDIS_PREFIX','sandbox-harness-platform-parallel-ali:')+'events:'+turn
            report.update(events=await db.fetchval('select count(*) from events where turn_id=$1',turn),
                tools=await db.fetchval("select count(*) from events where turn_id=$1 and kind='tool_finished'",turn),
                cached=await cache.xlen(key),ttl=await cache.ttl(key))
            check(report['events']==report['cached'] and report['tools'] and report['ttl']>0
                and report['runtime_version_matches'] and not report['log_errors'],'observe')
            report.update(stage='complete',passed=True)
        finally:
            try:
                if tid:
                    if batch and turn and any(x['status']=='awaiting_confirmation' for x in await get(scope+'media/drafts')):
                        await post('turns/'+turn+'/media/drafts/cancel',{})
                    if any(x['state'] not in ('COMPLETED','CANCELLED','FAILED') for x in await get(scope+'turns')):
                        await post(scope+'stop-all',{})
                    await remove_thread(c,tid)
                    report['cleanup']=True
            finally:
                await db.close()
                await media.close()
                await cache.aclose()


async def main(args):
    for case in args.case or ['HA01','HA02']:
        r=dict(case=case,passed=False,cleanup=False,stage='setup')
        start=time.monotonic()
        try:
            await trial(case,r)
        except Exception as exc:
            r['reason']=str(exc) if isinstance(exc,AssertionError) and str(exc).isidentifier() else type(exc).__name__
            if isinstance(exc,httpx.HTTPStatusError):
                r['status_code']=exc.response.status_code
            import traceback
            r['line']=[x.lineno for x in traceback.extract_tb(exc.__traceback__) if x.filename==__file__]
        r['seconds']=round(time.monotonic()-start,2)
        (args.output/(case+'.json')).write_text(json.dumps(r,indent=2))
        print(json.dumps(r),flush=True)
        if not r['passed'] or not r['cleanup'] or 'reason' in r:
            return False
    return True


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--case',choices=['HA01','HA02'],action='append')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    raise SystemExit(not asyncio.run(main(args)))
