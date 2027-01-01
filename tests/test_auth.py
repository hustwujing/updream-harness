import asyncio
from datetime import timedelta
from types import SimpleNamespace

from argon2 import PasswordHasher
from fastapi.testclient import TestClient
import pytest

from sandbox_harness.services.api.app import (create_app)
from sandbox_harness.common.security.auth import (AUTH_COOKIE, AccountAuth, normalize_username, token_hash)
from sandbox_harness.common.configuration.config import (Settings)
from sandbox_harness.common.catalog.catalog import (HarnessCatalog)
from sandbox_harness.common.contracts.domain import (Harness, ThreadCreate, TurnCreate, TurnState, now)
from sandbox_harness.common.contracts.job_contracts import (JobGroupCreate, JobGroupDraftCreate, JobKind, JobRequest)
from sandbox_harness.services.api.sessions import (COOKIE)
from test_support.legacy_store import (Base, OWNER_MIGRATION_TABLES, Store)


async def test_account_password_sessions_and_rotation(tmp_path):
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'auth-store.db'));await store.initialize();auth=AccountAuth(store,3600)
    try:
        password='eight888'
        account=await store.create_user(normalize_username('Test.User'),await auth.hash_password(password))
        with pytest.raises(ValueError):await auth.hash_password('short7')
        assert (await auth.authenticate('TEST.USER',password)).id==account.id
        assert await auth.authenticate('test.user','wrong password') is None
        first,first_hash=await auth.create_session(account.id);second,second_hash=await auth.create_session(account.id)
        assert (await auth.resolve(first))[0].id==account.id and (await auth.resolve(second))[0].id==account.id
        renamed=await store.update_username(account.id,'renamed.user');assert renamed.owner_id==account.owner_id
        await store.update_password(account.id,await auth.hash_password('new password for this account'),keep_token_hash=second_hash)
        assert (await auth.resolve(first))[0] is None
        assert (await auth.resolve(second))[0].id==account.id
        assert await auth.authenticate('renamed.user','new password for this account')
        await store.set_user_disabled(account.id,True);assert (await auth.resolve(second))[0] is None
    finally:await store.close()


async def test_transparent_password_rehash_preserves_existing_sessions(tmp_path):
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'rehash.db'));await store.initialize()
    auth=AccountAuth(store,3600);password='eight888'
    weak=PasswordHasher(time_cost=1,memory_cost=8192,parallelism=1).hash(password)
    try:
        account=await store.create_user('rehash.user',weak)
        first,_=await auth.create_session(account.id);second,_=await auth.create_session(account.id)
        assert (await auth.authenticate('rehash.user',password)).id==account.id
        assert (await auth.resolve(first))[0].id==account.id
        assert (await auth.resolve(second))[0].id==account.id
    finally:await store.close()


async def test_owner_migration_catalog_covers_every_owner_table_and_moves_job_draft(tmp_path):
    owner_tables={table.name for table in Base.metadata.tables.values()
        if 'owner_id' in table.c and table.name!='users'}
    assert OWNER_MIGRATION_TABLES==owner_tables
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'owner-migration.db'));await store.initialize()
    profile=HarnessCatalog().resolve('codex','gpt-5.6','standard');source='anonymous-owner'
    try:
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model='gpt-5.6',
            reasoning_level='standard',title='Migrate'),profile,source)
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message='done',
            idempotency_key='migration-origin'),profile,source)
        await store.set_turn_state(turn.id,TurnState.COMPLETED)
        request=JobRequest(local_job_id='draft',kind=JobKind.OPERATION,adapter='fixture',
            descriptor_id='fixture',descriptor_version='1',descriptor_digest='a'*64,
            idempotency_key='migration-draft-job',parameters={})
        draft,_=await store.create_job_group_draft(source,JobGroupDraftCreate(
            thread_id=thread.id,origin_turn_id=turn.id,idempotency_key='migration-draft',
            jobs=(request,),expires_at=now()+timedelta(hours=1)))
        account=await store.register_user('migrated.user','password-hash',source)
        assert await store.get_job_group_draft(draft.id,account.owner_id)
        assert await store.get_job_group_draft(draft.id,source) is None
        assert (await store.get_thread(thread.id,account.owner_id)).id==thread.id
        assert await store.get_thread(thread.id,source) is None
    finally:await store.close()


