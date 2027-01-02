"""Run six isolated transient units with disposable identities, without network requests."""
import argparse
import subprocess
import tempfile
import uuid
import json
from run_reference_release_probe import freeze,ROOT
from run_real_reference import NAMES
from pathlib import Path
from deploy.ali import reference_config as cfg
def put(root,name,content):
 p=root/name;p.write_text(content);p.chmod(0o600)
def write_env(root,role,fields):
 put(root,role+'.env',''.join(cfg.PREFIX+k+'='+v+'\n' for k,v in fields.items()))
def exercise(environment):
 with tempfile.TemporaryDirectory(dir=ROOT/'.data',prefix='check-env-') as temp:
  return test_units(environment,Path(temp))


def test_units(environment,stage):
 release=freeze(stage,environment)
 stage.chmod(0o755)
 root=stage/'config'
 root.mkdir(mode=0o700)
 write_env(root,'common',{'ENABLED':'true','OWNERS':'test','PORT':'24831','SWITCH_FILE':'/missing',
    'SEARCH_LIMIT':'2','SEARCH_BACKENDS':'web,bilibili','CODE_DIGEST':'a'*64,'CONTENT_DIGEST':'b'*64,
    'SKILL_DIGESTS':"'"+json.dumps({n:'c'*64 for n in NAMES})+"'"})
 fields={}
 for role,key in [('api','API_KEY'),('job-worker','WORKER_KEY'),('gateway','GATEWAY_KEY')]:
  fields[key]=uuid.uuid4().hex;write_env(root,role,{key:fields[key]})
 dsn='postgresql://sandbox_harness_ali_reference{}@127.0.0.1:28433/sandbox_harness_ali_reference'
 write_env(root,'sync',{'IMPORT_DATABASE_URL':dsn.format('_import'),'OBJECT_ROOT':'/missing'})
 write_env(root,'service',{**fields,'DATABASE_URL':dsn.format(''),'NONCE_REDIS_URL':'redis://127.0.0.1:6379/1','OBJECT_ROOT':'/missing'})
 for n in cfg.MOUNTS:put(root,n,uuid.uuid4().hex)
 assert cfg.check_activation(root)
 check="""import os,sys,json
from pathlib import Path
prefix='SANDBOX_HARNESS_REFERENCE_'
assert sorted(k[len(prefix):] for k in os.environ if k.startswith(prefix))==json.loads(sys.argv[1])
assert len(json.loads(os.environ[prefix+'SKILL_DIGESTS']))==7
folder=os.environ.get('CREDENTIALS_DIRECTORY')
if sys.argv[2]=='service':
 assert folder and len(list(Path(folder).iterdir()))==4
 from sandbox_harness.services.reference_service.main import service_settings
 cfg=service_settings()
 assert cfg.complete() and cfg.reference_web_key and cfg.reference_bili_key
 assert cfg.reference_bili_secret and cfg.reference_bili_source
else:assert not folder
"""
 for unit in ['api-0','sandbox-gateway-aliyun','platform-worker','job-worker','reference-sync','reference-service']:
  role=cfg.ROLES[unit]
  v=subprocess.run(['systemd-run','--quiet','--wait','--pipe','--collect','--uid=sandbox-harness',
    '--unit=vela-test-'+uuid.uuid4().hex[:12],*cfg.arguments(root,unit),
    '--property=Environment=PYTHONPATH='+release['pythonpath'],release['python'],'-B','-c',check,json.dumps(sorted(cfg.FIELDS['common']|cfg.FIELDS[role])),role],
    capture_output=True,timeout=18)
  print(unit,v.returncode)
  if v.returncode:
   raise RuntimeError('reference_unit_probe_failed')


if __name__=='__main__':
 parser=argparse.ArgumentParser()
 parser.add_argument('--environment',type=Path,required=True)
 exercise(parser.parse_args().environment)
