import importlib.util
import os
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]


def load():
    spec=importlib.util.spec_from_file_location('reference_config',ROOT/'deploy/ali/reference_config.py')
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def put(root,name,text):
    p=root/name
    p.write_text(text)
    p.chmod(0o600)
    return p


def test_reference_deployment_is_absent_until_opted_in(tmp_path):
    cfg=load()
    assert not cfg.enabled(tmp_path)
    f=put(tmp_path,'common.env','SANDBOX_HARNESS_REFERENCE_ENABLED=false\n')
    assert not cfg.enabled(tmp_path)
    f.write_text('SANDBOX_HARNESS_REFERENCE_ENABLED=true\n')
    assert cfg.enabled(tmp_path)
    f.chmod(0o644)
    with pytest.raises(ValueError):cfg.enabled(tmp_path)


def test_reference_credential_scopes(tmp_path):
    cfg=load()
    put(tmp_path,'common.env',cfg.PREFIX+'ENABLED=true\n'+cfg.PREFIX+'SEARCH_LIMIT=1\n'+cfg.PREFIX+'SEARCH_BACKENDS=web,bilibili\n')
    for name,key in [('api','API_KEY'),('gateway','GATEWAY_KEY'),('job-worker','WORKER_KEY')]:
        put(tmp_path,name+'.env',f'SANDBOX_HARNESS_REFERENCE_{key}=example-value\n')
    put(tmp_path,'sync.env','SANDBOX_HARNESS_REFERENCE_IMPORT_DATABASE_URL=example-value\n'
        'SANDBOX_HARNESS_REFERENCE_OBJECT_ROOT=/example\n')
    put(tmp_path,'service.env',''.join('SANDBOX_HARNESS_REFERENCE_'+k+'=example-value\n'
        for k in ('DATABASE_URL','OBJECT_ROOT','NONCE_REDIS_URL','API_KEY','WORKER_KEY','GATEWAY_KEY')))
    for field in cfg.MOUNTS:
        put(tmp_path,field,'example-value')
    for unit,role in [('api-0','api'),('api-1','api'),('sandbox-gateway-aliyun-1','gateway'),
                      ('job-worker-1','job-worker'),('job-worker','job-worker'),
                      ('reference-sync','sync'),('reference-service','service')]:
        args=cfg.arguments(tmp_path,unit)
        assert len([v for v in args if 'EnvironmentFile=' in v])==2
        assert any(v.endswith('/'+role+'.env') for v in args)
        assert sum('LoadCredential=' in v for v in args)==(4 if role=='service' else 0)
        assert all('example-value' not in v for v in args)
    assert len(cfg.arguments(tmp_path,'platform-worker-1'))==1
    assert cfg.arguments(tmp_path,'task-client')==[]
    bad=put(tmp_path,'api.env','SANDBOX_HARNESS_REFERENCE_WORKER_KEY=bad\n')
    with pytest.raises(ValueError):cfg.arguments(tmp_path,'api-0')
    bad.unlink()
    bad.symlink_to(tmp_path/'gateway.env')
    with pytest.raises(ValueError):cfg.arguments(tmp_path,'api-0')


