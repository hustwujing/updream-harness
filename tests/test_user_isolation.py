from fastapi.testclient import TestClient
import httpx

from sandbox_harness.services.api.app import (create_app)
from sandbox_harness.common.configuration.config import (Settings)
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.contracts.sandbox_contracts import SandboxCreateRequest
from sandbox_harness.services.api.sessions import (COOKIE, Sessions)


def test_threads_and_uploads_are_scoped_to_signed_browser_owner(tmp_path):
    secret = "isolated-browser-session-secret"
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "isolation.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        session_signing_key=secret)
    sessions = Sessions(secret)
    _, token_a, _ = sessions.resolve(None)
    _, token_b, _ = sessions.resolve(None)
    with TestClient(create_app(settings)) as client:
        client.cookies.set(COOKIE, token_a)
        response = client.post("/api/threads", json={"harness":"claude", "model":"claude-4.6-sonnet",
            "reasoning_level":"standard", "title":"private-a"})
        assert response.status_code == 200
        thread_a = response.json()
        assert client.post(f"/api/threads/{thread_a['id']}/read", json={"turn_id":"0"*32}).json()=={"read_turn_id":""}
        assert client.post(f"/api/threads/{thread_a['id']}/read", json={"turn_id":"invalid"}).status_code==422
        uploaded = client.post("/api/uploads?name=private.txt&mime=text/plain", content=b"private-a").json()

        client.cookies.set(COOKIE, token_b)
        assert client.get("/api/threads").json() == []
        assert client.get(f"/api/threads/{thread_a['id']}").status_code == 404
        assert client.post(f"/api/threads/{thread_a['id']}/read", json={"turn_id":"0"*32}).status_code==404
        assert client.delete(f"/api/threads/{thread_a['id']}").status_code == 404
        thread_b = client.post("/api/threads", json={"harness":"claude", "model":"claude-4.6-sonnet",
            "reasoning_level":"standard", "title":"private-b"}).json()
        response = client.post(f"/api/threads/{thread_b['id']}/turns", json={"message":"try foreign attachment",
            "attachments":[uploaded], "idempotency_key":"foreign-upload-key", "delivery_mode":"start"})
        assert response.status_code == 404

        client.cookies.set(COOKIE, token_a)
        assert [row["id"] for row in client.get("/api/threads").json()] == [thread_a["id"]]
        assert client.delete(f"/api/threads/{thread_a['id']}").status_code == 204
        assert client.get("/api/threads").json() == []


def test_thread_delete_hides_committed_thread_while_sandbox_cleanup_is_pending(tmp_path):
    secret = "background-delete-session-secret"
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "core.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        session_signing_key=secret)
    sessions = Sessions(secret)
    owner, token, _ = sessions.resolve(None)
    _, foreign_token, _ = sessions.resolve(None)
    app = create_app(settings)
    store = app.state.store

    with TestClient(app) as client:
        client.cookies.set(COOKIE, token)
        created = client.post("/api/threads", json={"harness": "claude", "model": "claude-4.6-sonnet",
            "reasoning_level": "standard", "title": "Delete in background"})
        assert created.status_code == 200
        thread_id = created.json()["id"]
        path = f"/api/threads/{thread_id}"
        backend = app.state.pool.backend.active
        request = SandboxCreateRequest(harness=Harness.CLAUDE,
            profile=backend.legacy_profile(Harness.CLAUDE, "image"), environment={},
            ttl_seconds=3600, allocation_id="create-without-receipt")
        ownership_id = client.portal.call(store.core.ownership.begin_create, owner, thread_id, request)
        response = client.delete(path)
        assert response.status_code == 202
        pending = response.json()
        assert pending["state"] == "pending" and pending["deletion_committed"] is True
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3) as pool:
            replies=list(pool.map(lambda _:client.delete(path),range(3)))
        assert all(reply.status_code==202 and reply.json()==pending for reply in replies)
        assert client.delete(path).json() == pending
        assert client.get("/api/threads").json() == []
        assert client.get("/api/threads?archived=true").json() == []
        assert client.get(path).status_code == 404
        assert client.get(f"{path}/items").status_code == 404
        lifecycle = f"/api/lifecycle/{pending['operation_id']}"
        assert client.get(lifecycle).json()["deletion_committed"] is True
        assert client.portal.call(store.core.get_thread, thread_id, owner) is not None
        assert client.portal.call(store.core.ownership.get, ownership_id)["state"] == "DELETE_PENDING"

        client.cookies.set(COOKIE, foreign_token)
        assert client.delete(path).status_code == 404
        assert client.get(lifecycle).status_code == 404


