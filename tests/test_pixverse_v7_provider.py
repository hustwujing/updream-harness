from __future__ import annotations

import json
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from sandbox_harness.common.catalog.media_catalog import DEFAULT_MEDIA_CATALOG, MediaCatalog
from sandbox_harness.services.media_worker.pixverse_video import PixVerseV7Provider


@pytest.fixture
def catalog():
    models = [{**asdict(item), "enabled": True} if item.model == "pixverse-v7" else asdict(item)
              for item in DEFAULT_MEDIA_CATALOG]
    return MediaCatalog(json.dumps(models))


def test_pixverse_v7_contract_rejects_invalid_combinations(catalog):
    assert all(item["model"] != "pixverse-v7" for item in MediaCatalog().public("video"))
    assert any(item["model"] == "pixverse-v7" for item in catalog.public("video"))
    for duration in (3, 60):
        catalog.validate_parameters("video", "pixverse-v7", {"prompt": "scene", "duration": duration,
            "resolution": "2k", "aspect_ratio": "21:9"}, generation_mode="text_to_video")
    for parameters in ({"prompt": "scene", "duration": 2}, {"prompt": "scene", "duration": 61},
                       {"prompt": "scene", "duration": -1}, {"prompt": "scene", "resolution": "2K"},
                       {"prompt": "scene", "aspect_ratio": "auto"},
                       {"prompt": "scene", "watermark": False},
                       {"prompt": "scene", "seed": 2147483648}):
        with pytest.raises(ValueError):
            catalog.validate_parameters("video", "pixverse-v7", parameters,
                generation_mode="text_to_video")
    for mode in ("last_frame", "first_last_frame", "edit_video", "extend_video"):
        with pytest.raises(ValueError):
            catalog.validate_parameters("video", "pixverse-v7", {"prompt": "scene"},
                generation_mode=mode)
    assert catalog.provider_parameters("video", "pixverse-v7", {"duration": 5,
        "resolution": "720p"}, generation_mode="first_frame") == {
            "model": "v7", "duration": 5, "quality": "720p"}


def test_pixverse_v7_reference_limits(catalog):
    image = {"role": "reference_image", "kind": "image", "mime": "image/png",
             "size": 100, "width": 256, "height": 256}
    video = {"role": "reference_video", "kind": "video", "mime": "video/mp4",
             "duration_seconds": 20, "size": 1000, "width": 1280, "height": 720}
    audio = {"role": "reference_audio", "kind": "audio", "mime": "audio/mpeg",
             "duration_seconds": 10, "size": 1000}
    catalog.validate_parameters("video", "pixverse-v7", {"prompt": "Use the references",
        "aspect_ratio": "auto"}, generation_mode="multimodal_reference",
        references=[image, video, audio])
    catalog.validate_parameters("video", "pixverse-v7", {"aspect_ratio": "16:9"},
        generation_mode="multimodal_reference", references=[audio])
    for references, parameters in (([image, {**video, "duration_seconds": 31}], {"prompt": "scene"}),
                                   ([image, video, video], {"prompt": "scene"}),
                                   ([{**image, "size": 20 * 1024 * 1024 + 1}], {"prompt": "scene"}),
                                   ([audio], {"aspect_ratio": "auto"}),
                                   ([image], {"prompt": ""})):
        with pytest.raises(ValueError):
            catalog.validate_parameters("video", "pixverse-v7", parameters,
                generation_mode="multimodal_reference", references=references)


def test_pixverse_v7_rejects_untrusted_api_base_url(catalog):
    for base in ("http://app-api.pixverseai.cn", "https://evil.example",
                 "https://app-api.pixverseai.cn.evil.example", "https://app-api.pixverseai.cn/extra"):
        with pytest.raises(ValueError, match="pixverse_base_url_invalid"):
            PixVerseV7Provider(SimpleNamespace(pixverse_base_url=base), catalog,
                SimpleNamespace(), AsyncMock(), AsyncMock())


