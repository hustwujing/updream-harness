"""Live primary Harness tests of candidate guidance via the private Skill API."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import secrets
import time
import uuid

import asyncpg
from dotenv import dotenv_values
import httpx
from redis.asyncio import Redis

from run_real_environment_restore_stage import remove_thread
from traffic_registry import record
from sandbox_runtime.skills import PRIVATE_SKILL_GUIDANCE

ROOT=Path(__file__).resolve().parents[1]
CASES={
'RM01':('codex','template','模板有两个变体。A 是 a1 3秒、a2 5秒，B 是 b2 2秒、b1 5秒、b3 1秒。我要 B，依序列出镜号 shots 和各镜毫秒数 ms，均用数组。',
        {'shots':['b2','b1','b3'],'ms':[2000,5000,1000]}),
'RM02':('claude','cast','小队从左到右是阿岚和阿平。阿岚有雨衣版 R 和制服版 U，阿平只有 P，原音轨是 T。只把左侧换成制服。返回从左至右的造型 ID 数组 looks 和音轨 ID audio。',
        {'looks':['U','P'],'audio':'T'}),
'RM03':('deepseek','reference','我提供的是完整清单，不必查询。小队两人，甲的原件 A 已登记在项目并授权，乙仅有预览 B，未导入。现在可用于制作的是哪些原件 ID？给出可用 ID 数组 ready 和缺原件的人名数组 missing。',
        {'ready':['A'],'missing':['乙']}),
'RM04':('codex','research','现有摘要显示 K 是首发原片、J 是二次剪辑、M 是图片链接，均未打开。仅据此列出原片 ID original、是否看过原片 viewed、能否确认图片分辨率 resolution_known。后两项用布尔值。',
        {'original':'K','viewed':False,'resolution_known':False}),
'RM05':('claude','screenwriting','原稿是姐姐向弟弟道歉，结局为二人和解。把道歉改成一句自然的中文对白，不超过十二个字，含“对不起”。只返回说话人 speaker、对白 line、结局 outcome（和解或决裂）。',
        {'speaker':'姐姐','outcome':'和解'}),
'RM06':('deepseek','shot-plan','三镜以 S1、S2、S3 顺序播放。S2 必须接 S1 的尾帧，S3 是独立空镜。列出播放顺序 play 和第一批能立即制作的镜号 first，用数组。',
        {'play':['S1','S2','S3'],'first':['S1','S3']}),
'RM07':('codex','cut-review','三镜素材画面和原音都正确。只有第二镜字幕晚了 250 毫秒，目前区间为 3250 到 4750 毫秒。请给出调整后起止时间的整数数组 ms、需改动的镜号整数数组 shots、是否要重拍 reshoot（布尔）。',
        {'ms':[3000,4500],'shots':[2],'reshoot':False}),
'RM08':('codex','cast','黄帽的小林先举手，橙衣的小齐再击掌。反打后小林在画面右侧，小齐在左侧。小齐说“好了”，小林听。返回按动作顺序的人名数组 order 和说话人 speaker。',
        {'order':['小林','小齐'],'speaker':'小齐'}),
'RM09':('deepseek','template','指定的两段节奏为 1750 毫秒、2250 毫秒。两个素材实际均为 73 帧、24 fps，均从头取。交付 24 fps。给出两段各自的帧数数组 frames 和总时长整数 total_ms。',
        {'frames':[42,54],'total_ms':4000}),
'RM10':('codex','shot-plan','镜头 B 续接 A，A 原片 73 帧，采用第 8 至第 55 帧，含两端，从 0 编号。C 是独立空镜。B 应取 A 的哪帧作为衔接参考？给出整数 index 和不依赖 A 的其他镜头数组 independent。',
        {'index':55,'independent':['C']}),
'RM11':('claude','cut-review','画面不能动。两句旁白独立，之间有充足留白。第一句声音比嘴早 80 毫秒，第二句声音比嘴晚 120 毫秒。环境声在独立轨并已对齐。给出两个声音的偏移毫秒整数数组 offsets，正数表示向后推，再给环境声偏移整数 ambience。',
        {'offsets':[80,-120],'ambience':0}),
'RM12':('deepseek','research','我只要核实现有检索，不要新增查询。提交后未收到回执、同一请求标识更换关键词后冲突、来源已关闭。当前是否应换 ID 重发？按顺序返回布尔数组 retry。来源关闭是否表示没有匹配？返回布尔值 noResults。',
        {'retry':[False,False,False],'noResults':False})}


def check(value,code):
    if not value:
        raise AssertionError(code)


def telemetry(start,turn,expected):
    rows=runtime=errors=0
    versions=set()
    for path in (ROOT/'.data/logs').glob('*.telemetry.jsonl'):
        if path.stat().st_mtime<start:
            continue
        with path.open('rb') as stream:
            for line in stream:
                if turn.encode() not in line:
                    continue
                try:
                    row=json.loads(line)
                except ValueError:
                    continue
                a=row.get('attributes') or {}
                if a.get('updream.turn_id')!=turn:
                    continue
                rows+=1
                errors+=int(row.get('severity_text') in ('ERROR','FATAL') or row.get('level')=='ERROR')
                resource=row.get('resource') or {}
                if resource.get('service.name')=='runtime':
                    runtime+=1
                    versions.add(resource.get('service.version'))
    return dict(log_records=rows,runtime_records=runtime,log_errors=errors,
                runtime_version_matches=versions=={expected})


async def observe(db,redis,prefix,turn,published,client,report):
    events=await db.fetch("""SELECT kind,count(*) AS n FROM events
        WHERE turn_id=$1 GROUP BY kind""",turn)
    counts={r['kind']:r['n'] for r in events}
    report['event_count']=sum(counts.values())
    report['tool_events']={k:v for k,v in counts.items() if k.startswith('tool_')}
    report['event_order']=await db.fetchval("""SELECT count(*)=count(distinct sequence)
        AND max(sequence)-min(sequence)+1=count(*) FROM events WHERE turn_id=$1""",turn)
    report['version_bound']=await db.fetchval("""SELECT count(*)=1 AND bool_and(version_id=$2)
        FROM turn_user_skills WHERE turn_id=$1""",turn,published['version_id'])
    report['activations']=await db.fetchval("""SELECT coalesce(sum(activation_count),0)
        FROM turn_user_skill_usage WHERE turn_id=$1""",turn)
    key=prefix+'events:'+turn
    report['redis_length']=await redis.xlen(key)
    report['redis_ttl']=await redis.ttl(key)
    files=await db.fetch("SELECT id,path,sha256,size FROM artifacts WHERE turn_id=$1 AND NOT partial",turn)
    report['artifacts']=len(files)
    for row in files:
        if row['path']=='result.json' and row['size']<=8192:
            data=(await client.get('api/artifacts/'+row['id'])).raise_for_status().content
            report['stored_bytes_match']=len(data)==row['size'] and hashlib.sha256(data).hexdigest()==row['sha256']
            return json.loads(data)
    return None


def candidate_documents(base: Path) -> tuple[dict[str, bytes], str]:
    documents = {}
    digest = hashlib.sha256()
    for path in sorted(base.rglob('*.md')):
        relative = path.relative_to(base).as_posix()
        content = path.read_bytes()
        documents[relative] = content
        digest.update(relative.encode() + b"\0" + hashlib.sha256(content).digest())
    return documents, digest.hexdigest()


async def run(client,db,redis,env,case,output):
    harness,name,task,expected=CASES[case]
    slug='vela-'+name
    base=ROOT/'runtime/reference/skills'/slug
    documents, digest = candidate_documents(base)
    guide = 'references/sources.md' if case in ('RM04', 'RM12') else next(
        path for path in documents if path.startswith('references/'))
    heading = documents[guide].decode().splitlines()[0].lstrip('# ')
    started=time.time()
    report=dict(case=case,harness=harness,private_document=slug,passed=False,
                cleanup=False,stage='publish',skill_sha256=digest,guide_path=guide)
    thread=skill=None
    try:
        created=(await client.post('api/user-skills',json=dict(slug=slug,name=slug,
            description=(base/'SKILL.md').read_text().splitlines()[2].split(': ',1)[1]))).raise_for_status().json()
        skill=created['id']
        url='api/user-skills/'+skill
        for relative, content in documents.items():
            (await client.put(url+'/draft/files/'+relative, content=content)).raise_for_status()
        published=(await client.post(url+'/publish')).raise_for_status().json()
        report['stage']='thread'
        catalog=(await client.get('api/catalog/harnesses')).raise_for_status().json()
        model=next(a['default_model'] for a in catalog if a['id']==harness)
        report['model']=model
        thread=(await client.post('api/threads',json=dict(harness=harness,model=model,
            reasoning_level='standard',title='Vela '+case))).raise_for_status().json()['id']
        record(thread,'acceptance')
        report['stage']='submit'
        report["activation_guidance"]="candidate_in_test_input"
        prompt=PRIVATE_SKILL_GUIDANCE+"\n"+(f'使用我选择的 {slug} 私有 Skill 并实际读取它链接的参考文件 {guide}。'+task+
            '另将参考文件的一级标题原文（去掉 # 和空格）写入 guide 字段。'
            '交付一个 result.json 对象文件并验证。不联网、不委派、不生成媒体。')
        turn=(await client.post('api/threads/'+thread+'/turns',json=dict(message=prompt,
            idempotency_key=uuid.uuid4().hex,delivery_mode='queue',user_skill_ids=[skill]))).raise_for_status().json()['id']
        report.update(stage='running',turn_id=turn)
        print(case,'running',harness,flush=True)
        async with asyncio.timeout(420):
            while True:
                await asyncio.sleep(1)
                t=(await client.get('api/turns/'+turn)).raise_for_status().json()
                if t['state'] in ('COMPLETED','FAILED','CANCELLED','WAITING_USER','PAUSED'):
                    break
        report.update(stage='observe',state=t['state'],error_code=t.get('error_code'))
        await asyncio.sleep(2)
        report.update(await asyncio.to_thread(telemetry,started,turn,env['SANDBOX_HARNESS_RUNTIME_CODE_BUNDLE_DIGEST']))
        result=await observe(db,redis,env.get('SANDBOX_HARNESS_REDIS_PREFIX','sandbox-harness-platform-parallel-ali:'),
                             turn,published,client,report)
        check(t['state']=='COMPLETED','terminal_state')
        check(isinstance(result,dict),'delivery_missing')
        report['guide_correct']=result.get('guide')==heading
        report['mismatches']=[k for k,v in expected.items() if result.get(k)!=v]
        if case=='RM05':
            line=result.get('line','')
            if not isinstance(line,str) or '对不起' not in line or len(line)>12:
                report['mismatches'].append('line')
        check(not report['mismatches'] and report['guide_correct'],'answer_mismatch')
        check(report['version_bound'] and report['event_order'] and report['stored_bytes_match'],'storage_mismatch')
        check(report['tool_events'].get('tool_finished') and report['activations'],'tool_missing')
        check(report['runtime_version_matches'] and not report['log_errors'],'log_review')
        check(report['redis_length'] and 0<report['redis_ttl']<=86400,'cache_review')
        report.update(stage='complete',passed=True)
    except Exception as exc:
        report['reason']=str(exc) if type(exc) is AssertionError and str(exc).isidentifier() else type(exc).__name__
        if isinstance(exc,httpx.HTTPStatusError):
            report['status']=exc.response.status_code
    finally:
        failures=[]
        if thread:
            try:
                await remove_thread(client,thread)
            except Exception as exc:
                failures.append(type(exc).__name__)
        if skill:
            try:
                (await client.delete('api/user-skills/'+skill)).raise_for_status()
            except Exception as exc:
                failures.append(type(exc).__name__)
        report.update(cleanup=not failures,seconds=round(time.time()-started,2))
        if failures:
            report.update(passed=False,cleanup_errors=failures)
        (output/(case+'.json')).write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report),flush=True)
    return report['passed']


async def main(args):
    env=dotenv_values(ROOT/'.data/config/platform.env',interpolate=False)
    db=await asyncpg.connect(env['SANDBOX_HARNESS_CORE_DATABASE_URL'].replace('+asyncpg',''),
        server_settings={'default_transaction_read_only':'on','statement_timeout':'5000'})
    redis=Redis.from_url(env['SANDBOX_HARNESS_REDIS_URL'],socket_timeout=3)
    args.output.mkdir(parents=True,exist_ok=True)
    try:
        async with httpx.AsyncClient(base_url='http://127.0.0.1:24767/',timeout=30,trust_env=False) as client:
            (await client.post('api/auth/register',json={'username':'rf.'+uuid.uuid4().hex[:13],
                'password':secrets.token_urlsafe(24)})).raise_for_status()
            for case in args.case or CASES:
                if not await run(client,db,redis,env,case,args.output):
                    return False
        return True
    finally:
        await db.close()
        await redis.aclose()


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--case',action='append',choices=CASES)
    p.add_argument('--output',type=Path,required=True)
    try:
        raise SystemExit(not asyncio.run(main(p.parse_args())))
    except Exception as exc:
        print('setup',type(exc).__name__)
        raise SystemExit(2)