def test_thread_archive_and_restore_are_owner_scoped(tmp_path):
    secret = "archive-browser-session-secret"
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "archive.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        session_signing_key=secret)
    sessions = Sessions(secret);_, token_a, _ = sessions.resolve(None);_, token_b, _ = sessions.resolve(None)
    with TestClient(create_app(settings)) as client:
        client.cookies.set(COOKIE, token_a)
        thread = client.post("/api/threads", json={"harness":"claude", "model":"claude-4.6-sonnet",
            "reasoning_level":"standard", "title":"archive me"}).json()
        archived = client.post(f"/api/threads/{thread['id']}/archive")
        assert archived.status_code == 200 and archived.json()["archived_at"]
        assert client.get("/api/threads").json() == []
        assert [row["id"] for row in client.get("/api/threads?archived=true").json()] == [thread["id"]]
        client.cookies.set(COOKIE, token_b)
        assert client.post(f"/api/threads/{thread['id']}/unarchive").status_code == 404
        assert client.get("/api/threads?archived=true").json() == []
        client.cookies.set(COOKIE, token_a)
        restored = client.post(f"/api/threads/{thread['id']}/unarchive")
        assert restored.status_code == 200 and restored.json()["archived_at"] is None
        assert [row["id"] for row in client.get("/api/threads").json()] == [thread["id"]]


def test_project_file_mutations_are_owner_scoped_versioned_and_path_checked(tmp_path):
    secret = "project-file-owner-secret"
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "files.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        session_signing_key=secret)
    sessions = Sessions(secret); _, token_a, _ = sessions.resolve(None); _, token_b, _ = sessions.resolve(None)
    with TestClient(create_app(settings)) as client:
        client.cookies.set(COOKIE, token_a)
        thread = client.post("/api/threads", json={"harness":"claude", "model":"claude-4.6-sonnet",
            "reasoning_level":"standard", "title":"files"}).json()
        response = client.post(f"/api/threads/{thread['id']}/project-files",
            params={"path":"assets/reference.txt", "mime":"text/plain"}, content=b"one")
        assert response.status_code == 200; first = response.json()
        assert "object_ref" not in first
        preview = client.get(f"/api/project-files/{first['id']}?inline=true")
        assert preview.content == b"one" and preview.headers["content-disposition"].startswith("inline;")
        second = client.post(f"/api/threads/{thread['id']}/project-files",
            params={"path":"assets/reference.txt", "mime":"text/plain"}, content=b"two").json()
        comparison = client.get("/api/project-file-versions/compare",
            params={"left_id":first["id"],"right_id":second["id"]}).json()
        assert comparison["diff_available"] and "-one" in comparison["diff"] and "+two" in comparison["diff"]
        restored = client.post(f"/api/project-files/{first['id']}/restore").json()
        assert restored["created"] and restored["file"]["version"] == 3
        assert client.get(f"/api/project-files/{restored['file']['id']}").content == b"one"
        assert client.post(f"/api/threads/{thread['id']}/project-files",
            params={"path":"../escape"}, content=b"x").status_code == 422
        client.cookies.set(COOKIE, token_b)
        assert client.get(f"/api/threads/{thread['id']}/project-files").status_code == 404
        assert client.delete(f"/api/project-files/{first['id']}").status_code == 404
        client.cookies.set(COOKIE, token_a)
        renamed = client.post(f"/api/project-files/{restored['file']['id']}/rename",
            json={"path":"assets/renamed.txt"})
        assert renamed.status_code == 200
        history = client.get(f"/api/threads/{thread['id']}/project-files/history",
            params={"path":"assets/reference.txt"}).json()
        assert history[0]["deleted"] is True
        assert client.delete(f"/api/project-files/{renamed.json()['id']}").status_code == 200
        assert client.get(f"/api/threads/{thread['id']}/project-files").json() == []


