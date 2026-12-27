"""Run a local two-page confirmation race with the built UI and a disposable API."""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import threading
import time

import uvicorn

from test_job_api import ROOT, create_app, settings


def main():
    for key in list(os.environ):
        if key.startswith('SANDBOX_HARNESS_') and key != 'SANDBOX_HARNESS_RESOURCE_ROOT':
            del os.environ[key]
    env = {**os.environ, 'APPROVAL_FIXTURE_ID':secrets.token_hex(16), 'NODE_PATH':str(ROOT/'web/node_modules')}
    env.setdefault('PLAYWRIGHT_BROWSERS_PATH',str(ROOT/'.data/playwright-browsers'))
    with tempfile.TemporaryDirectory(dir=ROOT/'.data') as work, socket.socket() as listener:
        cfg = settings(Path(work))
        assert cfg.backend == 'fake' and cfg.object_backend == 'local'
        app = create_app(cfg)

        @app.get('/approval-test-instance')
        async def fixture_id():
            return {'id':env['APPROVAL_FIXTURE_ID']}

        # Exercise the real HTTP/DB path without scheduling any model work.
        app.state.broker._schedule = lambda turn_id: None
        listener.bind(('127.0.0.1',0))
        server = uvicorn.Server(uvicorn.Config(app,access_log=False,log_level='warning'))
        thread = threading.Thread(target=server.run,kwargs={'sockets':[listener]},daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                if not thread.is_alive():
                    raise RuntimeError('isolated_api_start_failed')
                time.sleep(.1)
            if not server.started:
                raise RuntimeError('isolated_api_start_timeout')
            for journey in ('browser_approval_race.cjs', 'browser_workspace_journey.cjs'):
                subprocess.run(['node',ROOT/'tests'/journey, str(listener.getsockname()[1])],
                               env=env,timeout=60,check=True)
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            if thread.is_alive():
                raise RuntimeError('isolated_api_shutdown_timeout')


if __name__ == '__main__':
    main()
