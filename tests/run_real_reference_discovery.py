"""Live discovery over Vela's regular confirmation path. No direct upstream calls."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import time
from urllib.parse import urlsplit
import uuid

import httpx
from run_real_reference_behavior import check,record,remove_thread

SOURCES={'RS01':('bilibili','西湖春景'),'RS02':('bilibili_opus','西湖游记'),
         'RS03':('web','西湖十景'),'RS04':('moegirl','初音未来'),
         'RS05':('bwiki','明日方舟'),'RS06':('images','西湖荷花')}


def match(source,url):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.query or parsed.fragment:
        return False
    if source in ('bilibili','bilibili_opus'):
        path='/video/av' if source=='bilibili' else '/read/cv'
        return parsed.hostname=='www.bilibili.com' and parsed.path.startswith(path)
    if source=='images':
        return parsed.path.lower().endswith(('.jpg','.jpeg','.webp','.png'))
    return parsed.hostname=={'moegirl':'zh.moegirl.org.cn','bwiki':'wiki.biligame.com'}.get(
        source,parsed.hostname)


async def trial(c,case,r,save):
    source,word=SOURCES[case]
    async def get(p):
        return (await c.get('api/'+p)).raise_for_status().json()
    if not (await get('session')).get('reference_catalog'):
        r.update(status='blocked',reason='reference_catalog_not_granted')
        return
    catalog=await get('catalog/harnesses')
    model=next(v['default_model'] for v in catalog if v['id']=='codex')
    tid=(await c.post('api/threads',json=dict(harness='codex',model=model,reasoning_level='standard',
        title='Vela '+case))).raise_for_status().json()['id']
    record(tid,'acceptance')
    base='threads/'+tid+'/'
    try:
        turn=(await c.post('api/'+base+'turns',json=dict(message=(
            f'用 vela-research 的 {source} 来源检索「{word}」，只准备一次，最多三条。'
            '确认后仅报告有依据的标题和链接，不下载、不另行检索。'),
            delivery_mode='start',idempotency_key=uuid.uuid4().hex))).raise_for_status().json()['id']
        async with asyncio.timeout(300):
            while True:
                v=await get('turns/'+turn)
                if v['state'] in ('FAILED','CANCELLED','COMPLETED','WAITING_USER'):
                    break
                await asyncio.sleep(1)
        drafts=await get(base+'job-group-drafts')
        check(len(drafts)==1 and v['state'] in ('COMPLETED','WAITING_USER'),'draft_count')
        draft=drafts[0]
        check(draft['state']=='AWAITING_CONFIRMATION' and len(draft['jobs'])==1,'not_single')
        job=draft['jobs'][0]
        params=job['parameters']
        check(job['adapter']=='reference.discover' and params['query']==word
              and params['source']==source and 1<=params['limit']<=3,'scope')
        r.update(confirmed_once=True,turn_id=turn)
        save()
        submitted=(await c.post('api/job-group-drafts/'+draft['id']+'/confirm',
             headers={'X-Draft-Version':draft['request_digest']})).raise_for_status().json()
        result,=submitted['jobs']
        r['job_id']=result['id']
        save()
        async with asyncio.timeout(180):
            while True:
                value=await get('jobs/'+result['id'])
                if value['state'] in ('SUCCEEDED','FAILED','UNKNOWN','CANCELLED'):
                    break
                await asyncio.sleep(1)
        r['job_state']=value['state']
        check(value['state']=='SUCCEEDED','source_failed')
        hits=value['result']['sources']
        check(0<len(hits)<=3 and all(match(source,x['url']) and x['title'] for x in hits),'invalid_hits')
        r.update(hits=len(hits),status='success')
    finally:
        if not r.get('confirmed_once') or r.get('job_state') in ('SUCCEEDED','FAILED','CANCELLED'):
            await remove_thread(c,tid)
            r['cleanup']=True


async def main(args):
    args.report.touch(exist_ok=False,mode=0o600)
    results={}
    def save():
        tmp=args.report.with_suffix('.tmp')
        tmp.write_text(json.dumps(results,indent=2)+'\n')
        tmp.replace(args.report)
    async with httpx.AsyncClient(base_url='http://127.0.0.1:24767/',trust_env=False,timeout=30) as c:
        if os.environ.get('VELA_ACCEPTANCE_USER'):
            (await c.post('api/auth/login',json=dict(username=os.environ['VELA_ACCEPTANCE_USER'],
                 password=os.environ['VELA_ACCEPTANCE_PASSWORD']))).raise_for_status()
        for case in args.case or SOURCES:
            start=time.monotonic()
            r=results[case]=dict(source=SOURCES[case][0],status='pending')
            try:
                await trial(c,case,r,save)
            except Exception as exc:
                r.update(status='failure',reason=type(exc).__name__)
            r['seconds']=round(time.monotonic()-start,3)
            save()
            print(case,r['status'],flush=True)
            if r['status']=='failure':
                break
    return all(r['status']=='success' for r in results.values())


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--report',type=Path,required=True)
    p.add_argument('--case',choices=SOURCES,action='append')
    raise SystemExit(not asyncio.run(main(p.parse_args())))