def test_upload_names_dispositions_inline_policy_and_body_limits(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "downloads.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        session_signing_key="download-policy-secret", max_attachment_bytes=64)
    with TestClient(create_app(settings)) as client:
        for name in ("..", "x\ny.txt", 'a"b.txt', "a\\b.txt"):
            assert client.post("/api/uploads", params={"name":name,"mime":"text/plain"}, content=b"x").status_code == 400
        assert client.post("/api/uploads", params={"name":"large.bin"},
            headers={"Content-Length":"65"}, content=b"").status_code == 413
        thread = client.post("/api/threads", json={"harness":"codex", "model":"gpt-5.6",
            "reasoning_level":"standard", "title":"downloads"}).json()
        heic = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic"
        uploaded = client.post("/api/uploads",params={"name":"phone.jpg","mime":"image/jpeg"},content=heic).json()
        assert uploaded["mime"]=="image/heic" and uploaded["name"]=="phone.jpg"
        photo = client.post(f"/api/threads/{thread['id']}/project-files",
            params={"path":"assets/phone.jpg","mime":"image/jpeg"},content=heic).json()
        assert photo["mime"]=="image/heic" and photo["sha256"]==uploaded["sha256"]
        assert client.get(f"/api/project-files/{photo['id']}").content == heic
        created = client.post(f"/api/threads/{thread['id']}/project-files",
            params={"path":"assets/报告.txt", "mime":"text/plain"}, content=b"hello").json()
        response = client.get(f"/api/project-files/{created['id']}?inline=true")
        assert response.status_code == 200 and "filename*=UTF-8''" in response.headers["content-disposition"]
        assert response.content==b"hello" and response.headers["accept-ranges"]=="bytes"
        assert response.headers["cache-control"]=="private, max-age=31536000, immutable"
        partial=client.get(f"/api/project-files/{created['id']}?inline=true",headers={"Range":"bytes=1-3"})
        assert partial.status_code==206 and partial.content==b"ell"
        assert partial.headers["content-range"]=="bytes 1-3/5"
        assert client.get(f"/api/project-files/{created['id']}",headers={
            "If-None-Match":response.headers["etag"]}).status_code==304
        invalid=client.get(f"/api/project-files/{created['id']}",headers={"Range":"bytes=99-100"})
        assert invalid.status_code==416 and invalid.headers["content-range"]=="bytes */5"
        html = client.post(f"/api/threads/{thread['id']}/project-files",
            params={"path":"assets/page.html", "mime":"text/html"}, content=b"<script>alert(1)</script>").json()
        unsafe = client.get(f"/api/project-files/{html['id']}?inline=true")
        assert unsafe.headers["content-disposition"].startswith("attachment;")
        assert unsafe.headers["content-type"].startswith("application/octet-stream")
        assert unsafe.headers["content-security-policy"].startswith("sandbox;")


def test_append_input_delivery_error_is_controlled_and_visible(tmp_path):
    settings = Settings(data_root=tmp_path,
        database_url="sqlite+aiosqlite:///" + str(tmp_path / "input-delivery.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        session_signing_key="input-delivery-secret")
    app = create_app(settings)

    async def failing_delivery(value):
        raise ValueError("attachment verification failed")

    app.state.broker.try_deliver_input = failing_delivery
    with TestClient(app, raise_server_exceptions=False) as client:
        thread = client.post("/api/threads", json={"harness":"claude", "model":"claude-4.6-sonnet",
            "reasoning_level":"standard", "title":"input failure"}).json()
        turn = client.post(f"/api/threads/{thread['id']}/turns", json={"message":"initial",
            "idempotency_key":"input-delivery-turn", "delivery_mode":"queue"}).json()
        response = client.post(f"/api/turns/{turn['id']}/inputs", json={"message":"follow up",
            "idempotency_key":"input-delivery-failure"})
        assert response.status_code == 409
        assert response.json()["detail"] == "input_delivery_failed"
        inputs = client.get(f"/api/turns/{turn['id']}/inputs").json()
        assert inputs[-1]["status"] == "failed"
        items = client.get(f"/api/threads/{thread['id']}/items").json()
        assert items[-1]["summary"] == "follow up" and items[-1]["status"] == "failed"


def test_slow_model_probe_does_not_block_api_startup(tmp_path, monkeypatch):
    import asyncio
    async def unavailable(self):
        await asyncio.Event().wait()
    monkeypatch.setattr('sandbox_harness.common.catalog.model_discovery.ModelDiscovery.refresh', unavailable)
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'startup.db'),
        redis_url='',backend='fake',object_backend='local',model_catalog_discovery=True,
        session_signing_key='startup-browser-session-secret')
    with TestClient(create_app(settings)) as client:
        assert client.get('/api/health').status_code==200
        assert client.get('/api/catalog/harnesses').status_code==200


def test_browser_chat_numbers_existing_receipts_for_start_and_append():
    import pytest
    from pydantic import ValidationError
    from sandbox_harness.services.api.app import ChatTurnCreate, ChatTurnInputCreate
    from sandbox_harness.common.contracts.domain import Attachment
    names = ['image.png'] * 4 + ['image (2).png', 'é.txt', 'e\u0301.txt', '图' * 83 + '.jpg']
    names.append(names[-1])
    uploads = [Attachment(name=name, object_ref=f"ref-{i}", sha256=f"{i:064x}", size=i)
               for i, name in enumerate(names)]
    for model in (ChatTurnCreate, ChatTurnInputCreate):
        params = dict(message="check", idempotency_key="browser-old-uploads")
        files = model(attachments=uploads, **params).attachments
        assert [item.name for item in files[:7]] == [
            'image.png', 'image (3).png', 'image (4).png', 'image (5).png',
            'image (2).png', 'é.txt', 'e\u0301 (2).txt']
        assert len(files[-1].name.encode()) <= 255 and files[-1].name.endswith(' (2).jpg')
        assert [item.name for item in uploads] == names
        assert [item.object_ref for item in files] == [item.object_ref for item in uploads]
        assert files == model(attachments=files, **params).attachments
        with pytest.raises(ValidationError):
            model(attachments=[uploads[0].model_copy(update={'name':'../bad.png'})] * 2, **params)


def test_chat_existing_same_name_uploads_keep_owner_and_idempotency(tmp_path):
    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "names.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False)
    with TestClient(create_app(settings)) as client:
        thread = client.post('/api/threads', json={'harness':'codex','model':'gpt-5.6'}).json()
        path = f"/api/threads/{thread['id']}/turns"
        receipts = [client.post('/api/uploads?name=image.png&mime=image/png',content=bytes([i])).json()
                    for i in range(4)]
        payload = dict(message="check",idempotency_key="old-browser-draft",attachments=receipts)
        bad = [*receipts[:3],dict(receipts[-1],sha256='0'*64)]
        assert client.post(path,json=dict(payload,attachments=bad)).status_code==404
        first = client.post(path,json=payload)
        assert first.status_code==200
        assert client.post(path,json=payload).json()['id']==first.json()['id']
        assert [item['name'] for item in first.json()['attachments']]==[
            'image.png','image (2).png','image (3).png','image (4).png']


def test_overlapping_duplicate_append_has_one_delivery_with_distinct_names(tmp_path):
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    app=create_app(Settings(data_root=tmp_path,database_url="sqlite+aiosqlite:///"+str(tmp_path/"race.db"),
        redis_url="",backend="fake",object_backend="local",model_catalog_discovery=False))
    delivering=Event()
    resume=Event()
    calls=[]
    async def hold(value):
        calls.append(value.id)
        delivering.set()
        await asyncio.to_thread(resume.wait,10)
    app.state.broker.try_deliver_input=hold
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        thread=client.post("/api/threads",json={"harness":"codex","model":"gpt-5.6"}).json()
        receipts=[client.post("/api/uploads?name=same.png&mime=image/png",content=x).json() for x in (b"a",b"b")]
        turn=client.post(f"/api/threads/{thread['id']}/turns",json={"message":"fixture",
            "idempotency_key":"overlap-turn-key","delivery_mode":"queue"}).json()
        path=f"/api/turns/{turn['id']}/inputs"
        data={"message":"next","attachments":receipts,"idempotency_key":"overlap-input-key"}
        first=pool.submit(client.post,path,json=data)
        try:
            assert delivering.wait(5)
            repeated=client.post(path,json=data)
            assert repeated.is_success and repeated.json()["id"]==calls[0]
        finally:
            resume.set()
        assert first.result().json()["id"]==calls[0] and len(calls)==1
        assert [x["name"] for x in repeated.json()["attachments"]]==["same.png","same (2).png"]
