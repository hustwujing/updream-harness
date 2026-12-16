import httpx
import pytest
from sandbox_harness.common.models.model_health import (classify_response, reduce_health)
from sandbox_harness.common.catalog.catalog import (HarnessCatalog)
from sandbox_harness.common.configuration.config import (Settings)
from sandbox_harness.common.catalog.model_discovery import (ModelDiscovery)
from sandbox_harness.common.contracts.domain import (Harness)


def observation(status, error=None, index=0):
    return {'status':status,'available':status!='unavailable','error_code':error,'latency_ms':12,'checked_at':f'check-{index}'}


async def test_credential_rotation_invalidates_denial_and_immediately_reprobes(tmp_path,monkeypatch):
    import json
    monkeypatch.setenv('SANDBOX_HARNESS_UPSTREAM_CODEX_KEY','old-test-credential')
    posts=[];status=401
    def handle(request):
        if request.method=='GET':return httpx.Response(200,json={'data':[{'id':'gpt-6'}]})
        posts.append(request.headers.get('authorization'))
        return httpx.Response(status,json={'error':{'message':'denied'}})
    settings=Settings(data_root=tmp_path,upstream_codex='https://upstream.test/v1',
        upstream_claude='',upstream_deepseek='')
    first=ModelDiscovery(settings,HarnessCatalog(),httpx.MockTransport(handle))
    await first.refresh()
    assert not first.catalog.is_available('codex','gpt-6')
    monkeypatch.setenv('SANDBOX_HARNESS_UPSTREAM_CODEX_KEY','new-test-credential');status=503
    second=ModelDiscovery(settings,HarnessCatalog(),httpx.MockTransport(handle))
    assert second.load_snapshot()
    state=second.catalog.availability[(Harness.CODEX,'gpt-6')]
    assert state['status']=='unknown' and state['blocking_reason'] is None
    before=len(posts);await second.refresh()
    assert len(posts)>before and posts[-1]=='Bearer new-test-credential'
    state=second.catalog.availability[(Harness.CODEX,'gpt-6')]
    assert state['available'] and state['blocking_reason'] is None
    assert state['error_code']=='http_503'
    public=json.dumps(second.catalog.public())
    assert 'route_contexts' not in public and 'new-test-credential' not in public
    assert second.routes.health_context('codex','gpt-6') not in public
    assert 'new-test-credential' not in second.snapshot.read_text()


async def test_base_url_change_invalidates_health_but_same_context_keeps_backoff(tmp_path,monkeypatch):
    monkeypatch.setenv('SANDBOX_HARNESS_UPSTREAM_CODEX_KEY','route-test-credential')
    posts=[]
    def handle(request):
        if request.method=='GET':return httpx.Response(200,json={'data':[{'id':'gpt-6'}]})
        posts.append(request.url.path)
        return httpx.Response(401,json={'error':{'message':'denied'}})
    settings=Settings(data_root=tmp_path,upstream_codex='https://upstream.test',upstream_claude='',upstream_deepseek='')
    first=ModelDiscovery(settings,HarnessCatalog(),httpx.MockTransport(handle));await first.refresh()
    same=ModelDiscovery(settings,HarnessCatalog(),httpx.MockTransport(handle));assert same.load_snapshot()
    assert not same.catalog.is_available('codex','gpt-6')
    before=len(posts);await same.refresh();assert len(posts)==before
    changed=ModelDiscovery(settings.model_copy(update={'upstream_codex':'https://upstream.test/v1'}),
        HarnessCatalog(),httpx.MockTransport(handle))
    assert changed.load_snapshot()
    assert changed.catalog.availability[(Harness.CODEX,'gpt-6')]['status']=='unknown'
    await changed.refresh();assert posts[-1]=='/v1/responses'


def test_transient_failures_and_recovery_require_consecutive_observations():
    state=reduce_health({},observation('available'))
    for i in range(2):
        state=reduce_health(state,observation('busy','timeout',i))
        assert state['status']=='available' and state['available']
    state=reduce_health(state,observation('busy','http_503',3))
    assert state['status']=='busy' and state['available']
    state=reduce_health(state,observation('available',index=4))
    assert state['status']=='busy'
    state=reduce_health(state,observation('busy','http_429',5))
    state=reduce_health(state,observation('available',index=6))
    assert state['status']=='busy'
    state=reduce_health(state,observation('available',index=7))
    assert state['status']=='available'


def test_origin_claude_choice_stays_hidden_after_discovery_without_removing_ordinary_model():
    catalog=HarnessCatalog()
    catalog.replace_models({Harness.CLAUDE:['claude-4.6-sonnet','origin/claude-opus-5-5','claude-opus-5-5']})
    option=next(row for row in catalog.public() if row['id']=='claude')
    assert 'origin/claude-opus-5-5' not in {row['id'] for row in option['models']}
    assert 'claude-opus-5-5' in {row['id'] for row in option['models']}
    assert catalog.resolve('claude','origin/claude-opus-5-5','standard').model=='origin/claude-opus-5-5'


