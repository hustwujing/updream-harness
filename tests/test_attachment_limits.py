import pytest
from fastapi.testclient import TestClient
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.services.api.app import create_app


def test_count_config_cannot_exceed_runtime_contract():
    for count in (0,65):
        with pytest.raises(ValueError):Settings(_env_file=None,max_attachment_count=count)


def test_attachment_policy_shared_with_browser_and_rejected_before_claim(tmp_path):
    settings=Settings(_env_file=None,data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'core.db'),
        redis_url='',backend='fake',object_backend='local',model_catalog_discovery=False,max_attachment_count=18)
    with TestClient(create_app(settings)) as c:
        limits=c.get('/api/session').json()['attachment_limits']
        assert limits['count']==18 and limits['bytes']==settings.max_attachment_bytes
        assert c.get('/api/tasks/catalog').json()['attachment_limits']==limits
        thread=c.post('/api/threads',json={'harness':'codex','model':'gpt-6'}).json()
        values=[dict(name=f'file{i}.txt',size=1,object_ref='sha256:'+'b'*64,sha256='b'*64) for i in range(19)]
        for url in ('/api/threads/'+thread['id']+'/turns','/api/tasks'):
            result=c.post(url,json=dict(message='fixture',attachments=values,idempotency_key='attachment-limit'))
            assert result.status_code==422 and result.json()['detail']=='attachment_count_limit'
