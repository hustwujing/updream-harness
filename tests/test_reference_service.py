import hashlib
import json
import os
import time
from unittest.mock import AsyncMock
import uuid

import pytest
from fastapi.testclient import TestClient
from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
from sandbox_harness.common.security.internal_task_signing import sign_internal_task_request
from sandbox_harness.services.reference_service.main import create_app
from sandbox_harness.services.reference_service.repository import Catalog, migrate

ROUTE = '/internal/v1/catalog/search'


def signed(client,body,key,route=ROUTE):
    stamp=str(int(time.time()))
    nonce=uuid.uuid4().hex
    digest=hashlib.sha256(body).hexdigest()
    sign=sign_internal_task_request(key,appid=client,timestamp=stamp,nonce=nonce,method='POST',
        path=route.encode(),query=b'',content_type='application/json',body_sha256=digest)
    return dict(appid=client,timestamp=stamp,nonce=nonce,sign=sign,
                **{'content-sha256':digest,'content-type':'application/json'})


def test_service_off_then_live_switch(tmp_path):
    path=tmp_path/'enabled'
    switch=ReferenceSwitch(reference_enabled=True,reference_switch_file=path,reference_owners='owner')
    catalog=AsyncMock()
    catalog.search.return_value={'snapshot_id':'a'*64,'items':[],'next_cursor':None}
    key=uuid.uuid4().hex
    body=json.dumps({'owner_id':'owner','thread_id':'1'*32,'query':'角色'}).encode()
    headers=signed('api',body,key)
    nonces=AsyncMock()
    with TestClient(create_app(switch,catalog,{'api':key},nonces=nonces)) as http:
        assert http.get('/health').status_code==200
        assert http.post(ROUTE,content=body,headers=headers).status_code==503
        catalog.search.assert_not_awaited()
        nonces.claim_internal_task_nonce.assert_not_awaited()
        path.write_text('on')
        assert http.post(ROUTE,content=body+b' ',headers=headers).status_code==401
        assert http.post(ROUTE,content=body).status_code==401
        assert http.post(ROUTE,content=body,headers=signed('worker',body,key)).status_code==401
        assert http.post(ROUTE,content=body,headers=headers).status_code==200
        path.write_text('off')
        assert http.post(ROUTE,content=body,headers=headers).status_code==503
        catalog.search.assert_awaited_once()


@pytest.mark.skipif(not os.getenv('REFERENCE_TEST_DSN'),reason='isolated PostgreSQL only')
async def test_snapshot_publication_and_replay():
    import asyncpg
    dsn=os.environ['REFERENCE_TEST_DSN']
    conn=await asyncpg.connect(dsn)
    try:
        await migrate(conn)
        await migrate(conn)
        repo=Catalog(conn)
        assert not await repo.ready()
        from functools import partial
        activate=partial(repo.activate,permit=lambda: True)
        items=[dict(source_item_id=str(i)*32,item_id=str(i)*32,version=1,kind='character',title='样例'+str(i),
                    aliases=['小白'],sha256=str(i)*64,entity_id='person'+str(i),dependencies=[],details={},previews={}) for i in (1,2)]
        assert await activate('a'*64,1,'all',items)
        assert not await activate('a'*64,1,'all',items)
        assert await repo.ready()
        q=dict(query='小白',types=['character'],limit=1,owner_id='demo',thread_id='1'*32)
        first=await repo.search(**q)
        assert len(first['items'])==1 and first['next_cursor']
        exact=dict(snapshot_id=first['snapshot_id'],item_id=first['items'][0]['item_id'],version=1)
        assert (await repo.resolve(**exact))['kind']=='character'
        with pytest.raises(ValueError):
            await repo.resolve(**{**exact,'version':2})
        second=await repo.search(**q,cursor=first['next_cursor'])
        assert second['items'][0]['item_id']!=first['items'][0]['item_id']
        with pytest.raises(ValueError):
            await repo.search(**{**q,'owner_id':'other'},cursor=first['next_cursor'])
        with pytest.raises(ValueError):
            await activate('b'*64,2,'selected',[{**items[0],'sha256':'3'*64}])
        assert await activate('c'*64,2,'selected',[{**items[0],'version':2,'sha256':'4'*64}])
        with pytest.raises(ValueError):
            await repo.search(**q,cursor=first['next_cursor'])
        with pytest.raises(ValueError):
            await repo.resolve(**exact)
        assert len((await repo.search(**{**q,'limit':20}))['items'])==2
        assert await activate('d'*64,3,'all',items[1:])
        assert len((await repo.search(**{**q,'limit':20}))['items'])==1
        with pytest.raises(ValueError):
            await activate('f'*64,1,'all',items)
        partial_team=dict(items[0],kind='squad',version=3,dependencies=['missing'])
        assert await activate('e'*64,4,'selected',[partial_team])
        team=await repo.search(**{**q,'limit':20,'types':['squad']})
        assert team['items'][0]['missing_members']==1
        style=dict(items[0],source_item_id='a'*32,item_id='b'*32,entity_id='blue',kind='style',title='蓝')
        sound=dict(style,item_id='c'*32,kind='sound',entity_id='q',title='轻敲')
        assert await activate('1'*64,5,'selected',[style,sound])
        filters=dict(query='',types=['style','sound'],owner_id='demo',thread_id='1'*32,limit=20)
        assert len((await repo.search(**filters))['items'])==2
        assert await activate('2'*64,6,'selected',[dict(sound,version=2,sha256='2'*64)])
        assert [r['kind'] for r in (await repo.search(**filters))['items']]==['sound']
        assert len((await repo.search(**q))['items'])==1
    finally:
        await conn.close()


