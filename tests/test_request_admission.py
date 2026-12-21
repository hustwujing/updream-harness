import asyncio

import pytest
from fastapi import HTTPException

from sandbox_harness.common.execution.request_admission import RequestAdmission,process_share


def test_cluster_budget_is_split_exactly_without_oversubscription():
    assert [process_share(5,2,index) for index in range(2)]==[3,2]
    assert [process_share(32,3,index) for index in range(3)]==[11,11,10]
    with pytest.raises(ValueError):process_share(1,2,0)


@pytest.mark.asyncio
async def test_saturated_category_fails_fast_without_consuming_other_category():
    admission=RequestAdmission({"create":1,"control":1},wait_milliseconds=10)
    async with admission.acquire("create"):
        with pytest.raises(HTTPException) as caught:
            async with admission.acquire("create"):pass
        assert caught.value.status_code==429 and caught.value.headers=={"Retry-After":"1"}
        async with admission.acquire("control"):
            await asyncio.sleep(0)


async def test_zero_wait_means_immediate_capacity_only():
    admission = RequestAdmission({"create":1}, wait_milliseconds=0)
    async with admission.acquire("create"):
        with pytest.raises(HTTPException) as exc:
            async with admission.acquire("create"):
                pytest.fail("admitted above capacity")
        assert exc.value.status_code == 429
    async with admission.acquire("create"):
        pass


def test_saturation_rejects_before_writing_and_restores_capacity(tmp_path):
    from fastapi.testclient import TestClient
    from sandbox_harness.common.configuration.config import Settings
    from sandbox_harness.services.api.app import create_app

    settings = Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///"+str(tmp_path/"limit.db"),
        backend="fake", object_backend="local", redis_url="", model_catalog_discovery=False,
        session_signing_key="test-session-signing-secret", api_task_create_global_concurrency=1,
        service_instance_count=1, request_admission_wait_milliseconds=0, request_admission_retry_after_seconds=7)
    app = create_app(settings)
    with TestClient(app) as client:
        payload = {"harness":"codex","model":"gpt-5.6","reasoning_level":"standard","title":"test"}
        assert client.get("/api/threads").json() == []
        slot = app.state.request_admission.acquire("create")
        client.portal.call(slot.__aenter__)
        try:
            rejected = client.post("/api/threads", json=payload)
            assert rejected.status_code == 429 and rejected.headers["retry-after"] == "7"
            assert rejected.json()["detail"] == "request_capacity_exhausted"
            assert client.get("/api/threads").json() == []
        finally:
            client.portal.call(slot.__aexit__, None, None, None)
        assert client.post("/api/threads", json=payload).is_success
        assert len(client.get("/api/threads").json()) == 1
