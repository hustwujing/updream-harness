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


def test_pixverse_v7_parameter_boundaries_and_modes(catalog):
    assert all(item["model"] != "pixverse-v7" for item in MediaCatalog().public("video"))
    assert any(item["model"] == "pixverse-v7" for item in catalog.public("video"))
    spec = catalog.resolve("video", "pixverse-v7")
    assert spec.supported_generation_modes == ("text_to_video", "first_frame", "multimodal_reference")
    for duration in (3, 60):
        catalog.validate_parameters("video", "pixverse-v7",
            {"prompt": "a scene", "duration": duration, "resolution": "2k", "aspect_ratio": "21:9"},
            generation_mode="text_to_video")
    for parameters in ({"prompt": "a scene", "duration": 2},
                       {"prompt": "a scene", "duration": 61},
                       {"prompt": "a scene", "duration": -1},
                       {"prompt": "a scene", "resolution": "2K"},
                       {"prompt": "a scene", "aspect_ratio": "adaptive"},
                       {"prompt": "a scene", "watermark": "false"},
                       {"prompt": "a scene", "seed": 2147483648}):
        with pytest.raises(ValueError):
            catalog.validate_parameters("video", "pixverse-v7", parameters,
                generation_mode="text_to_video")
    for mode in ("last_frame", "first_last_frame", "edit_video", "extend_video"):
        with pytest.raises(ValueError):
            catalog.validate_parameters("video", "pixverse-v7", {"prompt": "scene"},
                generation_mode=mode)
    assert catalog.provider_parameters("video", "pixverse-v7",
        {"duration": 5, "resolution": "720p"}, generation_mode="first_frame") == {
            "duration": 5, "resolution": "720P"}


def test_pixverse_v7_reference_rules(catalog):
    image = {"role": "reference_image", "kind": "image", "mime": "image/png",
             "size": 100, "width": 256, "height": 256}
    video = {"role": "reference_video", "kind": "video", "mime": "video/mp4",
             "duration_seconds": 20, "size": 1000, "width": 1280, "height": 720}
    audio = {"role": "reference_audio", "kind": "audio", "mime": "audio/mpeg",
             "duration_seconds": 10, "size": 1000}
    catalog.validate_parameters("video", "pixverse-v7",
        {"prompt": "Use the references", "aspect_ratio": "16:9"},
        generation_mode="multimodal_reference", references=[image, video, audio])
    catalog.validate_parameters("video", "pixverse-v7", {"prompt": "Use the video", "aspect_ratio": "auto"},
        generation_mode="multimodal_reference", references=[video])
    catalog.validate_parameters("video", "pixverse-v7", {"prompt": "Use the audio"},
        generation_mode="multimodal_reference", references=[audio])
    for references in ([image, video, audio], [image, {**video, "duration_seconds": 31}],
                       [image, {**video, "duration_seconds": 20}, {**video, "duration_seconds": 20}],
                       [{**image, "size": 20 * 1024 * 1024}]):
        with pytest.raises(ValueError):
            catalog.validate_parameters("video", "pixverse-v7",
                {"prompt": "Use the references", "aspect_ratio": "auto"},
                generation_mode="multimodal_reference", references=references)
    with pytest.raises(ValueError):
        catalog.validate_parameters("video", "pixverse-v7",
            {"prompt": "scene", "aspect_ratio": "16:9"}, generation_mode="first_frame",
            references=[{**image, "role": "first_frame"}])