def test_disabled_service_never_creates_pool(monkeypatch):
    from sandbox_harness.services.reference_service.main import ServiceSettings
    def forbidden(*args,**kwargs):
        raise AssertionError('unexpected pool access')
    monkeypatch.setattr('asyncpg.create_pool',forbidden)
    settings=ServiceSettings(reference_enabled=False,reference_database_url='postgresql://unreachable')
    with TestClient(create_app(settings,keys={'api':'a'*32})) as http:
        assert http.get('/health').json()['enabled'] is False
        assert http.get('/ready').status_code==503
        assert http.post(ROUTE,json={}).json()=={'code':'reference_disabled'}


@pytest.mark.skipif(not os.getenv('REFERENCE_TEST_DSN'),reason='isolated PostgreSQL only')
def test_signed_snapshot_to_catalog_then_disable(tmp_path,monkeypatch):
    import asyncio
    from reference_packages_fixture import export,material
    from sandbox_harness.services.reference_service.sync import execute
    from sandbox_harness.services.reference_service.main import ServiceSettings
    path=tmp_path/'enabled'
    dsn=os.environ['REFERENCE_TEST_DSN']
    for field,value in [('ENABLED','true'),('OWNERS','owner'),('SWITCH_FILE',str(path)),('OBJECT_ROOT',str(tmp_path/'storage')),
                        ('MIGRATION_DATABASE_URL',dsn),('IMPORT_DATABASE_URL',dsn),('DATABASE_URL',dsn)]:
        monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_'+field,value)
    archive=export(tmp_path,[('character',material()),('blueprint',material('blueprint'))])
    key=uuid.uuid4().hex
    settings=ServiceSettings()
    asyncio.run(execute('migrate',None))
    with pytest.raises(ValueError,match='reference_disabled'):
        asyncio.run(execute('publish',archive))
    path.write_text('on')
    assert asyncio.run(execute('publish',archive))['activated']
    assert not asyncio.run(execute('publish',archive))['activated']
    nonces=AsyncMock()
    nonces.claim_internal_task_nonce.side_effect=[True,False,True,True]
    with TestClient(create_app(settings,keys={'gateway':key},nonces=nonces)) as http:
        assert http.get('/ready').status_code==200
        body=json.dumps({'owner_id':'owner','thread_id':'1'*32,'query':'别名'}).encode()
        headers=signed('gateway',body,key)
        response=http.post(ROUTE,content=body,headers=headers)
        assert response.status_code==200 and response.json()['items'][0]['title']=='角色一'
        assert http.post(ROUTE,content=body,headers=headers).status_code==401
        route='/internal/v1/catalog/resolve'
        for version,status in [(1,200),(2,409)]:
            payload=json.dumps({'owner_id':'owner','thread_id':'1'*32,'version':version,
                'snapshot_id':response.json()['snapshot_id'],'item_id':response.json()['items'][0]['item_id']}).encode()
            detail=http.post(route,content=payload,headers=signed('gateway',payload,key,route))
            assert detail.status_code==status
        path.write_text('off')
        assert http.post(ROUTE,content=body,headers=signed('gateway',body,key)).status_code==503
        assert http.get('/health').json()=={'status':'ok','enabled':False}