def test_hard_rejection_is_not_cleared_by_timeout_or_single_success():
    state=reduce_health({},observation('unavailable','model_route_missing'))
    assert not state['available']
    state=reduce_health(state,observation('busy','timeout'))
    assert not state['available'] and state['blocking_reason']=='model_route_missing'
    state=reduce_health(state,observation('available'))
    assert not state['available']
    state=reduce_health(state,observation('available'))
    assert state['available'] and state['blocking_reason'] is None


@pytest.mark.parametrize('status,body,outcome,reason',[
    (503,{'error':{'message':'overloaded'}},'busy','http_503'),
    (429,{'error':{'message':'rate limited'}},'busy','http_429'),
    (400,{'error':{'code':'invalid_request_error','message':'max_output_tokens too small'}},'busy','http_400'),
    (400,{'error':{'code':'model_protocol_not_supported',
        'message':'model does not support messages'}},'unavailable','model_route_missing'),
    (400,{'error':{'code':'model_not_found'}},'unavailable','model_not_supported'),
    (404,{'error':{'code':'model_not_found','message':'unknown model'}},'unavailable','model_not_supported'),
    (404,{'error':{'type':'not_found_error','message':'model does not exist'}},'unavailable','model_not_supported'),
    (500,{'error':{'message':'no cluster found for model: deepseek-r1'}},'unavailable','model_route_missing'),
    (500,{'error':{'message':'internal error'}},'busy','http_500'),
    (401,{'error':{'message':'invalid key'}},'unavailable','access_denied'),
    (404,{},'unavailable','model_route_missing'),
    (405,None,'unavailable','model_route_missing'),
    (400,{'error':{'message':'unsupported endpoint route'}},'unavailable','model_route_missing'),
    (200,{'error':{'type':'overloaded_error'}},'busy','invalid_probe_response'),
])
def test_classifier_uses_reason_instead_of_treating_every_error_as_unsupported(status,body,outcome,reason):
    assert classify_response(httpx.Response(status,json=body))==(outcome,reason)


async def test_probe_streaks_survive_restart_and_busy_model_remains_selectable(tmp_path):
    status=503
    def handle(request):
        if request.method=='GET':return httpx.Response(200,json={'data':[{'id':'gpt-5.6'}]})
        return httpx.Response(status,json={'ok':status==200})
    settings=Settings(data_root=tmp_path,upstream_codex='https://upstream',upstream_claude='',upstream_deepseek='')
    catalog=HarnessCatalog();discovery=ModelDiscovery(settings,catalog,httpx.MockTransport(handle))
    await discovery.refresh();await discovery.refresh()
    restored=HarnessCatalog();next_discovery=ModelDiscovery(settings,restored,httpx.MockTransport(handle))
    assert next_discovery.load_snapshot()
    await next_discovery.refresh()
    assert restored.availability[(Harness.CODEX,'gpt-5.6')]['status']=='busy'
    assert restored.resolve('codex','gpt-5.6','standard').model=='gpt-5.6'
    status=200
    await next_discovery.refresh()
    assert restored.availability[(Harness.CODEX,'gpt-5.6')]['status']=='busy'
    await next_discovery.refresh()
    assert restored.availability[(Harness.CODEX,'gpt-5.6')]['status']=='available'


async def test_confirmed_unsupported_model_is_rejected_at_submission(tmp_path):
    def handle(request):
        if request.method=='GET':return httpx.Response(200,json={'data':[{'id':'gpt-5.6'}]})
        return httpx.Response(400,json={'error':{'code':'model_not_found'}})
    settings=Settings(data_root=tmp_path,upstream_codex='https://upstream',upstream_claude='',upstream_deepseek='')
    catalog=HarnessCatalog();discovery=ModelDiscovery(settings,catalog,httpx.MockTransport(handle))
    await discovery.refresh()
    with pytest.raises(ValueError,match='not supported'):
        catalog.resolve('codex','gpt-5.6','standard')


async def test_confirmed_unavailable_model_uses_configured_probe_backoff(tmp_path):
    posts={'deepseek-r1':0}
    def handle(request):
        if request.method=='GET':
            return httpx.Response(200,json={'data':[{'id':'deepseek-r1'}]})
        model=__import__('json').loads(request.content)['model']
        if model=='deepseek-r1':
            posts[model]+=1
            return httpx.Response(400,json={'error':{
                'code':'model_protocol_not_supported',
                'message':'model supports chat completions only'}})
        return httpx.Response(200,json={'ok':True})
    settings=Settings(data_root=tmp_path,upstream_codex='',upstream_claude='',
        upstream_deepseek='https://deepseek.example/v1',
        model_probe_unavailable_retry_seconds=3600)
    catalog=HarnessCatalog();discovery=ModelDiscovery(
        settings,catalog,httpx.MockTransport(handle))
    await discovery.refresh()
    state=catalog.availability[(Harness.DEEPSEEK,'deepseek-r1')]
    assert state['status']=='unavailable' and not state['available']
    await discovery.refresh()
    assert posts['deepseek-r1']==1
    catalog.availability[(Harness.DEEPSEEK,'deepseek-r1')][
        'checked_at']='2000-01-01T00:00:00+00:00'
    await discovery.refresh()
    assert posts['deepseek-r1']==2
