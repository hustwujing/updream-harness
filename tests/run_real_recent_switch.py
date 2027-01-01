"""Check the deployed off state through fresh Ali Turns, without private Skills."""
import argparse
import asyncio
import hashlib
import json
import time
import uuid
from pathlib import Path

import httpx
from dotenv import dotenv_values
from redis.asyncio import Redis

from run_real_recent_accounts import connection,ROOT,telemetry,record,check,remove_thread
from run_real_primary_skills import verified_count
from sandbox_runtime.skills import destination_root
from run_real_reference import NAMES


async def one(c,db,cache,env,harness,r):
    start=time.time()
    session=(await c.get('api/session')).raise_for_status().json()
    check(not session.get('reference_catalog'),'enabled_session')
    catalog=(await c.get('api/catalog/harnesses')).raise_for_status().json()
    model=next(x['default_model'] for x in catalog if x['id']==harness)
    tid=(await c.post('api/threads',json=dict(harness=harness,model=model,reasoning_level='standard',
         title='Vela switch '+harness))).raise_for_status().json()['id']
    record(tid,'acceptance')
    r.update(model=model,session_granted=False)
    try:
        root=destination_root(harness,Path('/workspace'))
        text=(f'请实际使用 Python 检查当前工作区的已安装技能目录 {root}。'
              f'仅检查以下七个目录下的 SKILL.md 是否存在，返回实际存在的目录名数组 skills。{",".join(NAMES)}。'
              '同时用 importlib.util.find_spec 检查 sandbox_runtime.reference_cli 和 sandbox_runtime.reference_frames '
              '两个模块是否安装，分别返回布尔值 cli 和 frames。不要安装、联网、调用媒体服务或委派。'
              '只交付一个 switch.json 文件，包含 skills、cli、frames 三个字段，验证后简短回复。')
        turn=(await c.post('api/threads/'+tid+'/turns',json=dict(message=text,delivery_mode='start',
              idempotency_key=uuid.uuid4().hex))).raise_for_status().json()['id']
        async with asyncio.timeout(300):
            while True:
                t=(await c.get('api/turns/'+turn)).raise_for_status().json()
                if t['state'] in ('COMPLETED','FAILED','CANCELLED','WAITING_USER'):
                    break
                await asyncio.sleep(1)
        r.update(state=t['state'],error_code=t.get('error_code'))
        check(t['state']=='COMPLETED','terminal')
        a,=[i for i in (await c.get('api/threads/'+tid+'/items')).raise_for_status().json()
            if i['type']=='artifact' and i['turn_id']==turn]
        ident=a['payload']['artifact_id']
        raw=(await c.get('api/artifacts/'+ident)).raise_for_status().content
        r['output_ok']=json.loads(raw)=={'skills':[],'cli':False,'frames':False}
        r['stored_match']=hashlib.sha256(raw).hexdigest()==await db.fetchval(
            'select sha256 from artifacts where turn_id=$1 and id=$2',turn,ident)
        v=await db.fetchrow('select runtime_code_bundle_digest,runtime_bundle_digest from turns where id=$1',turn)
        code=env['SANDBOX_HARNESS_RUNTIME_CODE_BUNDLE_DIGEST']
        r.update(code=v[0],content=v[1],bundles_match=v[0]==code and v[1]==env['SANDBOX_HARNESS_RUNTIME_BUNDLE_DIGEST'])
        await asyncio.sleep(2)
        r.update(telemetry(start,turn,code))
        manifest=json.loads((ROOT/'runtime/skills/manifest.json').read_text())
        count=sum(harness in x['supported_harnesses'] for x in manifest['skills'])
        key=env.get('SANDBOX_HARNESS_REDIS_PREFIX','sandbox-harness-platform-parallel-ali:')+'events:'+turn
        r.update(expected_base_skills=count,skill_count_matches=verified_count(start,turn,code,count),
            tools=await db.fetchval("select count(*) from events where turn_id=$1 and kind='tool_finished'",turn),
            events=await db.fetchval('select count(*) from events where turn_id=$1',turn),
            cached=await cache.xlen(key),ttl=await cache.ttl(key))
        check(r['output_ok'] and r['tools'] and r['events']==r['cached'] and r['ttl']>0
              and r['stored_match'] and r['bundles_match'] and r['runtime_version_matches']
              and not r['log_errors'] and r['skill_count_matches'],'verification')
        r['passed']=True
    finally:
        await remove_thread(c,tid)
        r['cleanup']=True


async def main(args):
    env=dotenv_values(ROOT/'.data/config/platform.env',interpolate=False)
    db=await connection(env,'CORE')
    cache=Redis.from_url(env['SANDBOX_HARNESS_REDIS_URL'],socket_timeout=3)
    try:
        for h in args.harness or ['codex','claude','deepseek']:
            port=24769 if h=='claude' else 24767
            started=time.monotonic()
            r=dict(harness=h,passed=False,cleanup=False,port=port)
            async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}/',trust_env=False,timeout=25) as c:
                try:
                    await one(c,db,cache,env,h,r)
                except Exception as exc:
                    r['failure']=type(exc).__name__
                r['seconds']=round(time.monotonic()-started,2)
                (args.output/(h+'.json')).write_text(json.dumps(r,indent=2))
                print(json.dumps(r),flush=True)
                if not r['passed'] or not r['cleanup']:
                    return False
        return True
    finally:
        await db.close()
        await cache.aclose()


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--harness',choices=['codex','claude','deepseek'],action='append')
    p.add_argument('--output',required=True,type=Path)
    args=p.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    raise SystemExit(not asyncio.run(main(args)))
