import hashlib
import json

import httpx
from fastapi.testclient import TestClient

from sandbox_harness.common.security.internal_task_signing import sign_internal_task_request
from updream_task_client.app import ClientSettings,create_app


def test_task_client_injects_external_user_and_signs_without_exposing_key(tmp_path,monkeypatch):
    resource=tmp_path/"resources"/"web"/"dist";resource.mkdir(parents=True)
    (resource/"index.html").write_text("<html><head></head><body></body></html>")
    monkeypatch.setenv("SANDBOX_HARNESS_RESOURCE_ROOT",str(tmp_path/"resources"))
    secret="s"*32;seen=[]
    def handler(request):
        seen.append(request)
        body=request.content;query=request.url.query
        expected=sign_internal_task_request(secret,appid="demo-app",
            timestamp=request.headers["timestamp"],nonce=request.headers["nonce"],
            method=request.method,path=request.url.raw_path.split(b"?")[0],query=query,
            content_type=request.headers.get("content-type",""),
            body_sha256=hashlib.sha256(body).hexdigest())
        assert request.headers["sign"]==expected
        value=json.loads(body)
        assert value["extern_user_id"].startswith("anon_")
        assert value["extern_user_id"]!="business-user"
        return httpx.Response(202,json={"task_id":"task-1"},headers={"x-request-id":"upstream-id","x-trace-id":"trace-id"})
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey=secret,data_root=tmp_path,
        task_client_default_extern_user_id="default-user")
    app=create_app(settings,transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        page=client.get("/")
        assert page.status_code==200 and secret not in page.text
        response=client.post("/api/tasks",headers={"x-extern-user-id":"business-user"},
            json={"message":"hello","idempotency_key":"abcdefgh"})
        assert response.status_code==202 and response.json()=={"task_id":"task-1"}
        assert response.headers["x-request-id"]=="upstream-id"
        assert response.headers["x-trace-id"]=="trace-id"
    assert len(seen)==1


def test_task_client_cookie_isolates_anonymous_browsers(tmp_path,monkeypatch):
    resource=tmp_path/"resources"/"web"/"dist";resource.mkdir(parents=True)
    (resource/"index.html").write_text("<html><head></head></html>")
    monkeypatch.setenv("SANDBOX_HARNESS_RESOURCE_ROOT",str(tmp_path/"resources"))
    users=[]
    def handler(request):
        users.append(dict(request.url.params)["extern_user_id"])
        return httpx.Response(200,json={"items":[]})
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey="s"*32,
        data_root=tmp_path)
    app=create_app(settings,transport=httpx.MockTransport(handler))
    with TestClient(app) as first,TestClient(app) as second:
        assert first.get("/api/tasks",headers={"x-extern-user-id":"spoofed"}).status_code==200
        assert first.get("/api/tasks").status_code==200
        assert second.get("/api/tasks").status_code==200
    assert users[0]==users[1]
    assert users[2]!=users[0]


def test_task_client_spools_large_upload_and_preserves_signature(tmp_path,monkeypatch):
    resource=tmp_path/"resources"/"web"/"dist";resource.mkdir(parents=True)
    (resource/"index.html").write_text("<html><head></head></html>")
    monkeypatch.setenv("SANDBOX_HARNESS_RESOURCE_ROOT",str(tmp_path/"resources"))
    secret="s"*32;payload=b"x"*(2*1024*1024)
    async def handler(request):
        body=await request.aread()
        assert body==payload
        expected=sign_internal_task_request(secret,appid="demo-app",
            timestamp=request.headers["timestamp"],nonce=request.headers["nonce"],
            method="POST",path=request.url.raw_path.split(b"?")[0],query=request.url.query,
            content_type="application/octet-stream",body_sha256=hashlib.sha256(payload).hexdigest())
        assert request.headers["sign"]==expected
        return httpx.Response(201,json={"name":"large.bin"})
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey=secret,
        task_client_spool_memory_bytes=64*1024,data_root=tmp_path)
    with TestClient(create_app(settings,transport=httpx.MockTransport(handler))) as client:
        response=client.post("/api/uploads?name=large.bin&mime=application/octet-stream",
            content=payload,headers={"content-type":"application/octet-stream"})
        assert response.status_code==201
    assert not list((tmp_path/"tmp"/"task-client-spool").iterdir())


def test_task_client_fails_over_only_connect_failure_to_api_peer(tmp_path,monkeypatch):
    resource=tmp_path/"resources"/"web"/"dist";resource.mkdir(parents=True)
    (resource/"index.html").write_text("<html><head></head></html>")
    monkeypatch.setenv("SANDBOX_HARNESS_RESOURCE_ROOT",str(tmp_path/"resources"))
    hosts=[]
    def handler(request):
        hosts.append(request.url.host)
        if request.url.host=="api-0":raise httpx.ConnectError("controlled",request=request)
        return httpx.Response(200,json={"items":[]})
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey="s"*32,
        task_client_ali_base_urls=["http://api-0","http://api-1"],data_root=tmp_path)
    with TestClient(create_app(settings,transport=httpx.MockTransport(handler))) as client:
        assert client.get("/api/tasks").status_code==200
    assert hosts==["api-0","api-1"]