def test_reference_nonce_backend_failure(tmp_path):
    from sandbox_harness.common.security.internal_task_nonce import InternalTaskNonceUnavailable
    path=tmp_path/'enabled'
    path.write_text('on')
    switch=ReferenceSwitch(reference_enabled=True,reference_switch_file=path,reference_owners='owner')
    catalog,nonces=AsyncMock(),AsyncMock()
    nonces.claim_internal_task_nonce.side_effect=InternalTaskNonceUnavailable()
    key=uuid.uuid4().hex
    body=json.dumps({'owner_id':'owner','thread_id':'1'*32,'query':'a'}).encode()
    with TestClient(create_app(switch,catalog,{'api':key},nonces=nonces)) as http:
        result=http.post(ROUTE,content=body,headers=signed('api',body,key))
        assert result.status_code==503
        catalog.search.assert_not_awaited()


@pytest.mark.skipif(not os.getenv('REFERENCE_TEST_REDIS'),reason='isolated Redis only')
def test_replay_rejected_across_instances(tmp_path):
    from sandbox_harness.services.reference_service.main import ServiceSettings
    flag=tmp_path/'enabled'
    flag.write_text('on')
    settings=ServiceSettings(reference_enabled=True,reference_switch_file=flag,
        reference_nonce_redis_url=os.environ['REFERENCE_TEST_REDIS'],reference_owners='owner')
    key=uuid.uuid4().hex
    body=json.dumps({'owner_id':'owner','thread_id':'1'*32,'query':'test'}).encode()
    headers=signed('api',body,key)
    catalog=AsyncMock()
    catalog.search.return_value={'snapshot_id':'a'*64,'items':[],'next_cursor':None}
    for expected in (200,401):
        with TestClient(create_app(settings,catalog,{'api':key})) as http:
            assert http.post(ROUTE,content=body,headers=headers).status_code==expected
    catalog.search.assert_awaited_once()


@pytest.mark.parametrize('source',['web','bilibili','bilibili_opus','images','bwiki','moegirl','bilibili_web','bilibili_opus_web','douyin'])
def test_unconfigured_source_is_missing_dependency_not_provider_refusal(tmp_path,source):
    from sandbox_harness.services.reference_service.main import ServiceSettings,DISCOVER
    flag=tmp_path/'enabled'
    flag.write_text('on')
    switch=ServiceSettings(reference_enabled=True,reference_switch_file=flag,reference_owners='owner',
        reference_web_key=None,reference_bili_key=None,reference_bili_source='',reference_bili_secret=None,
        reference_search_limit=1,reference_search_backends='web,bilibili',reference_object_root=None)
    key=uuid.uuid4().hex
    body=json.dumps(dict(owner_id='owner',thread_id='a'*32,query='test',source=source,job_id='b'*32,
                         request_id='c'*32,generation=1)).encode()
    with TestClient(create_app(switch,AsyncMock(),{'job-worker':key},nonces=AsyncMock())) as http:
        result=http.post(DISCOVER,content=body,headers=signed('job-worker',body,key,DISCOVER))
        assert result.json()=={'code':'reference_source_unconfigured'}
        assert result.status_code==424


def test_research_service_denies_unselected_source_before_transport(tmp_path):
    from sandbox_harness.services.reference_service.main import ServiceSettings,DISCOVER
    flag=tmp_path/'enabled'
    flag.write_text('on')
    switch=ServiceSettings(reference_enabled=True,reference_switch_file=flag,reference_owners='owner',
        reference_search_backends='web',reference_search_limit=1,reference_object_root=None)
    key=uuid.uuid4().hex
    body=json.dumps(dict(owner_id='owner',thread_id='a'*32,query='test',source='bilibili',
                 job_id='b'*32,request_id='c'*32,generation=1)).encode()
    app=create_app(switch,AsyncMock(),{'job-worker':key},nonces=AsyncMock())
    with TestClient(app) as http:
        app.state.sources.lookup=AsyncMock()
        result=http.post(DISCOVER,content=body,headers=signed('job-worker',body,key,DISCOVER))
        assert result.status_code==503 and result.json()=={'code':'reference_disabled'}
        app.state.sources.lookup.assert_not_awaited()