async def test_registration_rejects_active_job_pending_upload_and_live_takeover(tmp_path):
    async def scenario(name,seed):
        store=Store('sqlite+aiosqlite:///'+str(tmp_path/(name+'.db')));await store.initialize()
        profile=HarnessCatalog().resolve('codex','gpt-5.6','standard');source='owner-'+name
        try:
            thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model='gpt-5.6',
                reasoning_level='standard',title=name),profile,source)
            turn,_,_=await store.create_turn(thread.id,TurnCreate(message='done',
                idempotency_key=name+'-origin'),profile,source)
            await store.set_turn_state(turn.id,TurnState.COMPLETED)
            await seed(store,thread,turn,source)
            with pytest.raises(RuntimeError,match='active_work_prevents_registration'):
                await store.register_user(name+'.user','password-hash',source)
        finally:await store.close()
    async def active_job(store,thread,turn,source):
        request=JobRequest(local_job_id='active',kind=JobKind.OPERATION,adapter='fixture',
            descriptor_id='fixture',descriptor_version='1',descriptor_digest='a'*64,
            idempotency_key='active-job-request',parameters={})
        await store.create_job_group(source,JobGroupCreate(thread_id=thread.id,
            origin_turn_id=turn.id,idempotency_key='active-job-group',jobs=(request,)))
    async def pending_upload(store,thread,turn,source):
        await store.create_media_reference_upload(source,thread.id,SimpleNamespace(
            name='input.png',kind='image',mime='image/png',size=10,sha256='b'*64),
            object_key='pending-key',public_url='https://example.invalid/pending',
            expires_at=now()+timedelta(minutes=5))
    async def live_control(store,thread,turn,source):
        await store.begin_sandbox_control(thread.id,source,'sandbox-live',{
            'provider':'fake','sandbox_id':'sandbox-live','allocation_id':'control',
            'profile_key':'a'*63,'revision':'revision-1'},'nonce',
            now()+timedelta(minutes=5))
    await scenario('active-job',active_job)
    await scenario('pending-upload',pending_upload)
    await scenario('live-control',live_control)


async def test_registration_session_insert_failure_rolls_back_account_and_owner_migration(tmp_path):
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'register-atomic.db'));await store.initialize()
    profile=HarnessCatalog().resolve('codex','gpt-5.6','standard');source='atomic-owner'
    try:
        existing=await store.create_user('existing.user','hash')
        await store.create_auth_session('f'*64,existing.id,now()+timedelta(hours=1))
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model='gpt-5.6',
            reasoning_level='standard',title='Atomic'),profile,source)
        with pytest.raises(RuntimeError,match='username_taken'):
            await store.register_user('atomic.user','hash',source,
                session_token_hash='f'*64,session_expires_at=now()+timedelta(hours=1))
        assert await store.get_user_by_username('atomic.user') is None
        assert (await store.get_thread(thread.id,source)).id==thread.id
    finally:await store.close()


