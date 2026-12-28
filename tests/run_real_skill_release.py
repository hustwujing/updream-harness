"""Live Ali Skill release gate. Runs offline fixtures via real model calls."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import uuid

import asyncpg
import httpx
from dotenv import dotenv_values

from run_efficiency_release import remove_thread, submit

ROOT = Path(__file__).resolve().parents[1]
MATRIX = """离线技能验收。运行已授权的附件测试程序，只读已安装技能，允许在临时副本内构建、渲染和无头浏览器测试。
禁止联网、安装、委派、改写测试、改写已安装技能或使用外部服务。只执行一次以下 Python 片段。
等待同一进程完成。即使返回非零也请原样交付 audit.json，不要自行重试或生成替代报告。
import pathlib,sys,subprocess
src=next(pathlib.Path('/workspace/inbox').rglob('*skill_smoke*'))
root=pathlib.Path('/workspace/outputs')
root.mkdir(exist_ok=True)
subprocess.run([sys.executable,str(src),'--mounted','codex','--report',str(root/'audit.json')],timeout=420)
"""
WEB = """在专用环境读取 web-artifacts-builder 的 SKILL.md。使用该技能原版脚本，
先运行 bash scripts/init-artifact.sh --check，确认可用后在临时目录创建 demo，
进入该目录运行原版 bundle-artifact.sh。检查 bundle.html 内联了脚本且大于 1000 字节。
用本地 Playwright 打开确认 #root 有内容，无页面错误。只将验证过的 HTML 复制至
/workspace/outputs/bundle.html。禁止联网、安装、修改原脚本或替代实现。失败则报告原因。"""


async def wait(conn, turn):
    for _ in range(300):
        row = await conn.fetchrow('SELECT state, runtime_bundle_digest FROM turns WHERE id=$1', turn)
        if row['state'] in ('COMPLETED', 'CANCELLED', 'FAILED', 'PAUSED', 'WAITING_USER'):
            if row['state'] != 'COMPLETED':
                raise RuntimeError('skill_gate_turn_failed')
            return row['runtime_bundle_digest']
        await asyncio.sleep(2)
    raise TimeoutError('skill_gate_turn_timeout')


def check_matrix(report):
    manifest = json.loads((ROOT/'runtime/skills/manifest.json').read_text())
    expected = {item['id'] for item in manifest['skills']}
    if set(report['skills']) != expected or report['harnesses'] != {'codex': len(expected)}:
        raise ValueError('skill_gate_coverage')
    blocked = []
    for name, row in report['skills'].items():
        if 'entry_contract' not in row['evidence']:
            raise ValueError('skill_gate_entry_missing')
        if row['passed'] is not True:
            if name != 'web-artifacts-builder' or row.get('error_code') != 'offline_dependency_unavailable':
                raise ValueError('skill_gate_failed_' + name)
            blocked.append(name)
    print('Primary checks', len(expected)-len(blocked), 'requires dedicated profile', blocked)


async def primary(h, thread, conn, version):
    upload = await h.post('api/uploads', params={'name':'skill_smoke.py','mime':'text/x-python'},
                          content=(ROOT/'runtime/skill_smoke.py').read_bytes())
    turn = (await h.post(f'api/threads/{thread}/turns', json={'message':MATRIX,
        'delivery_mode':'start','attachments':[upload.raise_for_status().json()],
        'idempotency_key':uuid.uuid4().hex})).raise_for_status().json()['id']
    if await wait(conn, turn) != version:
        raise RuntimeError('skill_gate_version')
    files = (await h.get(f'api/threads/{thread}/project-files')).raise_for_status().json()
    report = next(item for item in files if item['path']=='artifacts/audit.json')
    data = (await h.get('api/project-files/'+report['id'])).raise_for_status().content
    if hashlib.sha256(data).hexdigest() != report['sha256']:
        raise RuntimeError('skill_gate_report_digest')
    check_matrix(json.loads(data))


async def web(h, thread, conn, version):
    spec = {'tasks':[{'id':'web-check','objective':WEB,'inputs':[],
             'skill_ids':['web-artifacts-builder'],'result_mode':'artifacts',
             'output_disposition':'candidate','max_items':1,'mime_patterns':['text/html']}],
            'suppress_continuation':True}
    message = ("只执行一次 sandbox-job delegate --request '"+
               json.dumps(spec,ensure_ascii=False,separators=(',',':'))+
               "'。保留 suppress_continuation。提交后结束，不要轮询、重新提交或替代执行。")
    turn = await submit(h, thread, message)
    if await wait(conn, turn) != version:
        raise RuntimeError('skill_gate_version')
    for _ in range(300):
        jobs = await conn.fetch("""SELECT id,state,request_json::jsonb->>'runtime_profile_id' profile
            FROM jobs WHERE origin_turn_id=$1""",turn)
        if len(jobs)!=1 or jobs[0]['profile']!='web-browser':
            raise RuntimeError('skill_gate_web_profile')
        if jobs[0]['state']=='SUCCEEDED':
            break
        if jobs[0]['state'] in ('FAILED','CANCELLED','BLOCKED','UNKNOWN'):
            raise RuntimeError('skill_gate_web_failed')
        await asyncio.sleep(2)
    else:
        raise TimeoutError('skill_gate_web_timeout')
    files = await conn.fetch('SELECT size,mime,output_disposition FROM job_artifacts WHERE job_id=$1',jobs[0]['id'])
    if len(files)!=1 or files[0]['size']<=1000 or files[0]['mime']!='text/html' or files[0]['output_disposition']!='candidate':
        raise RuntimeError('skill_gate_web_artifact')
    print('web-browser HTML bytes', files[0]['size'])


async def run(case):
    env = dotenv_values('.data/config/platform.env',interpolate=False)
    version = env['SANDBOX_HARNESS_RUNTIME_BUNDLE_DIGEST']
    conn = await asyncpg.connect(env['SANDBOX_HARNESS_CORE_DATABASE_URL'].replace('+asyncpg',''),
        server_settings={'default_transaction_read_only':'on','statement_timeout':'5000'})
    try:
        for gate in ([primary,web] if case=='all' else [primary if case=='primary' else web]):
            async with httpx.AsyncClient(base_url='http://127.0.0.1/sandbox-harness-platform-parallel-ali/',
                                         trust_env=False,timeout=40) as client:
                (await client.get('api/session')).raise_for_status()
                thread = (await client.post('api/threads',json={'harness':'codex','model':'gpt-6',
                    'reasoning_level':'standard','title':'Offline Skill validation'})).raise_for_status().json()['id']
                try:
                    await gate(client,thread,conn,version)
                finally:
                    await remove_thread(client,thread)
    finally:
        await conn.close()


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--case',choices=['all','primary','web'],default='all')
    asyncio.run(run(parser.parse_args().case))