@pytest.mark.asyncio
async def test_pixverse_v7_text_submission_poll_and_error(catalog, monkeypatch):
    requests = []

    def respond(request):
        requests.append(request)
        if request.method == "POST":
            assert request.url.path == "/openapi/v2/video/text/generate"
            assert json.loads(request.content) == {"model": "v7", "prompt": "scene",
                "duration": 5, "quality": "720p", "aspect_ratio": "16:9"}
            return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": 123456789}})
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"id": 123456789, "status": 1,
            "url": "https://media.pixverseai.cn/video.mp4"}})

    async def client():
        return httpx.AsyncClient(transport=httpx.MockTransport(respond),
            base_url="https://app-api.pixverseai.cn")

    settings = SimpleNamespace(pixverse_base_url="https://app-api.pixverseai.cn")
    provider = PixVerseV7Provider(settings, catalog, SimpleNamespace(), AsyncMock(), AsyncMock())
    monkeypatch.setattr(provider, "_client", client)
    monkeypatch.setenv("SANDBOX_HARNESS_PIXVERSE_API_KEY", "test-key")
    job = {"model": "pixverse-v7", "generation_mode": "text_to_video",
           "parameters": {"prompt": "scene", "duration": 5, "resolution": "720p",
                          "aspect_ratio": "16:9"}, "references": []}
    assert await provider.prepare(job) is None
    accepted = await provider.submit(job)
    assert accepted.status == "accepted" and accepted.provider_job_id == "123456789"
    result = await provider.poll({**job, "provider_job_id": accepted.provider_job_id})
    assert result.status == "success" and result.url.endswith("video.mp4")
    assert all(request.headers.get("api-key") == "test-key" for request in requests)
    assert requests[0].headers["ai-trace-id"] != requests[1].headers["ai-trace-id"]

    async def rejected():
        return httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200,
            json={"ErrCode": 400017, "ErrMsg": "invalid duration"})),
            base_url="https://app-api.pixverseai.cn")
    monkeypatch.setattr(provider, "_client", rejected)
    failed = await provider.submit(job)
    assert failed.status == "failed" and failed.error_code == "provider_input_invalid"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, references, ids, expected_path, expected_fields", [
    ("first_frame", [{"kind": "image", "role": "first_frame", "public_url": "https://boss.example/frame.png"}],
     [111], "/openapi/v2/video/img/generate", {"img_id": 111}),
    ("multimodal_reference", [
        {"kind": "image", "role": "reference_image", "public_url": "https://boss.example/subject.png"},
        {"kind": "video", "role": "reference_video", "public_url": "https://boss.example/motion.mp4"},
        {"kind": "audio", "role": "reference_audio", "public_url": "https://boss.example/audio.mp3"}],
     [111, 222, 333], "/openapi/v2/video/fusion/generate", {
         "image_references": [{"img_id": 111}], "video_references": [{"video_media_id": 222}],
         "audio_references": [{"audio_media_id": 333}]}),
])
async def test_pixverse_v7_reference_upload_and_payload(catalog, monkeypatch, mode, references,
                                                       ids, expected_path, expected_fields):
    requests = []
    uploaded = iter(ids)

    def respond(request):
        requests.append(request)
        if request.url.path.endswith("/upload"):
            field = "img_id" if request.url.path == "/openapi/v2/image/upload" else "media_id"
            return httpx.Response(200, json={"ErrCode": 0, "Resp": {field: next(uploaded)}})
        assert request.url.path == expected_path
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"video_id": 987654321}})

    async def client():
        return httpx.AsyncClient(transport=httpx.MockTransport(respond),
            base_url="https://app-api.pixverseai.cn")

    publisher = SimpleNamespace(prepare=AsyncMock(return_value=references))
    provider = PixVerseV7Provider(SimpleNamespace(pixverse_base_url="https://app-api.pixverseai.cn"),
        catalog, publisher, AsyncMock(side_effect=lambda item: item["public_url"]), AsyncMock())
    monkeypatch.setattr(provider, "_client", client)
    monkeypatch.setenv("SANDBOX_HARNESS_PIXVERSE_API_KEY", "test-key")
    job = {"model": "pixverse-v7", "generation_mode": mode,
           "parameters": {"prompt": "scene", "duration": 5, "resolution": "720p"},
           "references": references}
    assert await provider.prepare(job) is None
    assert (await provider.submit(job)).status == "accepted"
    assert len(requests) == len(references) + 1
    assert json.loads(requests[-1].content) == {"model": "v7", "prompt": "scene",
        "duration": 5, "quality": "720p", **({"aspect_ratio": "16:9"} if mode != "first_frame" else {}),
        **expected_fields}
    assert len({request.headers["ai-trace-id"] for request in requests}) == len(requests)


@pytest.mark.parametrize("status,body,expected", [
    (503, {"ErrCode":500100}, "provider_submission_outcome_unknown"),
    (503, {}, "provider_submission_outcome_unknown"),
    (200, {}, "provider_submission_outcome_unknown"),
    (200, {"ErrCode":500090}, "provider_balance_insufficient"),
    (200, {"ErrCode":500020}, "provider_permission_denied"),
    (200, {"ErrCode":400017}, "provider_input_invalid"),
])
async def test_submission_reclaim_does_not_replay(tmp_path,monkeypatch,status,body,expected):
    from audit_error_propagation import isolated, submission
    monkeypatch.setenv("SANDBOX_HARNESS_PIXVERSE_API_KEY","fixture")
    result=await isolated(submission,status,body)
    assert result["calls"]==["POST"]
    assert result["outcomes"][0][2]==expected
    assert (result["outcomes"][0][0]=="unknown")==expected.endswith("_unknown")


@pytest.mark.parametrize("identity,state", [(999,1),(None,1),(123,True),(123,"1"),(123,[])])
async def test_mismatched_or_malformed_poll_is_never_published(catalog,monkeypatch,identity,state):
    provider=PixVerseV7Provider(SimpleNamespace(),catalog,None,None,None)
    response={"ErrCode":0,"Resp":{"id":identity,"status":state,"url":"https://media.pixverseai.cn/fixture.mp4"}}
    if identity is None:
        del response["Resp"]["id"]
    monkeypatch.setattr(provider,"_client",AsyncMock(side_effect=lambda:httpx.AsyncClient(
        base_url=provider.base_url,transport=httpx.MockTransport(lambda _:httpx.Response(200,json=response)))))
    receipt=await provider.poll({"provider_job_id":"123"})
    assert (receipt.status,receipt.provider_job_id,receipt.url)==("unknown","123","")
    assert receipt.error_code=="provider_result_unresolved"