@pytest.mark.asyncio
async def test_pixverse_v7_submit_poll_and_business_error(catalog, monkeypatch):
    requests = []

    def respond(request):
        requests.append(request)
        if request.method == "POST":
            assert json.loads(request.content) == {"model": "pixverse/pixverse-v7-t2v",
                "input": {"prompt": "a scene"}, "parameters": {"duration": 5,
                    "resolution": "720P", "aspect_ratio": "16:9"}}
            assert request.headers["x-dashscope-async"] == "enable"
            return httpx.Response(200, json={"output": {"task_id": "task-12345678"}})
        return httpx.Response(200, json={"output": {"task_status": "SUCCEEDED",
            "video_url": "https://media.pixverseai.cn/video.mp4"}})

    async def client():
        return httpx.AsyncClient(transport=httpx.MockTransport(respond),
            base_url="https://app-api.pixverse.ai")

    settings = SimpleNamespace(dashscope_video_create_url="https://bashscope.bilibili.co/api/v1/services/aigc/video-generation/video-synthesis",
        dashscope_video_task_url="https://bashscope.bilibili.co/api/v1/tasks")
    provider = PixVerseV7Provider(settings, catalog, SimpleNamespace(), AsyncMock(), AsyncMock())
    monkeypatch.setattr(provider, "_client", client)
    monkeypatch.setenv("SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY", "test-key")
    job = {"model": "pixverse-v7", "generation_mode": "text_to_video",
           "parameters": {"prompt": "a scene", "duration": 5, "resolution": "720p",
                          "aspect_ratio": "16:9"}, "references": []}
    assert await provider.prepare(job) is None
    accepted = await provider.submit(job)
    assert accepted.status == "accepted" and accepted.provider_job_id == "task-12345678"
    result = await provider.poll({**job, "provider_job_id": accepted.provider_job_id})
    assert result.status == "success" and result.url.endswith("video.mp4")
    assert all(request.headers.get("authorization") == "Bearer test-key" for request in requests)

    async def rejected():
        return httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(400,
            json={"code": "InvalidParameter", "message": "invalid duration"})),
            base_url="https://bashscope.bilibili.co")
    monkeypatch.setattr(provider, "_client", rejected)
    failed = await provider.submit(job)
    assert failed.status == "failed" and failed.error_code == "provider_input_invalid"

    async def inactive():
        return httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200,
            json={"output": {"task_status": "FAILED", "code": "InvalidParameter",
                "message": "The product is not activated"}})),
            base_url="https://bashscope.bilibili.co")
    monkeypatch.setattr(provider, "_client", inactive)
    unavailable = await provider.poll({**job, "provider_job_id": accepted.provider_job_id})
    assert unavailable.status == "failed" and unavailable.error_code == "provider_permission_denied"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, references, expected_model, expected_media", [
    ("first_frame", [{"kind": "image", "role": "first_frame", "public_url": "https://boss.example/frame.png"}],
     "pixverse/pixverse-v7-it2v", [{"type": "image_url", "url": "https://boss.example/frame.png"}]),
    ("multimodal_reference", [
        {"kind": "image", "role": "reference_image", "public_url": "https://boss.example/subject.png"},
        {"kind": "video", "role": "reference_video", "public_url": "https://boss.example/motion.mp4"},
        {"kind": "audio", "role": "reference_audio", "public_url": "https://boss.example/audio.mp3"}],
     "pixverse/pixverse-v7-r2v", [
         {"type": "image_url", "url": "https://boss.example/subject.png"},
         {"type": "video_url", "url": "https://boss.example/motion.mp4"},
         {"type": "audio_url", "url": "https://boss.example/audio.mp3"}]),
])
async def test_pixverse_v7_reference_payloads(catalog, monkeypatch, mode, references,
                                              expected_model, expected_media):
    captured = []

    def respond(request):
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"output": {"task_id": "task-12345678"}})

    async def client():
        return httpx.AsyncClient(transport=httpx.MockTransport(respond))

    settings = SimpleNamespace(dashscope_video_create_url="https://bashscope.bilibili.co/api/v1/services/aigc/video-generation/video-synthesis")
    publisher = SimpleNamespace(prepare=AsyncMock(return_value=references))
    provider = PixVerseV7Provider(settings, catalog, publisher,
        AsyncMock(side_effect=lambda item: item["public_url"]), AsyncMock())
    monkeypatch.setattr(provider, "_client", client)
    monkeypatch.setenv("SANDBOX_HARNESS_UPSTREAM_VIDEO_KEY", "test-key")
    job = {"model": "pixverse-v7", "generation_mode": mode,
           "parameters": {"prompt": "A scene", "duration": 5, "resolution": "720p"},
           "references": references}
    assert await provider.prepare(job) is None
    assert (await provider.submit(job)).status == "accepted"
    assert captured[0]["model"] == expected_model
    assert captured[0]["input"]["media"] == expected_media
    assert captured[0]["parameters"] == {"duration": 5, "resolution": "720P",
        **({"aspect_ratio": "16:9"} if mode != "first_frame" else {})}