def test_validate_activation_checks_complete_set_and_separate_roles(tmp_path):
    import json
    cfg=load()
    from run_real_reference import NAMES
    assert not cfg.check_activation(tmp_path)
    common=''.join('SANDBOX_HARNESS_REFERENCE_'+k+'='+v+'\n' for k,v in {
        'ENABLED':'true','OWNERS':'account-a','PORT':'24831','SWITCH_FILE':str(tmp_path/'flag'),
        'SEARCH_LIMIT':'1','SEARCH_BACKENDS':'web,bilibili','CODE_DIGEST':'a'*64,'CONTENT_DIGEST':'b'*64,
        'SKILL_DIGESTS':"'"+json.dumps({name:'c'*64 for name in NAMES})+"'"}.items())
    put(tmp_path,'common.env',common)
    server={}
    for n,(role,key) in enumerate([('api','API_KEY'),('gateway','GATEWAY_KEY'),('job-worker','WORKER_KEY')]):
        server[key]=str(n)*40
        put(tmp_path,role+'.env',cfg.PREFIX+key+'='+server[key]+'\n')
    db='postgresql://sandbox_harness_ali_reference{}@127.0.0.1:28433/sandbox_harness_ali_reference'
    server.update(OBJECT_ROOT=str(tmp_path/'objects'),DATABASE_URL=db.format(''),
                  NONCE_REDIS_URL='redis://127.0.0.1:6379/1')
    put(tmp_path,'service.env',''.join(cfg.PREFIX+k+'='+v+'\n' for k,v in server.items()))
    sync=cfg.PREFIX+'IMPORT_DATABASE_URL='+db.format('_import')+'\n'+cfg.PREFIX+'OBJECT_ROOT='+server['OBJECT_ROOT']+'\n'
    put(tmp_path,'sync.env',sync)
    with pytest.raises(ValueError,match='reference_search_binding_incomplete'):
        cfg.check_activation(tmp_path)
    for key in cfg.MOUNTS:
        put(tmp_path,key,'scope-test')
    assert cfg.check_activation(tmp_path)
    for requested,expected in [('web',cfg.MOUNTS[:1]),('bilibili',cfg.MOUNTS[1:])]:
        put(tmp_path,'common.env',common.replace('web,bilibili',requested))
        for key in cfg.MOUNTS:
            if key not in expected:(tmp_path/key).unlink()
        assert cfg.check_activation(tmp_path)
        for key in cfg.MOUNTS:
            put(tmp_path,key,'scope-test')
        selected=cfg.arguments(tmp_path,'reference-service')
        assert [v.rsplit('/',1)[-1] for v in selected if 'LoadCredential=' in v]==list(expected)
    put(tmp_path,'common.env',common.replace('SEARCH_BACKENDS=web,bilibili','SEARCH_BACKENDS='))
    with pytest.raises(ValueError):cfg.check_activation(tmp_path)
    put(tmp_path,'common.env',common)
    put(tmp_path,'sync.env',sync.replace('_import@','@'))
    with pytest.raises(ValueError,match='reference_database_scope'):
        cfg.check_activation(tmp_path)
    put(tmp_path,'sync.env',sync)
    put(tmp_path,'api.env',cfg.PREFIX+'API_KEY='+'x'*40+'\n')
    with pytest.raises(ValueError,match='reference_caller_mismatch'):
        cfg.check_activation(tmp_path)


def test_service_allows_configured_concurrency_without_other_callers(tmp_path):
    cfg=load()
    put(tmp_path,'common.env',cfg.PREFIX+'ENABLED=true\n')
    service=''.join(cfg.PREFIX+k+'=test\n' for k in cfg.FIELDS['service'])
    put(tmp_path,'service.env',service+cfg.PREFIX+'SOURCE_CONCURRENCY=2\n')
    assert len(cfg.arguments(tmp_path,'reference-service'))==2
    put(tmp_path,'api.env',cfg.PREFIX+'API_KEY=test\n'+cfg.PREFIX+'SOURCE_CONCURRENCY=2\n')
    with pytest.raises(ValueError):cfg.arguments(tmp_path,'api-1')


@pytest.mark.asyncio
async def test_disabled_periodic_receiver_never_scans_or_connects(tmp_path,monkeypatch):
    from sandbox_harness.services.reference_service import sync
    for field in ('IMPORT_DATABASE_URL','OBJECT_ROOT','SWITCH_FILE'):
        monkeypatch.delenv('SANDBOX_HARNESS_REFERENCE_'+field,raising=False)
    monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_ENABLED','true')
    def forbidden(*args,**kwargs):
        pytest.fail('disabled_receiver_called')
    monkeypatch.setattr(sync.asyncpg,'connect',forbidden)
    monkeypatch.setattr(sync,'deliveries',forbidden)
    assert await sync.execute('receive',tmp_path/'missing')=={'disabled':True,'activated':0}
