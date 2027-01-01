"""Run candidate web files and isolated Vela API, using the signed test catalog."""
import asyncio
import json
import os
from pathlib import Path
import socket
import time
from unittest.mock import patch

import uvicorn
from test_job_api import settings
from sandbox_harness.services.api import app as module
from sandbox_harness.common.catalog.reference_client import ReferenceClient


async def browser_probe(folder,config,reader,details,report,dist):
    root=Path(__file__).resolve().parents[1]
    title=next(row['title'] for _,row in details if row['kind']=='character'
               and any(m['preview'] for m in row['media']))
    original=module.resource_path
    config.reference_switch_file.write_text('off')
    with patch.object(ReferenceClient,'configured',return_value=reader),patch.object(
            module,'resource_path',side_effect=lambda key:dist if key=='web' else original(key)):
        api=module.create_app(settings(folder))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        url='http://127.0.0.1:'+str(sock.getsockname()[1])+'/'
        server=uvicorn.Server(uvicorn.Config(api,access_log=False,log_level='warning',ws='none'))
        task=asyncio.create_task(server.serve(sockets=[sock]))
        proc=None
        try:
            async with asyncio.timeout(90):
                while not server.started:
                    if task.done():
                        await task
                        raise AssertionError('api_not_started')
                    await asyncio.sleep(.05)
                env={'NODE_PATH':str(root/'web/node_modules'),'PATH':os.environ['PATH'],
                     'TEST_BASE_URL':url,'TEST_REFERENCE_NAME':title,'TMPDIR':str(folder),
                     'HOME':str(folder),'PLAYWRIGHT_BROWSERS_PATH':str(root/'.data/playwright-browsers')}
                proc=await asyncio.create_subprocess_exec('node',str(root/'tests/browser_reference_live.cjs'),
                    env=env,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
                started=time.monotonic()
                while line:=await proc.stdout.readline():
                    message=json.loads(line)
                    action=message.pop('action')
                    if action=='failed':
                        report['browser_failure']=message
                        raise AssertionError('browser_failure')
                    case='RB01' if message['width']==1280 else 'RB02'
                    report['active']=case
                    if action=='enable':
                        config.reference_owners=await api.state.store.owner_id_for_thread(message['id'])
                        config.reference_switch_file.write_text('on')
                    elif action=='disable':
                        config.reference_switch_file.write_text('off')
                    elif action=='done':
                        report['results'][case]=dict(**message,passed=True,seconds=round(time.monotonic()-started,3))
                        print(case,'ok',flush=True)
                        started=time.monotonic()
                    else:
                        raise AssertionError('unexpected_message')
                    proc.stdin.write(b'ok\n')
                    await proc.stdin.drain()
                    if case=='RB02' and action=='done':
                        proc.stdin.close()
                if await proc.wait()!=0 or 'RB02' not in report['results']:
                    raise AssertionError('browser_exit')
        finally:
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()
            server.should_exit=True
            await asyncio.wait_for(task,10)
