"""Check only the test turns recorded by the live browser before cleanup."""
import asyncio
import json
import sys
import time
from pathlib import Path
from dotenv import dotenv_values
from redis.asyncio import Redis
from run_real_recent_accounts import connection,ROOT,telemetry,record

async def main(p):
    run=json.loads(p.read_text())
    env=dotenv_values(ROOT/'.data/config/platform.env',interpolate=False)
    db=await connection(env,'CORE')
    cache=Redis.from_url(env['SANDBOX_HARNESS_REDIS_URL'],socket_timeout=3)
    rows=[]
    try:
        await asyncio.sleep(2)
        for tid,request in zip(run['turns'],run['requests'][1:],strict=True):
            item=await db.fetchrow('select thread_id,attachments_json,state from turns where id=$1',tid)
            assert item and item['thread_id']==request['id']
            record(item['thread_id'],'acceptance')
            digests=[f['sha256'] for f in json.loads(item['attachments_json'])]
            key=env.get('SANDBOX_HARNESS_REDIS_PREFIX','sandbox-harness-platform-parallel-ali:')+'events:'+tid
            obs=telemetry(time.time()-600,tid,env['SANDBOX_HARNESS_RUNTIME_CODE_BUNDLE_DIGEST'])
            obs.update(attachment_match=digests==request['files'],
                events=await db.fetchval('select count(*) from events where turn_id=$1',tid),
                tools=await db.fetchval("select count(*) from events where turn_id=$1 and kind='tool_finished'",tid),
                cached=await cache.xlen(key),ttl=await cache.ttl(key))
            obs['ok']=bool(obs['attachment_match'] and obs['events']==obs['cached'] and obs['ttl']>0 and
                obs['runtime_version_matches'] and not obs['log_errors'] and obs['tools'] and item['state']=='COMPLETED')
            rows.append(obs)
    finally:
        await db.close()
        await cache.aclose()
    Path(str(p)+'.observed').write_text(json.dumps(rows))

if __name__=='__main__':
    asyncio.run(main(Path(sys.argv[1])))