def test_wj_requires_account_while_direct_ingress_remains_anonymous(tmp_path):
    database='sqlite+aiosqlite:///'+str(tmp_path/'auth-api.db')
    async def seed():
        from sandbox_harness.common.db.accounts import AccountsRepository
        store=AccountsRepository('sqlite+aiosqlite:///'+str(tmp_path/'api-accounts.db'))
        await store.initialize()
        try:await store.create_user('wj.user',PasswordHasher(time_cost=3,memory_cost=65536,parallelism=2).hash('initial account password'))
        finally:await store.close()
    asyncio.run(seed())
    settings=Settings(data_root=tmp_path,database_url=database,redis_url='',backend='fake',object_backend='local',
        model_catalog_discovery=False,session_signing_key='account-api-session-secret')
    with TestClient(create_app(settings)) as client:
        direct=client.get('/api/session')
        assert direct.json()['authentication_required'] is False
        assert COOKIE in direct.cookies
        client.cookies.clear()
        required=client.get('/api/session',headers={'X-Updream-Ingress':'wj'})
        assert required.json()=={'attachment_limits':direct.json()['attachment_limits'],'ready':True,'ingress':'wj','authentication_required':True,'authenticated':False,'user':None}
        assert COOKIE not in required.cookies
        unknown=client.get('/api/threads',headers={'X-Updream-Ingress':'unknown'})
        assert unknown.status_code==401 and COOKIE not in unknown.cookies
        unavailable=client.post('/api/auth/register',headers={'X-Updream-Ingress':'wj'},json={
            'username':'new.wj.user','password':'new account password'})
        assert unavailable.status_code==403 and unavailable.json()['detail']=='registration_not_available'
        blocked=client.get('/api/threads',headers={'X-Updream-Ingress':'wj'})
        assert blocked.status_code==401 and blocked.json()['detail']=='authentication_required'
        failed=client.post('/api/auth/login',headers={'X-Updream-Ingress':'wj'},json={'username':'wj.user','password':'wrong'})
        assert failed.status_code==401 and AUTH_COOKIE not in failed.cookies
        login=client.post('/api/auth/login',headers={'X-Updream-Ingress':'wj'},json={'username':'WJ.USER','password':'initial account password'})
        assert login.status_code==200 and login.json()['user']['username']=='wj.user' and AUTH_COOKIE in login.cookies
        authenticated=client.get('/api/session',headers={'X-Updream-Ingress':'wj'}).json()
        assert authenticated['authenticated'] and not authenticated['authentication_required']
        thread=client.post('/api/threads',headers={'X-Updream-Ingress':'wj'},json={
            'harness':'codex','model':'gpt-5.6','reasoning_level':'standard','title':'Account thread'}).json()
        client.app.state.broker._schedule=lambda turn_id: None
        public_turn=client.post(f"/api/threads/{thread['id']}/turns",headers={'X-Updream-Ingress':'wj'},json={
            'message':'public network','idempotency_key':'wj-public-network'}).json()
        assert public_turn['network_access']=='public'
        # The same account cookie resolves to the same owner on the direct ingress.
        assert [row['id'] for row in client.get('/api/threads',headers={'X-Updream-Ingress':'direct'}).json()]==[thread['id']]
        direct_thread=client.post('/api/threads',headers={'X-Updream-Ingress':'direct'},json={
            'harness':'codex','model':'gpt-5.6','reasoning_level':'standard','title':'Direct thread'}).json()
        direct_public_turn=client.post(f"/api/threads/{direct_thread['id']}/turns",headers={'X-Updream-Ingress':'direct'},json={
            'message':'account public network','idempotency_key':'direct-account-public-network'}).json()
        assert direct_public_turn['network_access']=='public'
        changed=client.post('/api/auth/change-username',headers={'X-Updream-Ingress':'wj'},json={
            'username':'renamed.user','current_password':'initial account password'})
        assert changed.status_code==403 and changed.json()['detail']=='account_action_not_available'
        changed=client.post('/api/auth/profile',headers={'X-Updream-Ingress':'wj'},json={
            'current_password':'initial account password','new_password':'newpass8'})
        assert changed.status_code==200 and changed.json()['user']['username']=='wj.user'
        avatar=client.post('/api/auth/avatar',headers={'X-Updream-Ingress':'wj'},content=b'not allowed')
        assert avatar.status_code==403 and avatar.json()['detail']=='account_action_not_available'
        logout=client.post('/api/auth/logout',headers={'X-Updream-Ingress':'wj'});assert logout.status_code==200
        assert client.get('/api/threads',headers={'X-Updream-Ingress':'wj'}).status_code==401
        anonymous_thread=client.post('/api/threads',headers={'X-Updream-Ingress':'direct'},json={
            'harness':'codex','model':'gpt-5.6','reasoning_level':'standard','title':'Anonymous direct'}).json()
        anonymous_turn=client.post(f"/api/threads/{anonymous_thread['id']}/turns",headers={'X-Updream-Ingress':'direct'},json={
            'message':'anonymous restricted network','idempotency_key':'direct-anonymous-restricted'}).json()
        assert anonymous_turn['network_access']=='restricted'
        relogin=client.post('/api/auth/login',headers={'X-Updream-Ingress':'wj'},json={
            'username':'wj.user','password':'newpass8'})
        assert relogin.status_code==200