def test_admission_rejection_keeps_wait_and_request_id_without_resubmitting(tmp_path):
    calls = []

    async def reject(request):
        calls.append(request.method)
        return httpx.Response(429, json={"detail": "request_capacity_exhausted"},
            headers={"Retry-After": "7", "X-Request-Id": "probe"})

    settings = ClientSettings(task_client_appid="demo-app", task_client_appkey="x" * 32,data_root=tmp_path,
        task_client_default_extern_user_id="default-user")
    with TestClient(create_app(settings, transport=httpx.MockTransport(reject))) as client:
        response = client.post("/api/tasks", json={"message": "fixture", "idempotency_key": "abcdefgh"})
    assert calls == ["POST"]
    assert response.status_code == 429
    assert response.json() == {"detail": "request_capacity_exhausted"}
    assert response.headers["retry-after"] == "7"
    assert response.headers["x-request-id"] == "probe"


def test_response_loss_after_post_is_not_a_connect_retry(tmp_path):
    calls = []
    async def handler(request):
        calls.append(request.url.host)
        await request.aread()
        raise httpx.ReadError("fixture body", request=request)
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey="x"*32,
        task_client_ali_base_urls=["http://api-0","http://api-1"],data_root=tmp_path)
    with TestClient(create_app(settings,transport=httpx.MockTransport(handler)),
                    raise_server_exceptions=False) as client:
        response=client.post("/api/tasks",json={"message":"fixture","idempotency_key":"abcdefgh"})
    assert calls==["api-0"]
    assert response.status_code==502 and response.json()=={"detail":"task_delivery_unconfirmed"}


def test_broken_write_body_closes_stream_and_preserves_request_id(tmp_path):
    closed=[]
    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"task_id":'
            raise httpx.ReadError("fixture")
        async def aclose(self):
            closed.append(True)
    async def handler(request):
        return httpx.Response(202,headers={"content-type":"application/json","x-request-id":"probe"},
            stream=Stream())
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey="x"*32,data_root=tmp_path)
    with TestClient(create_app(settings,transport=httpx.MockTransport(handler)),
                    raise_server_exceptions=False) as client:
        response=client.post("/api/tasks",json={"message":"hello","idempotency_key":"abcdefgh"})
    assert response.status_code==502 and response.json()["detail"]=="task_delivery_unconfirmed"
    assert response.headers["x-request-id"]=="probe"
    assert closed


def test_malformed_task_envelope_never_reaches_upstream(tmp_path):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200)
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey="x"*32,data_root=tmp_path)
    with TestClient(create_app(settings,transport=httpx.MockTransport(handler)),
                    raise_server_exceptions=False) as client:
        for value in ([], 7, "text"):
            response=client.post("/api/tasks",json=value)
            assert response.status_code==422 and response.json()["detail"]=="task_request_invalid"
    assert not calls


def test_empty_create_receipt_is_unconfirmed_without_replay(tmp_path):
    calls=[]
    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(202,json={})
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey="x"*32,
        task_client_ali_base_urls=["http://api-0","http://api-1"],data_root=tmp_path)
    with TestClient(create_app(settings,transport=httpx.MockTransport(handler))) as client:
        response=client.post("/api/tasks",json={"message":"fixture","idempotency_key":"abcdefgh"})
    assert response.status_code==502 and response.json()["detail"]=="task_delivery_unconfirmed"
    assert calls==["api-0"]


def test_task_spool_rejects_symlink(tmp_path):
    import pytest
    root = tmp_path / "tmp"
    root.mkdir()
    (root / "task-client-spool").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(PermissionError,match="task_client_spool_invalid"):
        create_app(ClientSettings(task_client_appid="demo-app",task_client_appkey="x"*32,data_root=tmp_path))


def test_reuse_requests_forward_empty_signed_body_with_stable_owner(tmp_path,monkeypatch):
    resource=tmp_path/"resources"/"web"/"dist"
    resource.mkdir(parents=True)
    (resource/"index.html").write_text("<html><head></head></html>")
    monkeypatch.setenv("SANDBOX_HARNESS_RESOURCE_ROOT",str(tmp_path/"resources"))
    secret="s"*32
    owners=[]
    def handler(request):
        assert request.content==b""
        assert request.url.params["reuse"]=="1"
        assert request.url.params["digest"]=="a"*64
        owners.append(request.url.params["extern_user_id"])
        expected=sign_internal_task_request(secret,appid="demo-app",
            timestamp=request.headers["timestamp"],nonce=request.headers["nonce"],
            method="POST",path=request.url.raw_path.split(b"?")[0],query=request.url.query,
            content_type="",body_sha256=hashlib.sha256(b"").hexdigest())
        assert request.headers["sign"]==expected
        return httpx.Response(200,json={"reusable":True})
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey=secret,data_root=tmp_path)
    with TestClient(create_app(settings,transport=httpx.MockTransport(handler))) as client:
        for action in ("prepare","complete"):
            response=client.post("/api/uploads/"+action,params={"digest":"a"*64,
                "size":16384,"name":"clip.mp4","reuse":1,"extern_user_id":"ignored"})
            assert response.json()=={"reusable":True}
    assert owners[0]==owners[1] and owners[0].startswith("anon_")
