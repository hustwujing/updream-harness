"""Compare fixed guest scenarios on Ali. Store only aggregate counters."""
import argparse
import asyncio
import json
from pathlib import Path

import asyncpg
import httpx
from dotenv import dotenv_values

from run_efficiency_release import remove_thread, submit
from run_real_skill_release import wait

CASES = {
    'plain': ('不要调用工具，只回复收到。','收到'),
    'lookup': ('只执行一次 sandbox-job catalog --section skills --id data-quality-audit，确认有此技能后只回复它的英文 ID。无需创建文件。','data-quality-audit'),
}


async def measure(conn, client, message, expected, version):
    thread = (await client.post('api/threads',json={'harness':'codex','model':'gpt-6',
        'reasoning_level':'standard','title':'Prompt budget gate'})).raise_for_status().json()['id']
    try:
        turn = await submit(client,thread,message)
        if await wait(conn, turn) != version:
            raise RuntimeError('prompt_candidate_mismatch')
        rows = await conn.fetch("""SELECT (payload_json->>'input_tokens')::int tokens,
            (payload_json->>'first_output_ms')::int latency,
            (payload_json->>'cache_read_input_tokens')::int cached
            FROM items WHERE turn_id=$1 AND type='plan' AND payload_json?'model_request_id'
            ORDER BY created_at,id""",turn)
        evidence = await conn.fetchrow("""SELECT count(*) FILTER(WHERE kind='tool_finished') calls,
            count(*) FILTER(WHERE kind='tool_finished' AND payload_json->>'is_error'='true') errors,
            position($2 in string_agg(payload_json->>'text','' ORDER BY sequence)
              FILTER(WHERE kind='text_delta'))>0 answered FROM events WHERE turn_id=$1""",turn,expected)
        if not rows or not rows[0]['tokens'] or not evidence['answered'] or evidence['errors']:
            raise RuntimeError('prompt_quality_gate')
        return dict(first_input=rows[0]['tokens'],cached=rows[0]['cached'],first_ms=rows[0]['latency'],
                    requests=len(rows),tool_calls=evidence['calls'],total_input=sum(r['tokens'] or 0 for r in rows))
    finally:
        await remove_thread(client,thread)


def check(report,baseline):
    for name in CASES:
        actual=report[name]
        if actual['tool_calls']!=int(name=='lookup'):
            raise ValueError('unexpected_tool_calls')
        if baseline:
            previous=baseline[name]
            if (actual['first_input']>18000 or actual['first_input']>=previous['first_input']
                    or actual['requests']>previous['requests'] or actual['total_input']>previous['total_input']):
                raise ValueError('prompt_budget_regression_'+name)


async def run(args):
    env=dotenv_values('.data/config/platform.env',interpolate=False)
    report={}
    conn=await asyncpg.connect(env['SANDBOX_HARNESS_CORE_DATABASE_URL'].replace('+asyncpg',''),
        server_settings={'default_transaction_read_only':'on','statement_timeout':'5000'})
    try:
        async with httpx.AsyncClient(base_url='http://127.0.0.1/sandbox-harness-platform-parallel-ali/',
                                     trust_env=False,timeout=30) as h:
            (await h.get('api/session')).raise_for_status()
            for name,(message,expected) in CASES.items():
                report[name]=await measure(conn,h,message,expected,env['SANDBOX_HARNESS_RUNTIME_BUNDLE_DIGEST'])
                print(name,report[name],flush=True)
    finally:
        await conn.close()
    check(report,json.loads(args.baseline.read_text()) if args.baseline else None)
    if args.save_baseline:
        with args.save_baseline.open('x') as output:
            json.dump(report,output)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    choice=parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--baseline',type=Path)
    choice.add_argument('--save-baseline',type=Path)
    asyncio.run(run(parser.parse_args()))
