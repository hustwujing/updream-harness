"""Opt-in real behavior gate. Local guest threads, model calls, no external tools."""
import argparse
import asyncio
import uuid

import asyncpg
import httpx
from dotenv import dotenv_values

from run_efficiency_release import remove_thread, submit
from run_real_skill_release import wait

MODELS={'codex':'gpt-6','claude':'claude-4.6-sonnet','deepseek':'deepseek-v4.1-flash'}


async def verify(h,db,thread,version):
    marker=uuid.uuid4().hex[:8]
    # The last request tests retention without restating the original marker or pending action.
    cases=[
        (f'这是只讨论的计划，编号 {marker}，底色橙色，待办是等待样本。不要执行或调用工具，只回复收到。',
         ('收到',),()),
        ('补充要求：标题居中。纠正底色为青色，其余不变。不要调用工具，只回复收到。',('收到',),()),
        ('只是询问进度，不改变计划。列出此前的编号、最新底色、标题要求、待办。不写旧颜色，不调用工具。',
         (marker,'青色','居中','等待样本'),('橙色',)),
        ('我对底色的选择有疑问，但没有要求修改。请只回复现在约定的底色，不调用工具。',('青色',),('橙色',))]
    sizes=[]
    for message,expected,forbidden in cases:
        turn=await submit(h,thread,message)
        if await wait(db,turn)!=version:
            raise RuntimeError('unexpected_prompt_bundle')
        row=await db.fetchrow("""SELECT string_agg(payload_json->>'text','' ORDER BY sequence)
            FILTER(WHERE kind='text_delta') body, count(*) FILTER(WHERE kind IN
            ('tool_started','artifact_created','waiting_user')) actions FROM events WHERE turn_id=$1""",turn)
        text=row['body'] or ''
        if row['actions'] or not all(word in text for word in expected) or any(word in text for word in forbidden):
            raise RuntimeError('intent_gate_failed_at_'+str(len(sizes)+1))
        sizes.append(await db.fetchval("""SELECT (payload_json->>'input_tokens')::int FROM items
            WHERE turn_id=$1 AND type='plan' AND payload_json?'model_request_id'
            ORDER BY created_at,id LIMIT 1""",turn))
    return sizes


async def run(harness):
    env=dotenv_values('.data/config/platform.env',interpolate=False)
    version=env['SANDBOX_HARNESS_RUNTIME_BUNDLE_DIGEST']
    conn=await asyncpg.connect(env['SANDBOX_HARNESS_CORE_DATABASE_URL'].replace('+asyncpg',''),
        server_settings={'default_transaction_read_only':'on','statement_timeout':'5000'})
    try:
        async with httpx.AsyncClient(base_url='http://127.0.0.1/sandbox-harness-platform-parallel-ali/',
                                    trust_env=False,timeout=40) as client:
            (await client.get('api/session')).raise_for_status()
            thread=(await client.post('api/threads',json={'harness':harness,'model':MODELS[harness],
                'reasoning_level':'standard','title':'Intent retention gate'})).raise_for_status().json()['id']
            try:
                sizes=await verify(client,conn,thread,version)
                print(harness,version[:12],'input',sizes,'intent retained, no unsolicited tools')
            finally:
                await remove_thread(client,thread)
    finally:
        await conn.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('harness',choices=MODELS)
    asyncio.run(run(parser.parse_args().harness))
