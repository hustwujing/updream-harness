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
        assert value["extern_user_id"]=="business-user"
        return httpx.Response(202,json={"task_id":"task-1"})
    settings=ClientSettings(task_client_appid="demo-app",task_client_appkey=secret,
        task_client_default_extern_user_id="default-user")
    app=create_app(settings,transport=httpx.MockTransport(handler))
    with TestClient(app) as client:
        page=client.get("/")
        assert page.status_code==200 and secret not in page.text
        response=client.post("/api/tasks",headers={"x-extern-user-id":"business-user"},
            json={"message":"hello","idempotency_key":"abcdefgh"})
        assert response.status_code==202 and response.json()=={"task_id":"task-1"}
    assert len(seen)==1