def test_direct_registration_migrates_anonymous_threads_and_rotates_identity(tmp_path):
    database='sqlite+aiosqlite:///'+str(tmp_path/'register.db')
    settings=Settings(data_root=tmp_path,database_url=database,redis_url='',backend='fake',object_backend='local',
        model_catalog_discovery=False,session_signing_key='register-session-secret')
    with TestClient(create_app(settings)) as client:
        session=client.get('/api/session').json();assert session['ingress']=='direct' and not session['authenticated']
        thread=client.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Anonymous work'}).json()
        for username in ('example@example.invalid', '-abc', 'a b', 'ab', 'a' * 65):
            rejected = client.post('/api/auth/register', json={
                'username': username, 'password': 'new account password'})
            assert rejected.status_code == 422 and rejected.json() == {'detail': 'invalid_username'}
            assert AUTH_COOKIE not in client.cookies
            assert [row['id'] for row in client.get('/api/threads').json()] == [thread['id']]
        registered=client.post('/api/auth/register',json={'username':'direct.user','password':'new account password'})
        assert registered.status_code==200 and registered.json()['user']['username']=='direct.user'
        repeated=client.post('/api/auth/register',json={'username':'another.user','password':'second password'})
        assert repeated.status_code==409 and repeated.json()['detail']=='already_authenticated'
        assert [row['id'] for row in client.get('/api/threads').json()]==[thread['id']]
        invalid_avatar=client.post('/api/auth/avatar',content=b'not-an-image')
        assert invalid_avatar.status_code==422 and invalid_avatar.json()['detail']=='invalid_avatar_format'
        png=b'\x89PNG\r\n\x1a\n'+b'avatar-bytes'
        avatar=client.post('/api/auth/avatar',content=png)
        assert avatar.status_code==200 and avatar.json()['user']['avatar_version']==1
        loaded=client.get('/api/auth/avatar');assert loaded.status_code==200 and loaded.content==png
        for route in ('change-username', 'profile'):
            body = {'current_password': 'new account password', 'username': 'test@example.invalid'}
            rejected = client.post('/api/auth/' + route, json=body)
            assert rejected.status_code == 422 and rejected.json() == {'detail': 'invalid_username'}
            body['current_password'] = 'wrong'
            wrong = client.post('/api/auth/' + route, json=body)
            assert wrong.status_code == 401 and wrong.json()['detail'] == 'current_password_incorrect'
        assert client.get('/api/session').json()['user']['username'] == 'direct.user'
        profile=client.post('/api/auth/profile',json={'current_password':'new account password',
            'username':'direct.renamed','new_password':'replacement password'})
        assert profile.status_code==200 and profile.json()['user']['username']=='direct.renamed'
        assert client.post('/api/auth/logout').status_code==200
        assert client.get('/api/threads').json()==[]
        login=client.post('/api/auth/login',json={'username':'direct.renamed','password':'replacement password'})
        assert login.status_code==200
        assert [row['id'] for row in client.get('/api/threads').json()]==[thread['id']]
        removed=client.delete('/api/auth/avatar');assert removed.status_code==200
        assert removed.json()['user']['avatar_version']==2 and client.get('/api/auth/avatar').status_code==404


def test_account_turn_priority_is_private_persistent_and_bounded(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "core.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        session_signing_key="priority-account-session-secret", turn_priority_levels=4)
    with TestClient(create_app(settings)) as client:
        path = "/api/auth/turn-priority"
        assert client.get(path).status_code == 401
        assert client.put(path, json={"priority": 3}).status_code == 401
        credentials = {"username": "priority.first", "password": "first account password"}
        assert client.post("/api/auth/register", json=credentials).status_code == 200
        assert client.get(path).json() == {"priority": 1, "max_priority": 4}
        for value in ({"priority": 5}, {"priority": "3"}, {"priority": 3, "owner_id": "other"}):
            assert client.put(path, json=value).status_code == 422
        response = client.put(path, json={"priority": 4}, headers={"X-Updream-Ingress": "wj"})
        assert response.json() == {"priority": 4, "max_priority": 4}
        assert client.post("/api/auth/logout").status_code == 200
        assert client.post("/api/auth/register", json={
            "username": "priority.second", "password": "second account password"}).status_code == 200
        assert client.get(path).json() == {"priority": 1, "max_priority": 4}
        assert client.post("/api/auth/logout").status_code == 200
        assert client.post("/api/auth/login", json=credentials).status_code == 200
        assert client.get(path).json() == {"priority": 4, "max_priority": 4}


def test_registration_response_loss_can_replay_same_credentials(tmp_path):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'register-replay.db'),
        redis_url='',backend='fake',object_backend='local',model_catalog_discovery=False,
        session_signing_key='register-replay-secret')
    with TestClient(create_app(settings)) as client:
        client.get('/api/session');anonymous_cookie=client.cookies.get(COOKIE)
        thread=client.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Replay'}).json()
        body={'username':'replay.user','password':'new account password'}
        first=client.post('/api/auth/register',json=body)
        assert first.status_code==200 and AUTH_COOKIE in first.cookies
        client.cookies.clear();client.cookies.set(COOKIE,anonymous_cookie)
        replay=client.post('/api/auth/register',json=body)
        assert replay.status_code==200 and replay.json()['authenticated']
        assert AUTH_COOKIE in replay.cookies
        assert [value['id'] for value in client.get('/api/threads').json()]==[thread['id']]


