"""Provider response fault probes. No external HTTP or paid creation."""
import pytest
from test_media_worker import Client, Response, worker


@pytest.fixture
def provider(monkeypatch):
    value = worker()
    client = Client([])
    async def factory():
        return client
    async def no_sleep(_):
        pass
    monkeypatch.setattr(value, "_client", factory)
    monkeypatch.setattr("sandbox_harness.services.media_worker.media_worker.asyncio.sleep", no_sleep)
    return value, client


def job(handle=""):
    return {"id":"job","generation":1,"model":"sed2","provider_job_id":handle,
        "references":[],"parameters":{"prompt":"fixture","text":"fixture"}}


@pytest.mark.parametrize("method,body", [
    ("_ark_video", {"id":"other","status":"succeeded","video_url":"https://example.test/movie"}),
    ("_happywan_video", {"output":{"task_id":"other","task_status":"SUCCEEDED",
                                    "video_url":"https://example.test/movie"}}),
    ("_minimax_audio", {"task_id":"other","status":"success","file_id":"file"}),
    ("_tripo", {"data":{"task_id":"other","status":"success","output":{"model_url":"https://example.test/a.glb"}}}),
])
async def test_poll_cannot_consume_foreign_receipt(provider, method, body):
    value, client = provider
    client.responses.append(Response(body))
    result = await getattr(value,method)(job("original"))
    assert (result.status,result.provider_job_id,result.error_code)==("unknown","original","provider_result_unresolved")
    assert not result.url and not client.posts and len(client.gets)==1


@pytest.mark.parametrize("method", ["_ark_image","_ark_video","_minimax_audio"])
@pytest.mark.parametrize("body,status", [
    (ValueError("broken json"),200), ([],200), ({},200),
    ({"error":{"code":"RateLimitExceeded"},"base_resp":{"status_code":1002}},503),
    ({"id":True,"task_id":True,"data":[{"url":True}]},200),
])
async def test_ambiguous_create_never_invites_recreation(provider, method, body, status):
    value,client=provider
    client.responses.append(Response(body,status))
    result=await getattr(value,method)(dict(job(),model="seedream-5.0",parameters={"prompt":"fixture"}) if method=="_ark_image" else job())
    assert (result.status,result.error_code)==("unknown","provider_submission_outcome_unknown")
    assert not result.url and len(client.posts)==1 and not client.gets


async def test_image_error_cannot_publish_a_contradictory_url(provider):
    value,client=provider
    client.responses.append(Response({"error":{"code":"InvalidParameter"},
        "data":[{"url":"https://example.test/image"}]}))
    result=await value._ark_image(dict(job(),model="seedream-5.0",parameters={"prompt":"fixture"}))
    assert result.status=="unknown" and not result.url


async def test_tripo_handle_on_429_cannot_repeat_post(provider):
    value,client=provider
    client.responses.append(Response({"data":{"task_id":"accepted"}},429))
    result=await value._tripo(dict(job(),generation_mode="text_to_model",model="v3.1-20260211"))
    assert result.provider_job_id=="accepted" and result.status in {"pending","unknown"}
    assert len(client.posts)==1


@pytest.mark.parametrize("handle", ["","accepted"])
async def test_exhausted_creation_limit_does_not_discard_accepted_poll(provider,monkeypatch,handle):
    from sandbox_harness.common.contracts.media_provider import ProviderResult
    value,_=provider
    async def limited(_):
        return ProviderResult("pending",provider_job_id=handle,error_code="provider_rate_limited")
    monkeypatch.setattr(value,"_execute",limited)
    await value.process(dict(job(handle),generation=6,kind="video",provider="ark",
        adapter="ark_video_v2",status="running",phase="provider_polling"))
    if handle:
        assert value.store.releases and value.store.releases[-1][2]["error_code"]=="provider_rate_limited"
    else:
        update=value.store.updates[-1][2]
        assert update["status"]=="failed" and update["error_code"]=="provider_rate_limit_exhausted"
        assert not value.store.releases


async def test_audio_does_not_download_another_file(provider):
    value,client=provider
    client.responses.extend([Response({"status":"success","file_id":"original"}),
        Response({"file":{"file_id":"other","download_url":"https://example.test/other"}})])
    result=await value._minimax_audio(job("accepted"))
    assert result.status=="unknown" and result.provider_job_id=="accepted"
    assert not result.url and not client.posts


async def test_nested_image_error_preserves_safe_provider_reason(provider):
    from sandbox_harness.common.contracts.public_errors import public_error_reason
    value,client=provider
    client.responses.append(Response({"data":[{"error":{"code":"InvalidParameter",
        "message":"Unsupported width token=fixture"}}]}))
    result=await value._ark_image(dict(job(),model="seedream-5.0",parameters={"prompt":"fixture"}))
    assert result.status=="failed" and result.error_code=="provider_input_invalid"
    assert public_error_reason(result.error)=="Unsupported width"


@pytest.mark.parametrize("state,code", [("banned","provider_content_policy_rejected"),
    ("expired","provider_job_expired")])
async def test_tripo_terminal_reason_preserves_original_identity(provider,state,code):
    value,client=provider
    client.responses.append(Response({"data":{"task_id":"accepted","status":state}}))
    result=await value._tripo(job("accepted"))
    assert (result.status,result.error_code,result.provider_job_id)==("failed",code,"accepted")
    assert not client.posts


