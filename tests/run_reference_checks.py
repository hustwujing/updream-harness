"""Run Vela reference tests with private disposable PostgreSQL and Redis sockets."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import time

import pytest
from check_engineering_standards import disposable_postgres, ROOT


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--http-only',action='store_true')
    args=parser.parse_args()
    os.chdir(ROOT)
    for key in tuple(os.environ):
        if key.startswith('SANDBOX_HARNESS_REFERENCE_'):
            del os.environ[key]
    with tempfile.TemporaryDirectory(dir=ROOT/'.data') as work, disposable_postgres() as (_,db):
        path=Path(work)/'redis.sock'
        proc=subprocess.Popen(['redis-server','--port','0','--unixsocket',str(path),
            '--save','','--appendonly','no','--dir',work],stdout=subprocess.DEVNULL)
        try:
            for _ in range(50):
                if path.exists():
                    break
                time.sleep(.1)
            if not path.is_socket():
                raise RuntimeError('isolated_redis_unavailable')
            os.environ['REFERENCE_TEST_REDIS']='unix://'+str(path)
            for name,authority in [('REFERENCE_TEST_DSN','reference_test'),
                                   ('REFERENCE_HTTP_TEST_DSN','reference_http_test')]:
                os.environ[name]=db(authority).replace('+asyncpg','')
            tests=sorted(str(p) for p in Path('tests').glob('test_reference_*.py'))
            if args.http_only:
                tests=['tests/test_reference_http.py']
            return pytest.main(['-q','--tb=short','--basetemp='+str(Path(work)/'tests'),*tests])
        finally:
            proc.terminate()
            proc.wait(10)


if __name__=='__main__':
    raise SystemExit(main())
