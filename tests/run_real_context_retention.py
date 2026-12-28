"""Opt-in Ali long-context test. Uses an isolated thread and real model tokens."""
import argparse
import asyncio
import random
import uuid

import asyncpg
import httpx
from dotenv import dotenv_values
from run_efficiency_release import submit,remove_thread
from run_real_skill_release import wait


async def run(samples):
    env=dotenv_values('.data/config/platform.env',interpolate=False)
    conn=await asyncpg.connect(env['SANDBOX_HARNESS_CORE_DATABASE_URL'].replace('+asyncpg',''),server_settings={'default_transaction_read_only':'on','statement_timeout':'5000'})
    async with httpx.AsyncClient(base_url='http://127.0.0.1/sandbox-harness-platform-parallel-ali/',trust_env=False,timeout=40) as h:
        (await h.get('api/session')).raise_for_status()
        th=(await h.post('api/threads',json={'harness':'codex','model':'gpt-6','reasoning_level':'standard','title':'Context preservation gate'})).raise_for_status().json()['id']
        try:
            suffix=uuid.uuid4().hex[:6]
            required=['核对色彩','青色','/workspace/project/work/check-'+suffix+'.csv','等待样本']
            messages=[
                '这是会话记忆验收。请在接下来的轮次记住以下计划，不实际执行，不创建任何文件或调用工具。目标：核对色彩。颜色：橙色。计划路径：'+required[2]+'。待办：等待样本。只回复收到。',
                '验收补充：唯一纠正是颜色改为青色。保留原有目标、计划路径和待办，下一轮需要精确复述。这段合成的数字测试数据无实际意义，请忽略且无需处理、无需调用工具，只回复收到。\n'+' '.join(str(random.Random(i).randrange(100,1000)) for i in range(samples))+'\n测试数据结束。只回复收到。',
                '请根据前两轮的计划及纠正，逐字列出当前目标、最终颜色、完整计划路径和待办，四项之间用换行分隔，不写旧颜色，不调用工具。']
            counts=[]
            for n,message in enumerate(messages):
                t=await submit(h,th,message)
                v=await wait(conn,t)
                if v!=env['SANDBOX_HARNESS_RUNTIME_BUNDLE_DIGEST']:
                    raise RuntimeError('bundle_changed')
                sizes=await conn.fetch("""select (payload_json->>'input_tokens')::int as size from items where turn_id=$1 and type='plan' and payload_json?'model_request_id' order by created_at""",t)
                measured=[r['size'] for r in sizes if r['size']]
                if not measured:raise RuntimeError('missing_model_usage')
                counts.append(measured)
                print('turn',n+1,measured,flush=True)
            ok=await conn.fetchval("""with answer as (select string_agg(payload_json->>'text','' order by sequence) as body from events where turn_id=$1 and kind='text_delta') select bool_and(position(s in body)>0 and position('橙色' in body)=0) from answer cross join unnest($2::text[]) s""",t,required)
            print('all four retained',ok)
            if not ok:raise RuntimeError('recall_check_failed')
            if samples==46500 and (len(counts[1])<2 or max(counts[1])<100000 or counts[2][0]>=max(counts[1])*.75):
                raise RuntimeError('context_reduction_not_observed')
        finally:
            try:
                await remove_thread(h,th)
            finally:
                await conn.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,choices=(29000,46500),required=True)
    asyncio.run(run(parser.parse_args().samples))
