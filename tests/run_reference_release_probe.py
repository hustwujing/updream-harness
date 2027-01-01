"""Stage and start the candidate outside any production release selection."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import tempfile
import time
from urllib.parse import urlencode
import uuid

import asyncpg
import httpx

from sandbox_harness.common.catalog.reference_client import ReferenceClient,ReferenceQuery
from sandbox_harness.services.reference_service.main import ServiceSettings
from reference_packages_fixture import export,material

ROOT=Path(__file__).resolve().parents[1]
NAME='sandbox_harness_ali_reference'
PREFIX='SANDBOX_HARNESS_REFERENCE_'


def require(ok,message):
    if not ok:
        raise AssertionError(message)


def freeze(stage,environment):
    from tools import service_release
    manifest=service_release.build_service_release(ROOT,'reference-service',stage/'service-releases',environment)
    service_release.select_service_release(stage,manifest)
    return service_release.resolve_service(stage,'reference-service')


async def check_roles(socket_path,release,env,work,report):
    admin=await asyncpg.connect(host=str(socket_path),user='postgres',database='postgres')
    try:
        for suffix in ['_owner','_import','']:
            await admin.execute('CREATE ROLE '+NAME+suffix+' LOGIN')
        await admin.execute('CREATE DATABASE '+NAME+' OWNER '+NAME+'_owner')
        await admin.execute('REVOKE ALL ON DATABASE '+NAME+' FROM PUBLIC')
        await admin.execute('GRANT CONNECT ON DATABASE '+NAME+' TO '+NAME+','+NAME+'_import')
    finally:
        await admin.close()
    def dsn(suffix):
        return f'postgresql://{NAME}{suffix}@/{NAME}?'+urlencode({'host':str(socket_path)})
    def command(*args,extra=None):
        proc=subprocess.run([release['python'],'-B','-m','sandbox_harness.services.reference_service.sync',*args],
            env={**env,**(extra or {})},cwd=work,timeout=60,capture_output=True)
        require(proc.returncode==0,'sync_'+args[0])
        return json.loads(proc.stdout)
    report['stage']='migrate'
    command('migrate',extra={PREFIX+'MIGRATION_DATABASE_URL':dsn('_owner')})
    owner=await asyncpg.connect(dsn('_owner'))
    try:
        await owner.execute((ROOT/'deploy/ali/reference_grants.sql').read_text())
    finally:
        await owner.close()
    for suffix in ['','_import']:
        db=await asyncpg.connect(dsn(suffix))
        try:
            permissions=await db.fetchrow("""SELECT has_schema_privilege('public','CREATE') AS ddl,
                has_table_privilege('reference_versions','INSERT') AS can_import,
                has_table_privilege('reference_snapshots','SELECT') AS can_read""")
            require(not permissions['ddl'] and permissions['can_read']
                    and permissions['can_import']==bool(suffix),'role_privilege')
        finally:
            await db.close()
    report['separate_roles']=True
    inbox=work/'inbox'
    inbox.mkdir(mode=0o700)
    objects=work/'objects'
    shared={PREFIX+'IMPORT_DATABASE_URL':dsn('_import'),PREFIX+'OBJECT_ROOT':str(objects)}
    def deliver(revision,ids,scope='all'):
        def edit(row):
            n=int(row['id'],16)
            row.update(id=f'{ids[n-1]:032x}',version=revision)
        path=export(work,[('character',material('character',pack_id='char'+str(i),
                    canonical_name='Sample '+str(i))) for i in ids],header=dict(scope=scope,revision=revision),change=edit)
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        path.rename(inbox/f'{revision}-{digest}.zip')
        require(command('receive',str(inbox),extra=shared)['activated']==1,'receive')
    report['stage']='initial_import'
    deliver(1,[1,2])
    require(not command('receive',str(inbox),extra=shared)['activated'],'duplicate')
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',0))
        port=probe.getsockname()[1]
    keys={PREFIX+role+'_KEY':uuid.uuid4().hex for role in ['API','WORKER','GATEWAY']}
    config={**env,**keys,PREFIX+'PORT':str(port),PREFIX+'DATABASE_URL':dsn(''),
        PREFIX+'NONCE_REDIS_URL':'unix://'+str(work/'redis.sock'),PREFIX+'OBJECT_ROOT':str(objects)}
    report['stage']='http'
    app=subprocess.Popen([release['python'],'-B','-m','sandbox_harness.services.reference_service.main'],
        env=config,cwd=work,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{port}',trust_env=False,timeout=2) as http:
            for _ in range(80):
                if app.poll() is not None:
                    raise AssertionError('reference_process_exit')
                try:
                    if (await http.get('ready')).status_code==200:
                        break
                except httpx.ConnectError:
                    pass
                await asyncio.sleep(.1)
            else:
                raise AssertionError('reference_not_ready')
            switch=ServiceSettings(reference_enabled=True,reference_switch_file=work/'switch',
                    reference_port=port,reference_owners='test')
            reader=ReferenceClient(switch,'api',keys[PREFIX+'API_KEY'])
            async def members():
                page=await reader.search('test','test',ReferenceQuery(query=''))
                return sorted(row['version'] for row in page['items'])
            require(await members()==[1,1],'all_members')
            report['stage']='incremental'
            deliver(2,[1],'selected')
            require(await members()==[1,2],'selected_members')
            (work/'switch').write_text('off')
            require((await http.get('ready')).status_code==503,'switch')
            report['stage']='withdraw'
            change=command('revoke',f'{1:032x}','2',extra=shared)
            require(change['changed'],'revoke')
            (work/'switch').write_text('on')
            require(await members()==[1],'withdraw_members')
            deliver(3,[1])
            require(await members()==[3],'replace_members')
            report.update(full=True,incremental=True,withdraw=True,reenabled=True)
    finally:
        app.terminate()
        app.wait(10)


def stage_as_operator(environment):
    with tempfile.TemporaryDirectory(dir=ROOT/'.data',prefix='probe-') as temp:
        stage=Path(temp)
        release=freeze(stage,environment)
        for name in ('deploy/ali/reference_grants.sql','tests/reference_packages_fixture.py',
                     'tests/run_reference_release_probe.py'):
            target=stage/name
            target.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(ROOT/name,target)
            target.chmod(0o444)
        for item in ('tests','deploy','deploy/ali','.data','.data/tmp'):
            (stage/item).mkdir(exist_ok=True)
            (stage/item).chmod(0o755)
        shutil.chown(stage/'.data/tmp',user='sandbox-harness')
        (stage/'.data/tmp').chmod(0o700)
        stage.chmod(0o755)
        child=subprocess.run(['runuser','-u','sandbox-harness','--','env','-i',
                'PATH=/usr/bin:/bin','PYTHONPATH='+release['pythonpath'],
                'HOME='+str(stage/'.data/tmp'),'TMPDIR='+str(stage/'.data/tmp'),
                release['python'],'-B',str(stage/'tests/run_reference_release_probe.py'),
                '--child-release',json.dumps(release)],cwd=stage)
        return child.returncode


def main(report,release):
    require(os.geteuid()==pwd.getpwnam('sandbox-harness').pw_uid,'service_account_required')
    pg=Path(subprocess.check_output(['pg_config','--bindir'],text=True).strip())
    with tempfile.TemporaryDirectory(dir=ROOT/'.data/tmp',prefix='rd-') as tmp:
        work=Path(tmp)
        report['digest']=release['digest']
        flag=work/'switch'
        flag.write_text('on')
        env=dict(PATH=os.environ['PATH'],TMPDIR=tmp,HOME=tmp,PYTHONDONTWRITEBYTECODE='1',
                 PYTHONPATH=release['pythonpath'],SANDBOX_HARNESS_REFERENCE_ENABLED='true',
                 SANDBOX_HARNESS_REFERENCE_SWITCH_FILE=str(flag),SANDBOX_HARNESS_REFERENCE_OWNERS='test')
        def database(name,*args):
            subprocess.run([pg/name,*args],env=env,cwd=work,stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,timeout=25,check=True)
        report['stage']='private_database'
        database('initdb','-D','pg','-U','postgres','--auth-local=trust','--auth-host=reject','--no-sync',
                 '--encoding=UTF8','--locale=C')
        database('pg_ctl','-D','pg','-l','pg.log','-o',"-c listen_addresses='' -k .",'-w','start')
        try:
            redis=subprocess.Popen(['redis-server','--port','0','--unixsocket',str(work/'redis.sock'),
                '--save','','--appendonly','no'],env=env,cwd=tmp,stdout=subprocess.DEVNULL)
            try:
                asyncio.run(check_roles(work/'pg',release,env,work,report))
            finally:
                redis.terminate()
                redis.wait(10)
        finally:
            database('pg_ctl','-D','pg','-m','fast','-w','stop')
    report.update(stage='complete',passed=True,cleanup=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    choice=parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--environment',type=Path)
    choice.add_argument('--child-release',type=json.loads)
    args=parser.parse_args()
    result={'stage':'freeze','passed':False}
    try:
        if args.environment:
            raise SystemExit(stage_as_operator(args.environment))
        main(result,args.child_release)
    except Exception as exc:
        import traceback
        result.update(error=type(exc).__name__,lines=[(Path(x.filename).name,x.lineno)
                 for x in traceback.extract_tb(exc.__traceback__)[-6:]])
        if type(exc) in (ValueError,AssertionError) and str(exc).isidentifier():
            result['code']=str(exc)
    print(json.dumps(result),flush=True)
    raise SystemExit(not result['passed'])