async def test_tripo_wait_budget_exhausted_on_explicit_limits(provider):
    value,client=provider
    # Each explicit refusal ends this claim. The scheduler owns the next attempt.
    for generation in range(1,7):
        client.responses.append(Response({},429))
        result=await value._tripo(dict(job(),generation=generation,
            generation_mode="text_to_model",model="v3.1-20260211"))
        assert len(client.posts)==generation and not client.gets
        if generation<6:
            assert result.status=="pending" and result.error_code=="provider_rate_limited"
            assert result.retry_after_seconds>0 and not result.provider_job_id
    assert result.status=="failed" and result.error_code=="provider_rate_limit_exhausted"


async def test_ark_expired_after_acceptance_never_resubmits(provider):
    value,client=provider
    client.responses.append(Response({"id":"original","status":"expired"}))
    result=await value._ark_video(job("original"))
    assert result.status=="failed" and result.error_code=="provider_job_expired"
    assert result.provider_job_id=="original" and not client.posts


@pytest.mark.parametrize("method,body", [
    ("_tripo", {"data":{"status":"running"}}),
    ("_ark_video", {"status":"running"}),
])
async def test_late_observation_has_one_query_budget_without_resubmission(provider,method,body):
    value,client=provider
    client.responses=[Response(body)]*400
    result=await getattr(value,method)(dict(job("accepted"),provider_started_at="2000-01-01T00:00:00+00:00"))
    assert result.status=="unknown" and result.error_code=="provider_result_unresolved"
    assert len(client.gets)==1 and not client.posts


@pytest.mark.parametrize("method,body", [
    ("_tripo", {"data":{"status":"success","output":{"model_url":"https://example.test/a.glb"}}}),
    ("_ark_video", {"status":"succeeded","video_url":"https://example.test/movie"}),
])
async def test_late_success_is_consumed_even_after_deadline(provider,method,body):
    value,client=provider
    client.responses=[Response(body)]
    result=await getattr(value,method)(dict(job("accepted"),provider_started_at="2000-01-01T00:00:00+00:00"))
    assert result.status=="success" and result.provider_job_id=="accepted"
    assert len(client.gets)==1 and not client.posts


@pytest.mark.parametrize("case", ["broken","empty","zero","missing","too_large"])
def test_unusable_audio_archives_never_publish(case):
    import io
    import tarfile
    from sandbox_harness.services.media_worker.media_worker import MediaWorker
    output=io.BytesIO()
    with tarfile.open(fileobj=output,mode="w") as archive:
        if case not in {"empty","broken"}:
            entry=tarfile.TarInfo("info.txt" if case=="missing" else "file.mp3")
            entry.size={"zero":0,"too_large":128}.get(case,3)
            archive.addfile(entry,io.BytesIO(b"x"*entry.size))
    payload=b"broken" if case=="broken" else output.getvalue()
    with pytest.raises(ValueError):
        MediaWorker._unwrap_provider_media(payload,"application/x-tar","audio",64)


async def test_tripo_partial_download_reuses_first_role_and_never_regenerates(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    from sandbox_harness.services.media_worker.media_worker import DownloadedMedia
    from sandbox_harness.common.storage.objects import ObjectStore
    import hashlib

    value=worker(objects=ObjectStore(tmp_path/"objects"))
    calls=[]
    staged=[]
    async def download(url,expected_kind):
        calls.append(url)
        if len(calls)==2:
            raise httpx.ReadError("fixture")
        path=tmp_path/"part"
        path.write_bytes(b"fixture")
        return DownloadedMedia(path,7,hashlib.sha256(b"fixture").hexdigest(),"image/png")
    async def persist(job_id,owner,generation,item):
        staged.append(item)
        return list(staged)
    monkeypatch.setattr(value,"_download",download)
    execution=AsyncMock(side_effect=AssertionError("creation must not repeat"))
    monkeypatch.setattr(value,"_execute",execution)
    value.store.persist_media_staged_output=persist
    value.store.complete_media_job=AsyncMock(return_value=True)
    receipt={"status":"success","provider_job_id":"accepted",
        "outputs":[{"role":role,"filename":role,"url":"https://example.test/"+role,"kind":"image"}
            for role in ("primary","preview")]}
    current=dict(job("accepted"),adapter="tripo_v3",kind="model3d",provider="tripo",status="running",
        phase="provider_output_retry",provider_result=receipt)
    await value.process(current)
    assert len(staged)==1 and staged[0]["role"]=="primary"
    value.store.complete_media_job.assert_not_awaited()
    await value.process(dict(current,generation=2,staged_outputs=list(staged)))
    assert [url.split("/")[-1] for url in calls]==["primary","preview","preview"]
    execution.assert_not_awaited()
    value.store.complete_media_job.assert_awaited_once()
    assert len(value.store.complete_media_job.await_args.kwargs["outputs"])==2


def test_declared_media_digest_cannot_publish_changed_source(tmp_path):
    from sandbox_harness.common.storage.objects import ObjectStore
    import hashlib
    objects=ObjectStore(tmp_path/"objects")
    data=b"original"
    digest=hashlib.sha256(data).hexdigest()
    source=tmp_path/"part"
    source.write_bytes(b"modified")
    with pytest.raises(ValueError,match="digest"):
        objects.put_file(source,digest=digest,size=len(data))
    with pytest.raises(FileNotFoundError):
        objects.get("sha256:"+digest,maximum=100)