def test_register_with_existing_account_credentials_never_discards_current_anonymous_owner(tmp_path):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'register-existing.db'),
        redis_url='',backend='fake',object_backend='local',model_catalog_discovery=False,
        session_signing_key='register-existing-secret')
    with TestClient(create_app(settings)) as first:
        first.get('/api/session')
        assert first.post('/api/auth/register',json={
            'username':'existing.user','password':'existing password'}).status_code==200
        assert first.post('/api/auth/logout').status_code==200
    with TestClient(create_app(settings)) as anonymous:
        anonymous.get('/api/session');anonymous_cookie=anonymous.cookies.get(COOKIE)
        thread=anonymous.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Must remain anonymous'}).json()
        rejected=anonymous.post('/api/auth/register',json={
            'username':'existing.user','password':'existing password'})
        assert rejected.status_code==409 and rejected.json()['detail']=='username_taken'
        assert anonymous.cookies.get(COOKIE)==anonymous_cookie
        assert [value['id'] for value in anonymous.get('/api/threads').json()]==[thread['id']]


def test_registration_intent_is_bound_to_one_anonymous_owner(tmp_path):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'register-two-owners.db'),
        redis_url='',backend='fake',object_backend='local',model_catalog_discovery=False,
        session_signing_key='register-two-owners-secret')
    with TestClient(create_app(settings)) as first:
        first.get('/api/session')
        assert first.post('/api/auth/register',json={
            'username':'shared.user','password':'shared password'}).status_code==200
    with TestClient(create_app(settings)) as second:
        second.get('/api/session')
        thread=second.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Second owner'}).json()
        rejected=second.post('/api/auth/register',json={
            'username':'shared.user','password':'shared password'})
        assert rejected.status_code==409
        assert [value['id'] for value in second.get('/api/threads').json()]==[thread['id']]


def test_direct_registration_preserves_active_anonymous_work(tmp_path):
    database='sqlite+aiosqlite:///'+str(tmp_path/'register-active.db')
    settings=Settings(data_root=tmp_path,database_url=database,redis_url='',backend='fake',object_backend='local',
        model_catalog_discovery=False,session_signing_key='register-active-secret')
    with TestClient(create_app(settings)) as client:
        client.get('/api/session')
        thread=client.post('/api/threads',json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Active anonymous work'}).json()
        client.app.state.broker._schedule=lambda turn_id: None
        turn=client.post(f"/api/threads/{thread['id']}/turns",json={
            'message':'still running','idempotency_key':'active-registration-turn'})
        assert turn.status_code==200
        store = client.app.state.store
        owner = client.portal.call(store.core.get_thread, thread['id']).owner_id
        async def start():
            claimed = await store.core.claim_turn(turn.json()['id'], 'worker', 60)
            await store.core.set_turn_state(claimed.id, TurnState.RUNNING, lease_owner='worker',
                                            recovery_generation=claimed.recovery_generation)
            return claimed
        claimed = client.portal.call(start)
        before = client.portal.call(store.core.lifecycle_version, owner, thread['id'])
        registered = client.post('/api/auth/register', json={
            'username':'active.user','password':'new account password'})
        assert registered.status_code == 200
        assert client.portal.call(store.core.lifecycle_version, owner, thread['id']) == before
        assert client.get('/api/turns/' + claimed.id).json()['state'] == 'RUNNING'
        assert client.portal.call(store.core.renew_turn_lease, claimed.id, 'worker', claimed.recovery_generation, 60)
        client.portal.call(store.core.update_runtime_sequence, claimed.id, 1, 'worker', claimed.recovery_generation)
        assert client.portal.call(store.core.get_thread, thread['id']).owner_id == owner
        assert not client.portal.call(store.accounts.guest_owner_available, owner)


def test_initialize_does_not_migrate_missing_avatar_fields(tmp_path):
    import sqlite3
    database=tmp_path/'avatar-migration.db';url='sqlite+aiosqlite:///'+str(database)
    async def seed():
        store=Store(url);await store.initialize();await store.close()
    asyncio.run(seed())
    with sqlite3.connect(database) as connection:
        for column in ('avatar_object_ref','avatar_mime','avatar_version'):
            connection.execute(f'ALTER TABLE users DROP COLUMN {column}')
    async def reopen():
        store=Store(url);await store.initialize()
        await store.close()
    asyncio.run(reopen())
    with sqlite3.connect(database) as connection:
        columns={row[1] for row in connection.execute('PRAGMA table_info(users)')}
    assert not {'avatar_object_ref','avatar_mime','avatar_version'} & columns


def test_login_rate_limit_is_scoped_to_source_and_username(tmp_path):
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'rate.db'),redis_url='',
        backend='fake',object_backend='local',model_catalog_discovery=False,session_signing_key='rate-limit-secret')
    with TestClient(create_app(settings)) as client:
        for _ in range(5):
            assert client.post('/api/auth/login',headers={'X-Updream-Ingress':'wj','X-Real-IP':'203.0.113.8'},
                json={'username':'missing.user','password':'wrong'}).status_code==401
        assert client.post('/api/auth/login',headers={'X-Updream-Ingress':'wj','X-Real-IP':'203.0.113.8'},
            json={'username':'ｍｉｓｓｉｎｇ．ｕｓｅｒ','password':'wrong'}).status_code==429
        assert client.post('/api/auth/login',headers={'X-Updream-Ingress':'wj','X-Real-IP':'203.0.113.8'},
            json={'username':'missing.user','password':'wrong'}).status_code==429
        assert client.post('/api/auth/login',headers={'X-Updream-Ingress':'wj','X-Real-IP':'203.0.113.9'},
            json={'username':'missing.user','password':'wrong'}).status_code==401


