"""Use an isolated guest session to check system Skill discovery and local use."""
import argparse
import asyncio
import json
import time
from pathlib import Path

import asyncpg
import httpx
from dotenv import dotenv_values

from run_efficiency_release import submit, remove_thread


MODELS={'codex':'gpt-6','claude':'claude-4.6-sonnet','deepseek':'deepseek-v4.1-flash'}
PROMPT="""这是离线技能验收。请从当前安装的系统技能中找到数据质量审计技能，使用本地文件读取工具或 shell 读取它的 SKILL.md 前 20 行，确认其中的步骤。
在临时目录创建如下 CSV，并实际执行该技能自带的空值统计脚本读取它，使用默认阈值。
id,amount
1,5
2,
3,10
4,20
只回复技能名、脚本文件名、amount 空值率和判定。禁止自行计算替代脚本，禁止联网、安装依赖、委派、交付文件。"""
# Only boolean evidence leaves the test Turn. Tool arguments and results stay in Core.
EVIDENCE="""
WITH receipts AS (
 SELECT kind,payload_json p FROM events WHERE turn_id=$1
), answer AS (
 SELECT string_agg(payload_json->>'text','' ORDER BY sequence) body FROM events
 WHERE turn_id=$1 AND kind='text_delta'
)
SELECT EXISTS(SELECT 1 FROM receipts WHERE kind IN ('tool_output','tool_finished')
  AND p::text LIKE '%Null and completeness audit%'
  AND p::text LIKE '%Duplicate detection%') read_guide,
 EXISTS(SELECT 1 FROM receipts WHERE kind IN ('tool_started','tool_finished')
  AND p::text LIKE '%null_counter.py%') script_seen,
 EXISTS(SELECT 1 FROM receipts WHERE kind IN ('tool_output','tool_finished')
  AND p::text LIKE '%amount%' AND p::text LIKE '%FAIL%' AND p::text LIKE '%25%') tool_result,
 body LIKE '%data-quality-audit%' AND body LIKE '%null_counter.py%'
 AND body LIKE '%25%' AND upper(body) LIKE '%FAIL%' answer_correct
FROM answer
"""


def verified_count(start,turn,version,expected):
    for path in Path('.data/logs').glob('gateway-*.jsonl'):
        if path.stat().st_mtime<start:
            continue
        with path.open('rb') as stream:
            for line in stream:
                if b'runtime.skills.materialized' not in line or turn.encode() not in line:
                    continue
                try:
                    row=json.loads(line)
                except ValueError:
                    continue
                attrs=row.get('attributes') or {}
                if (row.get('event_name')=='runtime.skills.materialized'
                        and attrs.get('updream.turn_id')==turn
                        and (row.get('resource') or {}).get('service.version')==version
                        and attrs.get('updream.skill_count')==expected):
                    return True
    return False


async def run(harness):
    env=dotenv_values('.data/config/platform.env',interpolate=False)
    version=env['SANDBOX_HARNESS_RUNTIME_CODE_BUNDLE_DIGEST']
    manifest=json.loads(Path('runtime/skills/manifest.json').read_text())
    expected=sum(harness in row['supported_harnesses'] for row in manifest['skills'])
    async with httpx.AsyncClient(base_url='http://127.0.0.1/sandbox-harness-platform-parallel-ali/',
                                 trust_env=False,timeout=30) as client:
        (await client.get('api/session')).raise_for_status()
        start=time.time()
        thread=(await client.post('api/threads',json={'harness':harness,'model':MODELS[harness],
            'reasoning_level':'standard','title':'Primary Skill gate'})).raise_for_status().json()['id']
        try:
            conn=await asyncpg.connect(env['SANDBOX_HARNESS_CORE_DATABASE_URL'].replace('+asyncpg',''),
                server_settings={'default_transaction_read_only':'on','statement_timeout':'5000'})
            try:
                turn=await submit(client,thread,PROMPT)
                for _ in range(300):
                    await asyncio.sleep(1)
                    state=await conn.fetchval('SELECT state FROM turns WHERE id=$1',turn)
                    if state in ('COMPLETED','FAILED','WAITING_USER','CANCELLED','PAUSED'):
                        break
                evidence=dict(await conn.fetchrow(EVIDENCE,turn))
                count_ok=verified_count(start,turn,version,expected)
                print(harness,state,'expected',expected,'verified',count_ok,evidence,flush=True)
                if state!='COMPLETED' or not count_ok or not all(evidence.values()):
                    raise RuntimeError('primary_skill_check_failed')
            finally:
                await conn.close()
        finally:
            await remove_thread(client,thread)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('harness',choices=MODELS)
    asyncio.run(run(parser.parse_args().harness))
