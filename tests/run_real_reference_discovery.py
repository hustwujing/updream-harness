"""Live discovery over Vela's regular confirmation path. No direct upstream calls."""
import argparse
import asyncio
import json
import os
import re
from pathlib import Path
import time
from urllib.parse import urlsplit
import uuid

import httpx
from run_real_reference_behavior import check,record,remove_thread

SOURCES={'RS01':('bilibili','西湖春景'),'RS02':('bilibili_opus','西湖游记'),
         'RS03':('web','西湖十景'),'RS04':('moegirl','初音未来'),
         'RS05':('bwiki','明日方舟'),'RS06':('images','西湖荷花'),
         'RS07':('bilibili_web','折纸船教程'),'RS08':('bilibili_opus_web','西湖游记'),
         'RS09':('douyin','折纸船教程'),'RS13':('xiaohongshu','纸船手工步骤')}


def match(source,url,kind=None):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.query or parsed.fragment:
        return False
    if source=='bilibili_web':
        return parsed.hostname=='www.bilibili.com' and bool(re.fullmatch(r'/video/(BV[0-9A-Za-z]{10}|av[1-9][0-9]{0,18})',parsed.path))
    if source=='bilibili_opus_web':
        return parsed.hostname=='www.bilibili.com' and bool(re.fullmatch(r'/(read/cv|opus/)[1-9][0-9]{0,18}',parsed.path))
    if source=='xiaohongshu':
        if kind!='page' or parsed.netloc!=parsed.hostname:
            return False
        if parsed.hostname in ('xhslink.com','xhslink.cn'):
            return bool(re.fullmatch(r'/[ao]/[A-Za-z0-9_-]{6,32}',parsed.path))
        if parsed.hostname=='www.rednote.com':
            return bool(re.fullmatch(r'/(?:[a-z]{2}/)?(?:explore|discovery/item)/[a-fA-F0-9]{24}',parsed.path))
        return parsed.hostname=='www.xiaohongshu.com' and bool(
            re.fullmatch(r'/(?:explore|discovery/item)/[0-9a-fA-F]{24}',parsed.path))
    if source=='douyin':
        return parsed.hostname=='www.douyin.com' and bool(re.fullmatch(r'/video/[1-9][0-9]{0,18}',parsed.path))
    if source in ('bilibili','bilibili_opus'):
        path='/video/av' if source=='bilibili' else '/read/cv'
        return parsed.hostname=='www.bilibili.com' and parsed.path.startswith(path)
    if source=='images':
        direct=parsed.path.lower().endswith(('.jpg','.jpeg','.webp','.png'))
        return kind==('image_link' if direct else 'page')
    return parsed.hostname=={'moegirl':'zh.moegirl.org.cn','bwiki':'wiki.biligame.com'}.get(
        source,parsed.hostname)


async def trial(c,case,r,save):
    source,word=SOURCES[case]
    async def get(p):
        return (await c.get('api/'+p)).raise_for_status().json()
    session=await get('session')
    if not session.get('reference_catalog'):
        r.update(status='blocked',reason='reference_catalog_not_granted')
        return
    if source not in session.get('reference_search_sources',[]):
        r.update(status='blocked',reason='reference_source_not_granted')
        return
    catalog=await get('catalog/harnesses')
    model=next(v['default_model'] for v in catalog if v['id']=='codex')
    tid=(await c.post('api/threads',json=dict(harness='codex',model=model,reasoning_level='standard',
        title='Vela '+case))).raise_for_status().json()['id']
    record(tid,'acceptance')
    base='threads/'+tid+'/'
    try:
        turn=(await c.post('api/'+base+'turns',json=dict(message=(
            f'使用系统 Skill vela-research，使用 reference_cli --research {source} --limit 3，原样检索「{word}」，只准备一条查询，不得换来源。'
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
        check(value['result']['source']==source,'source_mismatch')
        hits=value['result']['sources']
        check(len(hits)<=3 and all(match(source,x['url'],x.get('kind')) and x['title'] for x in hits),'invalid_hits')
        r['hits']=len(hits)
        if source=='images':
            r['image_links']=sum(x['kind']=='image_link' for x in hits)
            r['pages']=len(hits)-r['image_links']
        async with asyncio.timeout(240):
            while True:
                turns=await get(base+'turns')
                if len(turns)>1 and turns[-1]['state'] in ('COMPLETED','FAILED','CANCELLED'):
                    break
                await asyncio.sleep(1)
        r['continuation']=turns[-1]['state']
        check(r['continuation']=='COMPLETED','continuation')
        check(len(await get(base+'job-group-drafts'))==1,'unexpected_draft')
        r.update(status='success' if hits else 'empty')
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