def test_account_field_errors_are_actionable_and_never_echo_credentials(tmp_path):
    settings = Settings(data_root=tmp_path, database_url='sqlite+aiosqlite:///'+str(tmp_path/'errors.db'),
        redis_url='', backend='fake', object_backend='local', model_catalog_discovery=False,
        session_signing_key='account-errors-session-secret')
    with TestClient(create_app(settings)) as client:
        def expect_error(route, body, code, status=422):
            response = client.post('/api/auth/' + route, json=body)
            assert response.status_code == status and response.json() == {'detail': code}
            assert response.headers.get('x-request-id')

        for password in ('', '1234567', '字' * 257):
            expect_error('register', dict(username='abc', password=password), 'invalid_password')
        expect_error('register', dict(username='abc'), 'invalid_password')
        expect_error('login', dict(username='abc', password='x' * 257), 'invalid_login_password')
        expect_error('login', dict(username='abc', password='x'), 'invalid_credentials', 401)
        expect_error('login', dict(username='example@example.invalid', password='x'), 'invalid_credentials', 401)
        expect_error('register', dict(username='abc', password='a' * 8, extra='secret'), 'invalid_account_request')
        malformed = client.post('/api/auth/register', content=b'{"password":"placeholder"',
            headers={'content-type': 'application/json'})
        assert malformed.json() == {'detail': 'invalid_account_request'}
        assert client.post('/api/auth/register', json=dict(username='abc', password='字' * 8)).status_code == 200
        expect_error('profile', dict(current_password='字' * 8), 'profile_change_required')
        for route in ('profile', 'change-password'):
            for password in ('short', 'a' * 257):
                expect_error(route, dict(current_password='字' * 8, new_password=password), 'invalid_password')
            expect_error(route, dict(current_password='', new_password='a' * 8), 'invalid_current_password')
            expect_error(route, dict(current_password='wrong', new_password='a' * 8), 'current_password_incorrect', 401)
        assert client.post('/api/auth/change-password', json=dict(
            current_password='字' * 8, new_password='😃' * 256)).status_code == 200
        # Unrelated endpoints retain FastAPI's validation contract.
        invalid = client.post('/api/threads', json={'harness':'not-supported'})
        assert invalid.status_code == 422 and isinstance(invalid.json()['detail'], list)