@pytest.mark.parametrize('phase', ['incomplete','upstream_failed','timeout','http_5xx'])
def test_only_verified_terminal_model_result_is_marked_incomplete(tmp_path,phase):
    from sandbox_harness.services.reference_service.main import ServiceSettings,DISCOVER,SourceFailure
    flag=tmp_path/'enabled'
    flag.write_text('on')
    switch=ServiceSettings(reference_enabled=True,reference_switch_file=flag,reference_owners='owner',
        reference_search_backends='web',reference_search_limit=1,reference_object_root=None)
    key=uuid.uuid4().hex
    body=json.dumps(dict(owner_id='owner',thread_id='a'*32,query='test',source='web',
                 job_id='b'*32,request_id='c'*32,generation=1)).encode()
    app=create_app(switch,AsyncMock(),{'job-worker':key},nonces=AsyncMock())
    with TestClient(app) as http:
        app.state.sources.lookup=AsyncMock(side_effect=SourceFailure('reference_invalid_response',phase=phase))
        result=http.post(DISCOVER,content=body,headers=signed('job-worker',body,key,DISCOVER))
        assert result.status_code==502
        assert result.headers.get('X-Reference-Outcome')==(phase if phase in ('incomplete','upstream_failed') else None)


def test_compact_catalog_terms_keep_originals_and_distinctive_symbols():
    from sandbox_harness.services.reference_service.repository import terms

    indexed=terms('大 学 生 能 飞 🚀', ['夜 · 航', 'Ａ－Ｂ', 'C++'])
    assert indexed['大 学 生 能 飞 🚀']==100 and indexed['大学生能飞']==95
    assert indexed['夜航']==indexed['ab']==75
    assert indexed['生能']==2 and indexed['c++']==80 and indexed['c']==1


@pytest.mark.skipif(not os.getenv('REFERENCE_TEST_DSN'),reason='isolated PostgreSQL only')
async def test_compact_lookup_reindex_pagination_and_partial_alias():
    import asyncpg
    db=await asyncpg.connect(os.environ['REFERENCE_TEST_DSN'])
    try:
        await db.execute('CREATE SCHEMA search_fixture; SET search_path=search_fixture')
        await migrate(db)
        repo=Catalog(db)
        items=[dict(source_item_id=str(i)*32,item_id=str(i)*32,version=1,kind='blueprint',
                    title=title,aliases=['A · B','夜 航 别 名'],sha256=str(i)*64,
                    entity_id='b'+str(i),dependencies=[],details={},previews={})
               for i,title in enumerate(('大 学 生 能 飞 🚀','大学生能飞','夜航日记'),1)]
        await repo.activate('b'*64,1,'all',items,permit=lambda:True)
        async def find(text,**kw):
            return await repo.search(query=text,types=['blueprint'],limit=1,owner_id='qa',thread_id='test',**kw)
        first=await find('大学生能飞')
        assert first['items'][0]['title']=='大学生能飞'
        assert (await find('大学生能飞',cursor=first['next_cursor']))['items'][0]['title']==items[0]['title']
        assert (await find('大 学 生 能 飞 🚀'))['items'][0]['title']==items[0]['title']
        assert (await find('夜航别名'))['items'][0]['score']>=75
        assert (await find('ＡＢ'))['items'][0]['score']>=75
        assert (await find('生能'))['items']
        assert not (await find('不存在'))['items']
        assert (await find(''))['items'][0]['score']==0
        assert (await find('🚀'))['items']
        await db.execute("DELETE FROM reference_terms WHERE weight IN (95,75) OR term='生能'")
        assert not (await find('夜航别名'))['items'][0]['score']>=75
        with pytest.raises(ValueError,match='reference_disabled'):
            await repo.index_names(permit=lambda:False)
        assert await repo.index_names(permit=lambda:True)>0
        assert await repo.index_names(permit=lambda:True)==0
        assert (await find('夜航别名'))['items'][0]['score']>=75
        await repo.revoke(items[0]['item_id'],1)
        assert not (await find('🚀'))['items']
    finally:
        await db.close()