@pytest.mark.parametrize("kind", ["image", "video", "audio"])
@pytest.mark.parametrize("failure", ["disconnected", "malformed", "rate_limited"])
async def test_reference_upload_failure_cannot_start_generation(catalog, monkeypatch, kind, failure):
    paths = []
    def respond(request):
        paths.append(request.url.path)
        if failure == "disconnected":
            raise httpx.ReadError("fixture", request=request)
        if failure == "rate_limited":
            return httpx.Response(429, json={})
        return httpx.Response(200, json={"ErrCode": 0, "Resp": {"img_id": True, "media_id": True}})

    monkeypatch.setenv("SANDBOX_HARNESS_PIXVERSE_API_KEY", "fixture")
    publisher = SimpleNamespace(prepare=AsyncMock(return_value=[{"kind":kind, "role":"reference"}]))
    provider = PixVerseV7Provider(SimpleNamespace(), catalog, publisher,
        AsyncMock(return_value="https://fixture.invalid/ref"), AsyncMock())
    async def client():
        return httpx.AsyncClient(base_url=provider.base_url, transport=httpx.MockTransport(respond))
    monkeypatch.setattr(provider, "_client", client)
    job = {"references":[{"kind":kind}], "generation_mode":"multimodal_reference"}
    result = await provider.prepare(job)
    assert paths == ["/openapi/v2/image/upload" if kind == "image" else "/openapi/v2/media/upload"]
    assert "_pixverse_refs" not in job
    assert (result.status, result.error_code) == {
        "disconnected": ("pending", "provider_service_unavailable"),
        "rate_limited": ("pending", "provider_rate_limited"),
        "malformed": ("failed", "provider_result_invalid"),
    }[failure]


async def test_cancel_cannot_consume_another_video_receipt(catalog, monkeypatch):
    provider = PixVerseV7Provider(SimpleNamespace(), catalog, None, None, None)
    def respond(request):
        assert request.method == "GET" and request.url.path.endswith("/123")
        return httpx.Response(200, json={"ErrCode":0,"Resp":{"id":999,"status":7}})
    async def client():
        return httpx.AsyncClient(base_url=provider.base_url, transport=httpx.MockTransport(respond))
    monkeypatch.setattr(provider, "_client", client)
    result = await provider.cancel({"provider_job_id":"123"})
    assert (result.status, result.provider_job_id, result.error_code) == (
        "pending", "123", "provider_cancel_outcome_unknown")


async def test_second_reference_disconnect_preserves_no_partial_submission(catalog,monkeypatch):
    references=[{"kind":"image","role":"reference_image"},{"kind":"video","role":"reference_video"}]
    publisher=SimpleNamespace(prepare=AsyncMock(return_value=references))
    provider=PixVerseV7Provider(SimpleNamespace(),catalog,publisher,
        AsyncMock(return_value="https://fixture.invalid/file"),None)
    paths=[]
    def respond(request):
        paths.append(request.url.path)
        if len(paths)==1:
            return httpx.Response(200,json={"ErrCode":0,"Resp":{"img_id":123}})
        raise httpx.ReadError("fixture",request=request)
    async def client():
        return httpx.AsyncClient(base_url=provider.base_url,transport=httpx.MockTransport(respond))
    monkeypatch.setenv("SANDBOX_HARNESS_PIXVERSE_API_KEY","fixture")
    monkeypatch.setattr(provider,"_client",client)
    job={"generation_mode":"multimodal_reference","references":references}
    result=await provider.prepare(job)
    assert result.status=="pending" and "_pixverse_refs" not in job
    assert paths==["/openapi/v2/image/upload","/openapi/v2/media/upload"]


@pytest.mark.parametrize("state,url,outcome",[(5,None,"unknown"),(1,"https://","failed"),
    (1,"https://user:pwd@example.test/x","failed"),(1,"https://example.test:bad/x","failed")])
async def test_expired_poll_or_unusable_result_is_not_published(catalog,monkeypatch,state,url,outcome):
    provider=PixVerseV7Provider(SimpleNamespace(video_task_timeout_seconds=5),catalog,None,None,None)
    def respond(request):
        assert request.method=="GET"
        return httpx.Response(200,json={"ErrCode":0,"Resp":{"id":123,"status":state,"url":url}})
    async def client():
        return httpx.AsyncClient(base_url=provider.base_url,transport=httpx.MockTransport(respond))
    monkeypatch.setattr(provider,"_client",client)
    result=await provider.poll({"provider_job_id":"123","provider_started_at":"2000-01-01T00:00:00+00:00"})
    assert result.status==outcome and not result.url and result.provider_job_id=="123"