async def test_expired_session_cannot_recover_account_identity(tmp_path):
    from sandbox_harness.common.db.models import AuthSessionRow
    store=Store('sqlite+aiosqlite:///'+str(tmp_path/'expiry.db'))
    await store.initialize()
    try:
        auth=AccountAuth(store,3600)
        account=await store.create_user("expiry.user",await auth.hash_password("example888"))
        token,digest=await auth.create_session(account.id)
        assert (await auth.resolve(token))[0].id==account.id
        async with store.connections.begin() as db:
            row=await db.get(AuthSessionRow,digest)
            row.expires_at=now()-timedelta(seconds=10)
        assert (await auth.resolve(token))[0] is None
    finally:
        await store.close()


def test_vela_session_migration_preserves_owner_and_login_without_root_cookie(tmp_path):
    from sandbox_harness.services.api.sessions import Sessions
    app=create_app(Settings(data_root=tmp_path,database_url="sqlite+aiosqlite:///"+str(tmp_path/"vela.db"),
        backend="fake",redis_url="",object_backend="local",model_catalog_discovery=False))
    old="/sandbox-harness-platform-parallel-ali"
    new="/vela"
    with TestClient(app) as client:
        def send(route,method="GET",path="/api/session",**kwargs):
            return client.request(method,path,headers={"x-forwarded-prefix":route},follow_redirects=False,**kwargs)
        assert send(new).headers["location"]==old+"/api/session"
        _,token,_=Sessions(app.state.settings.session_signing_key).resolve(None)
        client.cookies.set(COOKIE,token)
        migrated=send(old)
        assert migrated.status_code==200
        assert any(f"{COOKIE}={token}" in header and "Path=/vela/" in header
                   for header in migrated.headers.get_list("set-cookie"))
        client.cookies.clear()
        response=send(new,"POST","/api/auth/register",json={"username":"vela.user","password":"fixture-password"})
        assert response.status_code==200
        cookies=[cookie for cookie in client.cookies.jar if cookie.name==AUTH_COOKIE]
        assert {cookie.path for cookie in cookies}=={old+"/",new+"/"}
        assert len({cookie.value for cookie in cookies})==1
        logout=send(new,"POST","/api/auth/logout")
        assert logout.status_code==200
        assert not [cookie for cookie in client.cookies.jar if cookie.name==AUTH_COOKIE]


def test_registration_retries_legacy_refusal_while_media_batch_stays_sealed(tmp_path):
    from sandbox_harness.common.db.models import MediaBatchRow, ThreadRow
    settings = Settings(data_root=tmp_path, database_url='sqlite+aiosqlite:///'+str(tmp_path/'retry.db'),
        redis_url='', backend='fake', object_backend='local', model_catalog_discovery=False,
        session_signing_key='register-retry-secret')
    with TestClient(create_app(settings)) as client:
        client.get('/api/session')
        cookie = client.cookies.get(COOKIE)
        thread = client.post('/api/threads', json={'harness':'codex','model':'gpt-5.6',
            'reasoning_level':'standard','title':'Retry'}).json()
        store = client.app.state.store
        async def seed():
            async with store.core.connections() as db:
                owner = (await db.get(ThreadRow, thread['id'])).owner_id
            async with store.media.transaction() as db:
                db.add(MediaBatchRow(turn_id='batch', owner_id=owner, thread_id=thread['id'],
                    status='sealed', origin_finished=True, created_at=now(), updated_at=now()))
            return owner
        owner = client.portal.call(seed)
        body = {'username':'retry.user','password':'new account password'}
        def attempt():
            return client.portal.call(store.accounts.registration_attempt, owner, body['username'])
        first = attempt()
        async def legacy_attempt():
            await store.accounts.begin_registration(first, owner, body['username'], 'old-hash',
                session_token_hash='old-session', session_expires_at=now()+timedelta(hours=1),
                owner_generation=0)
            await store.drive_lifecycle(first)
        client.portal.call(legacy_attempt)
        prior = client.portal.call(store.accounts.registration_result, first, owner)
        assert prior['error_code'] == 'pending_media_batches_prevent_lifecycle'
        second = attempt()
        assert second != first
        assert client.post('/api/auth/register', json=body).status_code == 200
        assert attempt() == second
        assert client.get('/api/auth/registrations/'+second).json()['state'] == 'completed'
        assert client.portal.call(store.media.media_batch_status, 'batch', owner)['status'] == 'sealed'
        assert client.portal.call(store.accounts.registration_result, first, owner)['state'] == 'refused'
        assert [row['id'] for row in client.get('/api/threads').json()] == [thread['id']]
        client.cookies.clear()
        client.cookies.set(COOKIE, cookie)
        assert client.post('/api/auth/register', json=body).status_code == 200
