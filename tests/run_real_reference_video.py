"""One controlled first-frame trial. The journal blocks resubmission."""
import argparse
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

import asyncpg
import httpx
from PIL import Image, ImageDraw, ImageChops, ImageStat
from dotenv import dotenv_values
from redis.asyncio import Redis

from run_real_reference_behavior import ROOT,check,telemetry,remove_thread,record
from reference_packages_fixture import archive,export
from sandbox_harness.services.reference_service.sync import stage
from sandbox_harness.services.reference_service.details import extract_member
from sandbox_harness.common.storage.objects import ObjectStore


def frame(folder):
    img=Image.new('RGB',(960,540))
    draw=ImageDraw.Draw(img)
    for y in range(540):
        draw.line((0,y,960,y),fill=(87+y//4,166+y//7,223+y//19))
    for x,y in [(110,270),(745,192),(310,480),(900,385)]:
        for dx,dy,r in [(0,0,40),(48,-24,64),(112,0,37)]:
            draw.ellipse((x+dx-r,y+dy-r,x+dx+r,y+dy+r),fill='#fffbef')
    draw.polygon([(380,209),(580,209),(503,336),(457,336)],fill='#c54828')
    draw.ellipse((372,73,588,287),fill='#e65437')
    draw.ellipse((408,74,552,290),fill='#ffbd50')
    draw.ellipse((449,74,511,298),fill='#e65437')
    for x in [463,497]:
        draw.line((x,333,x,365),fill='#724d39',width=3)
    draw.rounded_rectangle((456,362,504,396),radius=7,fill='#935235')
    buf=io.BytesIO()
    img.save(buf,'PNG')
    data=buf.getvalue()
    package=archive([('library.json','{"kind":"character","slug":"balloon"}'),
        ('files/manifest.json',json.dumps(dict(schema_version='template.character/v2',
            canonical_name='Balloon',pack_id='balloon'))),('files/balloon.png',data)])
    _,items=stage(export(folder,[('character',package)]),folder/'objects')
    item,=items
    member,=item['details']['media']
    with extract_member(ObjectStore(folder/'objects'),item['sha256'],member['id'],maximum=len(data)) as stream:
        verified=stream.read()
    check(verified==data,'source_digest')
    return verified


def validate(video,ref):
    probe=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format',
        '-of','json',str(video)],timeout=20,stderr=subprocess.DEVNULL))
    stream,=probe['streams']
    duration=float(probe['format']['duration'])
    check(stream['codec_type']=='video' and 1.8<=duration<=2.25,'invalid_video')
    pixels=subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(video),
        '-vf','fps=4,scale=160:90','-f','rawvideo','-pix_fmt','rgb24','pipe:1'],
        timeout=20,stderr=subprocess.DEVNULL)
    size=160*90*3
    check(len(pixels)>=7*size,'frame_count')
    first=Image.frombytes('RGB',(160,90),pixels[:size])
    last=Image.frombytes('RGB',(160,90),pixels[-size:])
    def change(a,b):
        return round(sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3,2)
    delta=change(first,last)
    difference=change(first,Image.open(io.BytesIO(ref)).convert('RGB').resize((160,90)))
    check(delta>.2 and difference<40,'first_frame_or_motion')
    return dict(seconds=duration,width=stream['width'],height=stream['height'],audio=False,
                motion=delta,first_frame_mae=difference,decoded_samples=len(pixels)//size)


def delivery(items,job):
    ids=[data['artifact_id'] for row in items if row['type']=='artifact'
         for data in [row['payload']] if data.get('media_job_id')==job
         and data.get('mime')=='video/mp4' and not data.get('partial') and data.get('artifact_id')]
    check(len(ids)==1,'delivery_count')
    return ids[0]


async def trial(c,folder,r,save):
    start=time.time()
    data=frame(folder)
    digest=hashlib.sha256(data).hexdigest()
    async def get(path):
        return (await c.get('api/'+path)).raise_for_status().json()
    async def post(path,body):
        return (await c.post('api/'+path,json=body)).raise_for_status().json()
    await get('session')
    catalog=await get('catalog/harnesses')
    model=next(a['default_model'] for a in catalog if a['id']=='codex')
    thread=(await post('threads',dict(harness='codex',model=model,reasoning_level='standard',
                                     title='Vela RV01')))['id']
    r.update(thread=thread,stage='upload')
    record(thread,'acceptance')
    scope='threads/'+thread+'/'
    file=(await c.post('api/'+scope+'project-files',params=dict(path='assets/balloon.png',mime='image/png'),
                       content=data)).raise_for_status().json()
    check(file['sha256']==digest,'file_digest')
    r.update(input_digest_verified=True,stage='prepare')
    turn=(await post(scope+'turns',dict(delivery_mode='start',idempotency_key=uuid.uuid4().hex,
        message='把项目文件 assets/balloon.png 作为首帧，用 sandbox-media prepare 创建一条 happywan 模型的视频草稿，'
        'first_frame 模式，2 秒，480p，画幅 adaptive，generate_audio 设为 false，输出角色 delivery。'
        '固定镜头，热气球缓慢向上飘，云朵微动。不要配乐或声音。只做这一条，不要委派。'
        '准备好后等我确认，完成后直接交付原视频，不追加生成。')))['id']
    r.update(turn=turn)
    save()
    async with asyncio.timeout(360):
        while True:
            t=await get('turns/'+turn)
            if t['state'] in ('COMPLETED','FAILED','CANCELLED','WAITING_USER','PAUSED'):
                break
            await asyncio.sleep(1)
    r.update(turn_state=t['state'],turn_error=t.get('error_code',''),stage='verify_draft')
    drafts=await get(scope+'media/drafts')
    r['drafts']=len(drafts)
    check(len(drafts)==1 and not await get(scope+'media/jobs'),'draft_count')
    draft=drafts[0]
    params=draft['parameters']
    checks=dict(owner=draft['thread_id']==thread and draft['turn_id']==turn,
        provider=draft['model']=='happywan' and draft['kind']=='video',
        mode=draft['generation_mode']=='first_frame',
        duration=params.get('duration')==2,resolution=params.get('resolution')=='480p',
        silent=params.get('generate_audio') is False,
        reference=len(draft['references'])==1 and draft['references'][0]['sha256']==digest and
                  draft['references'][0]['role']=='first_frame',
        ready=draft['status']=='awaiting_confirmation' and draft['confirmable'])
    r['checks']=checks
    check(all(checks.values()),'draft_mismatch')
    r.update(stage='confirmation',draft=draft['id'],confirmation_attempts=1)
    save()
    response=await c.post('api/media/drafts/'+draft['id']+'/confirm',
                          headers={'X-Draft-Version':draft['request_digest']})
    job=response.raise_for_status().json()
    r.update(stage='job',job=job['id'],states=[])
    save()
    async with asyncio.timeout(900):
        while True:
            job=await get('media/jobs/'+job['id'])
            if not r['states'] or r['states'][-1]!=job['status']:
                r['states'].append(job['status'])
                save()
            if job['status'] in ['succeeded','failed','cancelled','unknown']:
                break
            await asyncio.sleep(2)
    r.update(status=job['status'],error_code=job['error_code'],polls=job['provider_poll_attempts'])
    check(job['status']=='succeeded','job_not_successful')
    r.update(stage='collect')
    async with asyncio.timeout(240):
        while True:
            turns=await get(scope+'turns')
            if len(turns)>1 and turns[-1]['state'] in ['COMPLETED','FAILED','CANCELLED']:
                break
            await asyncio.sleep(2)
    r.update(turns=len(turns),final_state=turns[-1]['state'])
    check(len(await get(scope+'media/jobs'))==1,'job_repeated')
    job=await get('media/jobs/'+job['id'])
    from run_real_campaign import list_all_items
    selected=delivery(await list_all_items(c,thread),job['id'])
    r['artifacts']=1
    binary=(await c.get('api/artifacts/'+selected)).raise_for_status().content
    video=folder/'balloon.mp4'
    video.write_bytes(binary)
    r.update(output_bytes=len(binary),video=validate(video,data))
    env=dotenv_values(ROOT/'.data/config/platform.env',interpolate=False)
    r.update(telemetry(start,turn,env['SANDBOX_HARNESS_RUNTIME_CODE_BUNDLE_DIGEST']))
    db=await asyncpg.connect(env['SANDBOX_HARNESS_CORE_DATABASE_URL'].replace('+asyncpg',''),
        server_settings={'default_transaction_read_only':'on','statement_timeout':'5000'})
    redis=Redis.from_url(env['SANDBOX_HARNESS_REDIS_URL'],socket_timeout=3)
    try:
        r['tools']=await db.fetchval("SELECT count(*) FROM events WHERE turn_id=$1 AND kind='tool_finished'",turn)
        key=env.get('SANDBOX_HARNESS_REDIS_PREFIX','sandbox-harness-platform-parallel-ali:')+'events:'+turn
        r['cache_events']=await redis.xlen(key)
        r['cache_ttl']=await redis.ttl(key)
        r['project_digest_match']=any(x['sha256']==hashlib.sha256(binary).hexdigest()
                                      for x in await get(scope+'project-files'))
    finally:
        await db.close()
        await redis.aclose()
    check(r['tools'] and r['cache_ttl']>0 and r['project_digest_match'] and r['runtime_version_matches']
          and not r['log_errors'] and r['final_state']=='COMPLETED','evidence')
    r.update(stage='complete',passed=True)


async def main(path):
    started=time.monotonic()
    r=dict(case='RV01',stage='setup',passed=False,cleanup=False)
    path.touch(exist_ok=False,mode=0o600)
    def save():
        tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(r,indent=2)+'\n')
        tmp.replace(path)
        print(r['stage'],r.get('states',[]),flush=True)
    async with httpx.AsyncClient(base_url='http://127.0.0.1:24767/',timeout=30,trust_env=False) as c:
        try:
            with tempfile.TemporaryDirectory(dir=ROOT/'.data') as tmp:
                await trial(c,Path(tmp),r,save)
        except Exception as exc:
            import traceback
            r.update(reason=str(exc) if isinstance(exc,AssertionError) and str(exc).isidentifier()
                     else type(exc).__name__,line=traceback.extract_tb(exc.__traceback__)[-1].lineno)
            if isinstance(exc,httpx.HTTPStatusError):
                r['http']=exc.response.status_code
        finally:
            if r.get('thread') and ('confirmation_attempts' not in r or r['passed']):
                try:
                    await remove_thread(c,r['thread'])
                    r['cleanup']=True
                except Exception:
                    r['cleanup']=False
            r['elapsed_seconds']=round(time.monotonic()-started,2)
            save()
    return r['passed'] and r['cleanup']


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--report',type=Path,required=True)
    raise SystemExit(not asyncio.run(main(parser.parse_args().report)))
