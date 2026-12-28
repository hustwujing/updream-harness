import asyncio
import hashlib
import json

import httpx
import pytest

from sandbox_harness.common.contracts.domain import (Harness)
from sandbox_harness.common.contracts.projectfs import (ProjectFSError,
    ProjectFSErrorCode)
from sandbox_harness.common.sandbox.runtime import (RuntimeClient, RuntimeTransferError)
from sandbox_harness.common.sandbox.sandbox import (Sandbox)
from sandbox_harness.common.contracts.sandbox_contracts import (SandboxEndpoint)
from sandbox_harness.common.storage.objects import (ObjectStore, object_chunks)


def test_runtime_client_does_not_create_staging_until_a_transfer(tmp_path):
    staging=tmp_path/"runtime-downloads"
    RuntimeClient(staging_root=staging)
    assert not staging.exists()


async def test_runtime_client_uploads_and_commits_frozen_private_skills(tmp_path):
    content=b"# private skill\n";digest=hashlib.sha256(content).hexdigest();requests=[];current={"id":""}
    def respond(request):
        requests.append(request)
        if request.method=="GET":return httpx.Response(200,json={"config_id":current["id"],"skills":[]})
        if request.method=="PUT":
            assert request.content==content
            return httpx.Response(200,json={"path":"SKILL.md","size":len(content),"sha256":digest})
        current["id"]=json.loads(request.content)["config_id"]
        return httpx.Response(200,json={"configured":True,"skill_count":1,
            "config_id":current["id"]})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond),staging_root=tmp_path/"stage")
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",runtime_url="http://runtime",
        metadata={})
    result=await runtime.configure_user_skills(sandbox,[{"skill_id":"a"*32,
        "version_id":"b"*32,"slug":"private","digest":"c"*64,"mode":"required",
        "name":"Private","description":"test","files":[{"path":"SKILL.md",
            "sha256":digest,"size":len(content),"mime":"text/markdown","content":content}]}])
    assert result["configured"] and [request.method for request in requests]==["GET","PUT","POST"]
    requests.clear()
    async def forbidden_loader(_):raise AssertionError("cache hit must not read object storage")
    cached=await runtime.configure_user_skills(sandbox,[{"skill_id":"a"*32,
        "version_id":"b"*32,"slug":"private","digest":"c"*64,"mode":"required",
        "name":"Private","description":"test","files":[{"path":"SKILL.md",
            "sha256":digest,"size":len(content),"mime":"text/markdown"}]}],
        content_loader=forbidden_loader)
    assert cached["replayed"] and [request.method for request in requests]==["GET"]


async def test_checkpoint_download_retries_only_interrupted_range_and_verifies_digest(tmp_path, monkeypatch):
    payload = b"a" * (2 * 1024 * 1024 + 17)
    digest = hashlib.sha256(payload).hexdigest()
    snapshot_id = "b" * 32
    requested = []

    class Interrupted(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"partial"
            raise httpx.ReadError("stream interrupted")

    class Complete(httpx.AsyncByteStream):
        def __init__(self, body):
            self.body = body

        async def __aiter__(self):
            yield self.body

    async def no_sleep(_):
        return None

    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.uuid.uuid4',
        lambda: type('UUID', (), {'hex': snapshot_id})())
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep', no_sleep)

    class Backend:
        def __init__(self):self.refreshes=[]
        async def endpoint(self,sandbox,port,*,force_refresh=False):
            self.refreshes.append(force_refresh)
            return SandboxEndpoint(url="http://runtime")

    def respond(request):
        requested.append((request.method, request.url.path, request.headers.get("range")))
        if request.method == "POST":
            return httpx.Response(200, json={"snapshot_id": snapshot_id, "size": len(payload),
                "sha256": digest, "chunk_bytes": 1024 * 1024})
        if request.method == "DELETE":
            return httpx.Response(200, json={"deleted": True})
        range_header = request.headers["range"]
        first, last = map(int, range_header.removeprefix("bytes=").split("-"))
        headers = {"content-range": f"bytes {first}-{last}/{len(payload)}",
            "x-checkpoint-sha256": digest}
        if first == 0 and sum(row[2] == range_header for row in requested) == 1:
            return httpx.Response(206, headers=headers, stream=Interrupted())
        return httpx.Response(206, headers=headers,
            stream=Complete(payload[first:last+1]))

    backend=Backend()
    runtime = RuntimeClient(backend=backend,transport=httpx.MockTransport(respond),
        checkpoint_download_concurrency=1, request_retry_attempts=2,
        staging_root=tmp_path / "stage")
    sandbox = Sandbox(id="sandbox", harness=Harness.CODEX, image="image",
        runtime_url="http://runtime", metadata={})
    staged = await runtime.checkpoint(sandbox, maximum=4 * 1024 * 1024 * 1024)
    try:
        assert staged.path.read_bytes() == payload
        assert staged.sha256 == digest
        ranges = [row[2] for row in requested if row[0] == "GET"]
        assert ranges.count("bytes=0-1048575") == 2
        assert ranges.count("bytes=1048576-2097151") == 1
        assert ranges.count("bytes=2097152-2097168") == 1
        assert requested[-1][0] == "DELETE"
        assert True in backend.refreshes
    finally:
        staged.remove()


async def test_checkpoint_download_rejects_changed_snapshot_bytes_without_publishing(tmp_path):
    payload = b"x" * (1024 * 1024 + 9)
    digest = hashlib.sha256(payload).hexdigest()
    calls = []

    class Complete(httpx.AsyncByteStream):
        def __init__(self, body):self.body=body
        async def __aiter__(self):yield self.body

    def respond(request):
        calls.append(request.method)
        snapshot_id=request.url.path.rsplit("/",1)[-1]
        if request.method=="POST":
            return httpx.Response(200,json={"snapshot_id":snapshot_id,"size":len(payload),
                "sha256":digest,"chunk_bytes":1024*1024})
        if request.method=="DELETE":return httpx.Response(200,json={"deleted":True})
        first,last=map(int,request.headers["range"].removeprefix("bytes=").split("-"))
        body=bytearray(payload[first:last+1]);body[0]=ord("y")
        return httpx.Response(206,headers={"content-range":f"bytes {first}-{last}/{len(payload)}",
            "x-checkpoint-sha256":digest},stream=Complete(bytes(body)))

    stage=tmp_path/"stage"
    runtime=RuntimeClient(transport=httpx.MockTransport(respond),staging_root=stage)
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="http://runtime",metadata={})
    with pytest.raises(RuntimeTransferError,match="checkpoint_snapshot_digest_mismatch"):
        await runtime.checkpoint(sandbox,maximum=4*1024*1024*1024)
    assert calls[-1]=="DELETE"
    assert list(stage.glob(".runtime-download-*"))==[]


async def test_checkpoint_download_rejects_oversize_manifest_before_any_range(tmp_path):
    calls=[]
    def respond(request):
        calls.append(request.method)
        snapshot_id=request.url.path.rsplit("/",1)[-1]
        if request.method=="POST":return httpx.Response(200,json={
            "snapshot_id":snapshot_id,"size":12*1024*1024,
            "sha256":"a"*64,"chunk_bytes":1024*1024})
        return httpx.Response(200,json={"deleted":True})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond),
        staging_root=tmp_path/"stage")
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="http://runtime",metadata={})
    with pytest.raises(RuntimeTransferError,match="checkpoint_too_large"):
        await runtime.checkpoint(sandbox,maximum=9*1024*1024)
    assert calls==["POST","DELETE"]
    assert not (tmp_path/"stage").exists()


async def test_checkpoint_download_rejects_mismatched_range_receipt(tmp_path):
    calls=[]
    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"ninebytes"

    def respond(request):
        calls.append(request.method)
        snapshot_id=request.url.path.rsplit("/",1)[-1]
        if request.method=="POST":return httpx.Response(200,json={
            "snapshot_id":snapshot_id,"size":9,"sha256":hashlib.sha256(b"ninebytes").hexdigest(),
            "chunk_bytes":1024*1024})
        if request.method=="DELETE":return httpx.Response(200,json={"deleted":True})
        return httpx.Response(206,headers={"content-range":"bytes 0-7/9",
            "x-checkpoint-sha256":hashlib.sha256(b"ninebytes").hexdigest()},
            stream=Body())

    stage=tmp_path/"stage"
    runtime=RuntimeClient(transport=httpx.MockTransport(respond),staging_root=stage)
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="http://runtime",metadata={})
    with pytest.raises(RuntimeTransferError,match="checkpoint_snapshot_range_invalid"):
        await runtime.checkpoint(sandbox,maximum=4*1024*1024*1024)
    assert calls==["POST","GET","DELETE"]
    assert list(stage.glob(".runtime-download-*"))==[]


async def test_runtime_client_acknowledges_only_the_committed_execution_sequence():
    requests=[]
    async def respond(request):
        requests.append((request.method,request.url.path,json.loads(await request.aread())))
        return httpx.Response(200,json={'committed_sequence':17})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',
        runtime_url='http://runtime',metadata={})
    await runtime.acknowledge_execution(sandbox,'execution',17)
    await runtime.acknowledge_execution(sandbox,'execution',0)
    assert requests==[('POST','/v1/executions/execution/ack',{'committed_sequence':17})]


async def test_checkpoint_restore_replays_the_complete_object_after_read_error(tmp_path,monkeypatch):
    waits=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    store=ObjectStore(tmp_path/'objects');payload=b'a'*(1024*1024)+b'second-chunk'
    reference,_=store.put(payload);requests=[]
    async def respond(request):
        body=await request.aread();requests.append(body)
        if len(requests)==1:raise httpx.ReadError('checkpoint reply lost',request=request)
        return httpx.Response(200,json={'restored':True})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',
        runtime_url='http://runtime',metadata={})

    await runtime.restore(sandbox,object_chunks(store,reference,maximum=len(payload)),
        size=len(payload))

    assert requests==[payload,payload]
    assert waits==[1]


async def test_checkpoint_restore_refreshes_provider_endpoint_after_retry_exhaustion(tmp_path,monkeypatch):
    waits=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    store=ObjectStore(tmp_path/'objects');payload=b'checkpoint-'*200000
    reference,_=store.put(payload);requests=[]
    class Backend:
        def __init__(self):self.calls=[]
        async def endpoint(self,sandbox,port,*,force_refresh=False):
            self.calls.append(force_refresh)
            return SandboxEndpoint(url=('http://runtime-two' if force_refresh else 'http://runtime-one'))
    async def respond(request):
        body=await request.aread();requests.append((request.url.host,body))
        if request.url.host=='runtime-one':raise httpx.ReadError('cold endpoint reset',request=request)
        return httpx.Response(200,json={'restored':True})
    backend=Backend();runtime=RuntimeClient(backend=backend,transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',runtime_url='',metadata={})
    await runtime.restore(sandbox,object_chunks(store,reference,maximum=len(payload)),size=len(payload))
    assert backend.calls==[False,True]
    assert [host for host,_ in requests]==['runtime-one','runtime-two']
    assert all(body==payload for _,body in requests)
    assert waits==[1]


async def test_checkpoint_restore_does_not_retry_deterministic_rejection(tmp_path):
    store=ObjectStore(tmp_path/'objects');reference,_=store.put(b'invalid-checkpoint');calls=[]
    async def respond(request):
        calls.append(await request.aread())
        return httpx.Response(400,json={'detail':'checkpoint_archive_invalid'})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',
        runtime_url='http://runtime',metadata={})

    with pytest.raises(httpx.HTTPStatusError):
        await runtime.restore(sandbox,object_chunks(store,reference,maximum=1024),
            size=len(b'invalid-checkpoint'))

    assert calls==[b'invalid-checkpoint']


async def test_checkpoint_restore_uses_configured_bounded_backoff(tmp_path,monkeypatch):
    waits=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    store=ObjectStore(tmp_path/'objects');reference,_=store.put(b'checkpoint');calls=[]
    async def respond(request):
        calls.append(await request.aread())
        raise httpx.ReadError('controlled disconnect',request=request)
    runtime=RuntimeClient(transport=httpx.MockTransport(respond),request_retry_attempts=3,
        request_retry_initial_delay_seconds=2,request_retry_backoff_multiplier=3,
        request_retry_max_delay_seconds=5)
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',
        runtime_url='http://runtime',metadata={})

    with pytest.raises(httpx.ReadError):
        await runtime.restore(sandbox,object_chunks(store,reference,maximum=1024),size=10)

    assert calls==[b'checkpoint']*3
    assert waits==[2,5]


async def test_runtime_idempotent_preparation_calls_retry_transport_failures(tmp_path,monkeypatch):
    waits=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    store=ObjectStore(tmp_path/'objects');payload=b'project-data';reference,_=store.put(payload)
    calls={}
    async def respond(request):
        body=await request.aread();key=(request.method,request.url.path)
        calls.setdefault(key,[]).append(body)
        if len(calls[key])==1:raise httpx.ReadError('controlled disconnect',request=request)
        values={
            ('PUT','/v1/attachments/file'):{'bytes':len(body)},
            ('PUT','/v1/project-files/file'):{'bytes':len(body),'sha256':'digest'},
            ('POST','/v1/project-files/reset'):{'reset':True},
            ('GET','/v1/project-files/manifest'):{'items':[]},
            ('DELETE','/v1/project-files/file'):{'deleted':True},
            ('POST','/v1/artifacts/cleanup-source'):{'cleaned':True,'absent':False},
            ('POST','/v1/project-files/preserve'):{'items':[]},
        }
        return httpx.Response(200,json=values[key])
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',
        runtime_url='http://runtime',metadata={})

    await runtime.put_attachment(sandbox,'input.bin',b'attachment','application/octet-stream')
    result=await runtime.put_project_file_stream(sandbox,'assets/input.bin',
        object_chunks(store,reference,maximum=len(payload)),size=len(payload),
        mime='application/octet-stream')
    await runtime.reset_project_files(sandbox)
    assert await runtime.project_file_manifest(sandbox)=={'items':[]}
    assert await runtime.delete_project_file(sandbox,'assets/input.bin')=={'deleted':True}
    assert await runtime.cleanup_artifact_source(sandbox,output_path='final.bin',
        output_sha256='a'*64,source_path='/workspace/project/work/final.bin',
        source_sha256='a'*64)=={'cleaned':True,'absent':False}
    assert await runtime.preserve_project_files(sandbox,['assets/input.bin'],'work/saved')=={
        'items':[]}

    assert result=={'bytes':len(payload),'sha256':'digest'}
    assert calls[('PUT','/v1/attachments/file')]==[b'attachment',b'attachment']
    assert calls[('PUT','/v1/project-files/file')]==[payload,payload]
    assert all(len(values)==2 for values in calls.values())
    assert waits==[1]*len(calls)


async def test_runtime_configures_provider_neutral_lazy_project_files():
    requests=[]
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200,json={"mounted":True,"turn_id":"turn","generation":4,
            "files":1,"bytes":7})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="http://runtime",metadata={})
    entries=[{"id":"file","path":"assets/a.bin","object_ref":"sha256:"+"a"*64,
        "sha256":"a"*64,"size":7,"version":2}]
    result=await runtime.configure_projectfs(sandbox,turn_id="turn",generation=4,
        entries=entries,cache_max_bytes=1234567,fetch_concurrency=3,
        fetch_chunk_bytes=2*1024*1024)
    assert result.mounted and result.files==1 and result.bytes==7 and result.failure is None
    assert requests==[{"turn_id":"turn","generation":4,"entries":entries,
        "cache_max_bytes":1234567,"fetch_timeout_seconds":300,
        "mount_timeout_seconds":10,"fetch_concurrency":3,
        "fetch_chunk_bytes":2*1024*1024}]


@pytest.mark.parametrize(("status","detail","code"),[
    (404,None,ProjectFSErrorCode.UNSUPPORTED),
    (503,{"code":"projectfs_mount_unavailable","reason":"FUSE is unavailable",
        "retryable":False,"fallback_allowed":True},ProjectFSErrorCode.MOUNT_UNAVAILABLE),
])
async def test_runtime_projectfs_returns_only_explicit_eager_fallbacks(status,detail,code):
    body={} if detail is None else {"detail":detail}
    runtime=RuntimeClient(transport=httpx.MockTransport(
        lambda _request:httpx.Response(status,json=body)),request_retry_attempts=1)
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="http://runtime",metadata={})
    result=await runtime.configure_projectfs(sandbox,turn_id="turn",generation=1,
        entries=[],cache_max_bytes=1024*1024)
    assert result.mounted is False and result.failure.code==code
    assert result.failure.fallback_allowed is True


async def test_runtime_projectfs_rejects_nonfallback_and_malformed_failures():
    responses=iter([
        httpx.Response(409,json={"detail":{"code":"projectfs_manifest_invalid",
            "reason":"bad manifest","retryable":False,"fallback_allowed":False}}),
        httpx.Response(503,json={"detail":"raw provider detail"}),
    ])
    runtime=RuntimeClient(transport=httpx.MockTransport(lambda _request:next(responses)),
        request_retry_attempts=1)
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="http://runtime",metadata={})
    with pytest.raises(ProjectFSError,match="projectfs_manifest_invalid"):
        await runtime.configure_projectfs(sandbox,turn_id="turn",generation=1,
            entries=[],cache_max_bytes=1024*1024)
    with pytest.raises(ProjectFSError,match="projectfs_mount_unavailable") as malformed:
        await runtime.configure_projectfs(sandbox,turn_id="turn",generation=1,
            entries=[],cache_max_bytes=1024*1024)
    assert malformed.value.fallback_allowed is False


async def test_runtime_client_collects_and_acknowledges_projectfs_versions(tmp_path):
    payload=b"edited-version";digest=hashlib.sha256(payload).hexdigest();requests=[]
    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):yield payload
    row={"publish_id":"a"*32,"sequence":1,"turn_id":"turn",
        "source_path":"assets/a.txt","sha256":digest,"size":len(payload),"mime":"text/plain"}
    async def respond(request):
        requests.append((request.method,request.url.path))
        if request.url.path=="/v1/projectfs/seal":return httpx.Response(200,json={"items":[row]})
        if request.url.path=="/v1/projectfs/publishes":return httpx.Response(200,json={"items":[row]})
        if request.url.path.endswith("/content"):
            return httpx.Response(200,stream=Body(),headers={"content-length":str(len(payload)),
                "x-updream-project-file-sha256":digest})
        return httpx.Response(200,json={"acknowledged":True,"absent":False,
            "checkout_cleaned":True})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond),staging_root=tmp_path/"stage")
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="http://runtime",metadata={})
    assert await runtime.seal_projectfs(sandbox)==[row]
    assert await runtime.projectfs_publishes(sandbox)==[row]
    staged=await runtime.projectfs_publish_content(sandbox,row["publish_id"],maximum=1024)
    try:assert staged.path.read_bytes()==payload and staged.sha256==digest
    finally:staged.remove()
    assert (await runtime.acknowledge_projectfs_publish(sandbox,row["publish_id"],digest)
        )["checkout_cleaned"] is True
    assert requests==[("POST","/v1/projectfs/seal"),("GET","/v1/projectfs/publishes"),
        ("GET",f"/v1/projectfs/publishes/{'a'*32}/content"),
        ("POST",f"/v1/projectfs/publishes/{'a'*32}/ack")]


async def test_runtime_client_rejects_outputs_from_another_turn_batch():
    runtime=RuntimeClient(transport=httpx.MockTransport(lambda request:httpx.Response(200,
        json={"batch_id":"old-turn","items":[{"path":"stale.txt"}]})))
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",runtime_url="http://runtime",metadata={})
    with pytest.raises(ValueError,match="does not belong"):
        await runtime.artifacts(sandbox,"current-turn")


async def test_runtime_project_file_upload_streams_with_explicit_length():
    requests=[]
    def respond(request):requests.append(request);return httpx.Response(200,json={"ok":True})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="http://runtime",metadata={})
    async def content():
        yield b"first-";yield b"second"
    await runtime.put_project_file_stream(sandbox,"assets/inputs/report",content(),
        size=12,mime="application/octet-stream")
    assert requests[0].headers["content-length"]=="12"
    assert requests[0].url.params["size"]=="12"
    assert requests[0].content==b"first-second"


async def test_project_file_upload_recovers_lost_reply_with_identical_bytes(monkeypatch):
    requests=[]
    async def respond(request):
        body=await request.aread()
        requests.append((request.method,request.url.path,dict(request.url.params),body))
        if len(requests)==1:raise httpx.ReadError('reply lost after upload',request=request)
        return httpx.Response(200,json={'ok':True})
    original=httpx.AsyncClient
    transport=httpx.MockTransport(respond)
    # Exercise the current byte-upload path even before it honors the test transport.
    def client(**kwargs):
        kwargs['transport']=transport
        return original(**kwargs)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.httpx.AsyncClient',client)
    runtime=RuntimeClient(transport=transport)
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',runtime_url='http://runtime',metadata={})
    payload=b'immutable-project-file'*1024
    await runtime.put_project_file(sandbox,'artifacts/video.bin',payload,'application/octet-stream')
    assert len(requests)==2
    assert requests[0]==requests[1]==('PUT','/v1/project-files/file',
        {'path':'artifacts/video.bin','size':str(len(payload))},payload)


async def test_project_file_upload_does_not_retry_deterministic_rejection(monkeypatch):
    requests=[]
    def respond(request):
        requests.append(request)
        return httpx.Response(422,json={'detail':'invalid_project_path'})
    original=httpx.AsyncClient
    transport=httpx.MockTransport(respond)
    def client(**kwargs):
        kwargs['transport']=transport
        return original(**kwargs)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.httpx.AsyncClient',client)
    runtime=RuntimeClient(transport=transport)
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',runtime_url='http://runtime',metadata={})
    with pytest.raises(httpx.HTTPStatusError):
        await runtime.put_project_file(sandbox,'artifacts/rejected.bin',b'content','application/octet-stream')
    assert len(requests)==1


async def test_project_file_upload_retry_exhaustion_keeps_identical_body():
    requests=[]
    def respond(request):
        requests.append(request)
        raise httpx.ReadError('controlled lost reply',request=request)
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',runtime_url='http://runtime',metadata={})
    with pytest.raises(httpx.ReadError):
        await runtime.put_project_file(sandbox,'artifacts/file.bin',b'content','application/octet-stream')
    assert len(requests)==4
    assert all(r.method=='PUT' and r.url.path=='/v1/project-files/file' and
        r.content==b'content' for r in requests)


async def test_project_file_upload_cancellation_stops_retries():
    entered=asyncio.Event();requests=[]
    def respond(request):
        requests.append(request);entered.set()
        raise httpx.ReadError('controlled lost reply',request=request)
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='sandbox',harness=Harness.CODEX,image='image',runtime_url='http://runtime',metadata={})
    task=asyncio.create_task(runtime.put_project_file(
        sandbox,'artifacts/file.bin',b'content','application/octet-stream'))
    await asyncio.wait_for(entered.wait(),2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):await task
    assert len(requests)==1


async def test_runtime_auth_failure_forces_endpoint_refresh_on_next_operation():
    class Backend:
        def __init__(self):self.refresh=[]
        async def endpoint(self,sandbox,port,*,force_refresh=False):
            self.refresh.append(force_refresh)
            return SandboxEndpoint(f"http://runtime-{len(self.refresh)}")
    calls=0
    def respond(request):
        nonlocal calls
        calls+=1
        return (httpx.Response(401) if calls==1 else
            httpx.Response(200,json={"state":"running","last_sequence":0,"result":None}))
    backend=Backend();runtime=RuntimeClient(backend=backend,transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="http://runtime",metadata={})

    with pytest.raises(httpx.HTTPStatusError):
        await runtime.execution_status(sandbox,"execution")
    assert await runtime.execution_status(sandbox,"execution")=={
        "state":"running","last_sequence":0,"result":None}
    assert backend.refresh==[False,True]


async def test_runtime_terminal_protocol_uses_runtime_endpoint():
    class Backend:
        def __init__(self): self.ports=[]
        async def endpoint(self,sandbox,port,*,force_refresh=False):
            self.ports.append(port)
            return SandboxEndpoint("https://runtime.example/base",
                {"OPEN-SANDBOX-API-KEY":"secret"})
    requests=[]
    def respond(request):
        requests.append(request)
        if request.method=="POST":
            return httpx.Response(200,json={"session_id":"pty-one"})
        if request.method=="GET":
            return httpx.Response(200,json={"session_id":"pty-one","running":True})
        return httpx.Response(200,json={"deleted":True})
    backend=Backend();runtime=RuntimeClient(backend=backend,
        transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id="sandbox",harness=Harness.CODEX,image="image",
        runtime_url="",metadata={})

    assert (await runtime.create_terminal(sandbox,cwd="/workspace/project",
        command="/bin/bash"))["session_id"]=="pty-one"
    assert (await runtime.terminal_status(sandbox,"pty-one"))["running"] is True
    assert await runtime.delete_terminal(sandbox,"pty-one") is True
    ws_url,headers=await runtime.terminal_endpoint(sandbox,"pty-one",since=17)

    assert backend.ports==[8080,8080,8080,8080]
    assert [request.url.path for request in requests]==[
        "/base/v1/pty","/base/v1/pty/pty-one","/base/v1/pty/pty-one"]
    assert ws_url=="wss://runtime.example/base/v1/pty/pty-one/ws?since=17"
    assert headers["OPEN-SANDBOX-API-KEY"]=="secret"


async def test_runtime_configuration_retries_transient_proxy_startup_errors():
    requests = []

    def respond(request: httpx.Request):
        requests.append(request)
        if len(requests) < 3:
            return httpx.Response(502, text="runtime is starting")
        return httpx.Response(200, json={"configured": True})

    runtime = RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox = Sandbox(id="sandbox", harness=Harness.CLAUDE, image="image", runtime_url="http://runtime", metadata={})
    await runtime.inject(sandbox, capability_token="x" * 32, gateway_url="http://gateway:28600",
        proxy_url="http://proxy:28601", harness="claude", model="claude-opus-5-5",
        telemetry_metrics_enabled=True,stderr_log_max_bytes=-1,task_mode=True)

    assert len(requests) == 3
    payload=json.loads(requests[-1].content)
    assert payload["model"] == "claude-opus-5-5"
    assert payload["telemetry_metrics_enabled"] is True
    assert payload["stderr_log_max_bytes"]==-1
    assert payload["task_mode"] is True


async def test_child_runtime_configuration_uses_logical_protocol_identity():
    requests=[]
    def respond(request):requests.append(request);return httpx.Response(200,json={'configured':True})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='sandbox',harness=Harness.CLAUDE,image='image',runtime_url='http://runtime',
        metadata={},thread_id='child-job-'+'c'*32,turn_id='c'*32)
    await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway:28600',
        proxy_url='http://proxy:28601',harness='claude',model='claude-opus-5-5',
        child_mode=True,logical_thread_id='a'*32,logical_turn_id='b'*32,
        logical_job_id='c'*32)
    payload=json.loads(requests[-1].content)
    assert payload['thread_id']=='a'*32 and payload['turn_id']=='b'*32
    assert payload['job_id']=='c'*32


@pytest.mark.parametrize('inspection',[False,True])
async def test_runtime_configuration_installs_code_before_content_bundle(tmp_path,inspection):
    requests=[];code=b"code-bundle";content=b"content-bundle"
    code_digest=__import__('hashlib').sha256(code).hexdigest();content_digest=__import__('hashlib').sha256(content).hexdigest()
    code_dir=tmp_path/'code';content_dir=tmp_path/'content';code_dir.mkdir();content_dir.mkdir()
    (code_dir/(code_digest+'.tar')).write_bytes(code);(code_dir/(code_digest+'.sig')).write_bytes(b'code-signature')
    (content_dir/(content_digest+'.tar')).write_bytes(content);(content_dir/(content_digest+'.sig')).write_bytes(b'content-signature')
    def respond(request):
        requests.append((request.method,request.url.path))
        if request.method=='GET':return httpx.Response(200,json={'sha256':''})
        return httpx.Response(200,json={'sha256':code_digest if 'bootstrap' in request.url.path else content_digest})
    runtime=RuntimeClient(code_bundle_dir=code_dir,default_code_bundle_digest=code_digest,
        bundle_dir=content_dir,default_bundle_digest=content_digest,transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='i',runtime_url='http://runtime',metadata={})
    if inspection:
        await runtime.prepare(sandbox)
    else:
        await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway:28600',
            proxy_url='http://proxy:28601',harness='codex',model='gpt')
    assert requests == [('GET','/bootstrap/code-bundle'),('PUT','/bootstrap/code-bundle'),
        ('GET','/v1/runtime-bundle'),('PUT','/v1/runtime-bundle')]+([] if inspection else [('POST','/v1/configure')])


@pytest.mark.parametrize('failure',['transport','proxy'])
async def test_runtime_bundle_status_reads_retry_before_configuration(tmp_path,monkeypatch,failure):
    import hashlib
    from collections import Counter
    waits=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    digests={}
    for name in ['code','content']:
        directory=tmp_path/name;directory.mkdir();data=name.encode()
        digest=hashlib.sha256(data).hexdigest();digests[name]=digest
        (directory/(digest+'.tar')).write_bytes(data)
        (directory/(digest+'.sig')).write_bytes(b'signature')
    calls=Counter()
    def respond(request):
        key=(request.method,request.url.path);calls[key]+=1
        if request.method=='GET':
            if calls[key]==1:
                if failure=='transport':raise httpx.ConnectError('startup connection unavailable',request=request)
                return httpx.Response(503)
            return httpx.Response(200,json={'sha256':''})
        return httpx.Response(200,json={'configured':True})
    runtime=RuntimeClient(code_bundle_dir=tmp_path/'code',default_code_bundle_digest=digests['code'],
        bundle_dir=tmp_path/'content',default_bundle_digest=digests['content'],transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='i',runtime_url='http://runtime',metadata={})
    await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway',
        proxy_url='http://proxy',harness='codex',model='gpt')
    assert calls=={('GET','/bootstrap/code-bundle'):2,('PUT','/bootstrap/code-bundle'):1,
        ('GET','/v1/runtime-bundle'):2,('PUT','/v1/runtime-bundle'):1,('POST','/v1/configure'):1}
    assert waits==[1,1]


@pytest.mark.parametrize('status,expected_calls',[(403,1),(503,4)])
async def test_runtime_bundle_status_retry_is_bounded_and_rejects_permanent_errors(tmp_path,monkeypatch,status,expected_calls):
    import hashlib
    waits=[];calls=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    data=b'code';digest=hashlib.sha256(data).hexdigest()
    (tmp_path/(digest+'.tar')).write_bytes(data);(tmp_path/(digest+'.sig')).write_bytes(b'signature')
    def respond(request):calls.append((request.method,request.url.path));return httpx.Response(status)
    runtime=RuntimeClient(code_bundle_dir=tmp_path,default_code_bundle_digest=digest,
        transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='i',runtime_url='http://runtime',metadata={})
    with pytest.raises(httpx.HTTPStatusError):
        await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway',
            proxy_url='http://proxy',harness='codex',model='gpt')
    assert calls==[('GET','/bootstrap/code-bundle')]*expected_calls
    assert len(waits)==expected_calls-1


async def test_runtime_configuration_retries_transient_code_bundle_upload(tmp_path,monkeypatch):
    waits=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    code=b"code-bundle";digest=__import__('hashlib').sha256(code).hexdigest()
    root=tmp_path/'code';root.mkdir();(root/(digest+'.tar')).write_bytes(code)
    (root/(digest+'.sig')).write_bytes(b'signature')
    requests=[];puts=0
    def respond(request):
        nonlocal puts
        requests.append((request.method,request.url.path))
        if request.method=='GET':return httpx.Response(200,json={'sha256':''})
        if request.url.path=='/bootstrap/code-bundle':
            puts+=1
            if puts==1:return httpx.Response(503,text='runtime is starting')
            return httpx.Response(200,json={'sha256':digest})
        return httpx.Response(200,json={'configured':True})
    runtime=RuntimeClient(code_bundle_dir=root,default_code_bundle_digest=digest,
        transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='i',runtime_url='http://runtime',metadata={})

    await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway:28600',
        proxy_url='http://proxy:28601',harness='codex',model='gpt')

    assert puts==2 and waits==[1]
    assert requests[-1]==('POST','/v1/configure')


async def test_runtime_configuration_retries_child_start_timeout_conflict(tmp_path,monkeypatch):
    waits=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    code=b"code-bundle";digest=__import__('hashlib').sha256(code).hexdigest()
    root=tmp_path/'code';root.mkdir();(root/(digest+'.tar')).write_bytes(code)
    (root/(digest+'.sig')).write_bytes(b'signature')
    puts=0
    def respond(request):
        nonlocal puts
        if request.method=='GET':return httpx.Response(200,json={'sha256':''})
        if request.url.path=='/bootstrap/code-bundle':
            puts+=1
            if puts==1:return httpx.Response(409,json={'detail':'runtime_child_start_timeout'})
            return httpx.Response(200,json={'sha256':digest,'reused':True})
        return httpx.Response(200,json={'configured':True})
    runtime=RuntimeClient(code_bundle_dir=root,default_code_bundle_digest=digest,
        transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='i',runtime_url='http://runtime',metadata={})

    await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway:28600',
        proxy_url='http://proxy:28601',harness='codex',model='gpt')

    assert puts==2 and waits==[1]


async def test_runtime_configuration_does_not_retry_other_conflicts(tmp_path,monkeypatch):
    waits=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    code=b"code-bundle";digest=__import__('hashlib').sha256(code).hexdigest()
    root=tmp_path/'code';root.mkdir();(root/(digest+'.tar')).write_bytes(code)
    (root/(digest+'.sig')).write_bytes(b'signature');puts=0
    def respond(request):
        nonlocal puts
        if request.method=='GET':return httpx.Response(200,json={'sha256':''})
        puts+=1;return httpx.Response(409,json={'detail':'runtime_execution_active'})
    runtime=RuntimeClient(code_bundle_dir=root,default_code_bundle_digest=digest,
        transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='i',runtime_url='http://runtime',metadata={})

    with pytest.raises(httpx.HTTPStatusError):
        await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway:28600',
            proxy_url='http://proxy:28601',harness='codex',model='gpt')

    assert puts==1 and waits==[]


async def test_runtime_configure_uses_bounded_configured_backoff(monkeypatch):
    waits=[];calls=0
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    def respond(request):
        nonlocal calls;calls+=1
        return (httpx.Response(503,text='runtime is starting') if calls<3 else
            httpx.Response(200,json={'configured':True}))
    runtime=RuntimeClient(request_retry_attempts=3,request_retry_initial_delay_seconds=2,
        request_retry_backoff_multiplier=3,request_retry_max_delay_seconds=5,
        transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='i',runtime_url='http://runtime',metadata={})

    await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway:28600',
        proxy_url='http://proxy:28601',harness='codex',model='gpt')

    assert calls==3 and waits==[2,5]


async def test_runtime_configuration_does_not_retry_deterministic_bundle_rejection(tmp_path,monkeypatch):
    waits=[]
    async def no_wait(seconds):waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep',no_wait)
    code=b"code-bundle";digest=__import__('hashlib').sha256(code).hexdigest()
    root=tmp_path/'code';root.mkdir();(root/(digest+'.tar')).write_bytes(code)
    (root/(digest+'.sig')).write_bytes(b'signature')
    puts=0
    def respond(request):
        nonlocal puts
        if request.method=='GET':return httpx.Response(200,json={'sha256':''})
        puts+=1;return httpx.Response(400,text='signature invalid')
    runtime=RuntimeClient(code_bundle_dir=root,default_code_bundle_digest=digest,
        transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='i',runtime_url='http://runtime',metadata={})

    with pytest.raises(httpx.HTTPStatusError):
        await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway:28600',
            proxy_url='http://proxy:28601',harness='codex',model='gpt')

    assert puts==1 and waits==[]


async def test_runtime_client_ignores_transport_heartbeats():
    def respond(request: httpx.Request):
        return httpx.Response(200, text='{"type":"heartbeat"}\n{"type":"result","runtime_sequence":2,"result":{"status":"completed","native_thread_id":"native","input_ids":["initial"]}}\n')

    runtime = RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox = Sandbox(id="sandbox", harness=Harness.DEEPSEEK, image="image", runtime_url="http://runtime", metadata={})
    # Heartbeats have no journal sequence. The first event was already consumed.
    rows = [row async for row in runtime.run(sandbox, message="hello", attachments=[], native_thread_id="",
        reasoning_effort="high", after_sequence=1)]
    assert len(rows) == 1 and rows[0].status == "completed"


async def test_broken_runtime_stream_reattaches_without_resubmitting_input():
    requests = []
    def respond(request):
        requests.append(request)
        if request.method == 'POST':
            return httpx.Response(200, text='{"kind":"text_delta","payload":{"text":"hello"},"runtime_sequence":1}\n')
        if request.url.path.endswith('/events'):
            assert request.url.params['after'] == '1'
            return httpx.Response(200, text='{"kind":"text_delta","payload":{"text":"hello"},"runtime_sequence":1}\n{"type":"result","runtime_sequence":2,"result":{"status":"completed"}}\n')
        return httpx.Response(200, json={'state':'running','last_sequence':1,'result':None})
    runtime = RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox = Sandbox(id='s', harness=Harness.CODEX, image='i', runtime_url='http://runtime', metadata={})
    rows = [row async for row in runtime.run(sandbox, message='once', attachments=[],
        native_thread_id='', reasoning_effort='high', execution_id='execution-one')]
    assert len(rows) == 2 and rows[-1].status == 'completed'
    assert sum(r.method == 'POST' for r in requests) == 1


async def test_runtime_stream_recovery_is_bounded_and_never_replays_post(monkeypatch):
    import pytest
    from sandbox_harness.common.sandbox.runtime import (RuntimeStreamInterrupted)
    calls = []
    waits = []
    async def no_wait(seconds): waits.append(seconds)
    monkeypatch.setattr('sandbox_harness.common.sandbox.runtime.asyncio.sleep', no_wait)
    def respond(request):
        calls.append(request.method)
        return httpx.Response(200, text='') if request.method == 'POST' else httpx.Response(404)
    runtime = RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox = Sandbox(id='s', harness=Harness.CODEX, image='i', runtime_url='http://runtime', metadata={})
    with pytest.raises(RuntimeStreamInterrupted):
        _ = [row async for row in runtime.run(sandbox, message='once', attachments=[],
            native_thread_id='', reasoning_effort='high', execution_id='missing')]
    assert calls.count('POST') == 1 and calls.count('GET') == 8
    assert waits == [.5, 1, 2, 4, 4, 4, 4]


@pytest.mark.parametrize("invalid", [
    {"kind":"text_delta","payload":{"text":"skip"},"runtime_sequence":3},
    {"type":"result","runtime_sequence":3,"result":{"status":"completed"}},
    {"type":"result","runtime_sequence":True,"result":{"status":"completed"}},
    {"kind":"text_delta","payload":{"text":"missing"}},
    "broken",
])
async def test_stream_gap_requires_replay_from_last_contiguous_event(monkeypatch,invalid):
    reasons = []
    def capture(name, **fields):
        if name == "runtime.frame.invalid":
            reasons.append(fields["reason"])
    monkeypatch.setattr("sandbox_harness.common.sandbox.runtime.event", capture)
    calls=[]
    async def no_wait(_):
        pass
    monkeypatch.setattr("sandbox_harness.common.sandbox.runtime.asyncio.sleep",no_wait)
    first={"kind":"text_delta","payload":{"text":"one"},"runtime_sequence":1}
    second={"kind":"text_delta","payload":{"text":"two"},"runtime_sequence":2}
    terminal={"type":"result","runtime_sequence":3,"result":{"status":"completed"}}
    def respond(request):
        calls.append(request.method)
        if request.method=="POST":
            bad=json.dumps(invalid) if invalid!="broken" else "{"
            return httpx.Response(200,text=json.dumps(first)+"\n"+bad+"\n")
        assert request.url.path.endswith("/events") and request.url.params["after"]=="1"
        return httpx.Response(200,text="\n".join(map(json.dumps,[first,second,terminal]))+"\n")
    client=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id="s",harness=Harness.CODEX,image="i",runtime_url="http://runtime",metadata={})
    rows=[x async for x in client.run(sandbox,message="once",attachments=[],native_thread_id="",
        reasoning_effort="high",execution_id="gap-test")]
    assert [x.runtime_sequence for x in rows]==[1,2,3]
    assert [x.payload["text"] for x in rows[:-1]]==["one","two"]
    assert calls==["POST","GET"] and rows[-1].status=="completed"
    assert reasons == ["runtime_frame_json_invalid" if invalid == "broken" else
                       "runtime_frame_sequence_gap" if invalid.get("runtime_sequence") == 3 else
                       "runtime_frame_schema_invalid"]


async def test_unrecoverable_gap_fails_closed_without_terminal_or_post_replay(monkeypatch):
    from sandbox_harness.common.sandbox.runtime import RuntimeStreamInterrupted
    methods=[]
    async def no_wait(_):
        pass
    monkeypatch.setattr("sandbox_harness.common.sandbox.runtime.asyncio.sleep",no_wait)
    def respond(request):
        methods.append(request.method)
        if request.method=="GET":
            assert request.url.params["after"]=="0"
        return httpx.Response(200,text='{"type":"result","runtime_sequence":2,"result":{"status":"completed"}}\n')
    sandbox=Sandbox(id="s",harness=Harness.CODEX,image="i",runtime_url="http://runtime",metadata={})
    client=RuntimeClient(transport=httpx.MockTransport(respond),reattach_attempts=2)
    with pytest.raises(RuntimeStreamInterrupted):
        async for _ in client.run(sandbox,message="once",attachments=[],native_thread_id="",
                reasoning_effort="high",execution_id="gap-test"):
            pytest.fail("out-of-order completion must not enter the consumer")
    assert methods==["POST","GET"]


async def test_runtime_ndjson_preserves_unicode_separators_across_chunks():
    text = "甲\u2028乙\u2029丙\x85丁"
    event = {"kind":"tool_output","payload":{"text":text},"runtime_sequence":320}
    result = {"type":"result","runtime_sequence":321,"result":{"status":"completed"}}
    wire = (json.dumps(event,ensure_ascii=False)+"\r\n"+json.dumps(result)).encode()
    async def chunks():
        for byte in wire:
            yield bytes([byte])
    def respond(request):
        assert request.method == "GET" and request.url.params["after"] == "319"
        return httpx.Response(200,content=chunks())
    client = RuntimeClient(transport=httpx.MockTransport(respond),reattach_attempts=1)
    sandbox = Sandbox(id="s",harness=Harness.CODEX,image="i",runtime_url="http://runtime",metadata={})
    rows = [x async for x in client._execution_stream(sandbox,"execution",319)]
    assert rows[0].payload["text"] == text
    assert rows[1].status == "completed"


@pytest.mark.parametrize('suffix', [b'', b'\n'])
async def test_runtime_frame_limit_before_append(monkeypatch, suffix):
    from sandbox_harness.common.sandbox import runtime
    from sandbox_runtime import app
    assert runtime.RUNTIME_FRAME_BYTES == app.RUNTIME_FRAME_BYTES
    monkeypatch.setattr(runtime, 'RUNTIME_FRAME_BYTES', 6)

    async def chunks(extra):
        yield '甲'.encode()
        yield '乙'.encode() + extra + suffix

    assert [v async for v in runtime._ndjson_lines(chunks(b''))] == ['甲乙'.encode()]
    with pytest.raises(runtime.RuntimeFrameTooLarge):
        async for _ in runtime._ndjson_lines(chunks(b'x')):
            pytest.fail('oversize frame escaped')


@pytest.mark.parametrize("large",[False,True])
async def test_restore_refreshes_stale_route_without_changing_upload(tmp_path,monkeypatch,large):
    class Backend:
        def __init__(self):self.calls=[]
        async def endpoint(self,sandbox,port,*,force_refresh=False):
            self.calls.append(force_refresh)
            name="new" if force_refresh else "old"
            return SandboxEndpoint(url="http://"+name,headers={"x-route":name})
    backend=Backend()
    sandbox=Sandbox(id="restore",harness=Harness.CODEX,image="image",runtime_url="",metadata={})
    data=b"x"*(9*1024*1024 if large else 1024)
    store=ObjectStore(tmp_path/"objects")
    reference,digest=store.put(data)
    uploads=set()
    chunks={}
    async def respond(request):
        path=request.url.path
        assert request.headers["x-route"]==request.url.host
        if path.endswith("/uploads"):
            return httpx.Response(200,json={"epoch":"a"*32,"chunk_bytes":1024*1024})
        if large:uploads.add(path.split("/")[4])
        if request.method=="DELETE":return httpx.Response(204)
        if path.endswith("/commit"):
            assert request.url.params["sha256"]==digest
            return httpx.Response(200,json={"restored":True,"bytes":len(data),"sha256":digest})
        if large and "/chunks/" not in path:
            return httpx.Response(200,json={"chunk_bytes":1024*1024})
        body=await request.aread()
        if request.url.host=="old":return httpx.Response(503)
        offset=int(path.split("/")[-1]) if large else 0
        chunks[offset]=body
        return httpx.Response(200,json={"offset":offset,"bytes":len(body)})
    client=RuntimeClient(backend=backend,transport=httpx.MockTransport(respond),
        checkpoint_upload_concurrency=4,request_retry_attempts=2,request_retry_initial_delay_seconds=.1)
    await client.restore(sandbox,object_chunks(store,reference,maximum=len(data)),size=len(data))
    assert b"".join(chunks[n] for n in sorted(chunks))==data
    assert backend.calls==[False,True]
    if large:assert len(uploads)==1


async def test_rate_limited_checkpoint_waits_without_rotating_endpoint(tmp_path):
    calls=[]
    class Backend:
        async def endpoint(self,sandbox,port,*,force_refresh=False):
            calls.append(force_refresh)
            return SandboxEndpoint(url="http://runtime")
    bodies=[]
    async def respond(request):
        bodies.append(await request.aread())
        return httpx.Response(429 if len(bodies)==1 else 200)
    client=RuntimeClient(backend=Backend(),transport=httpx.MockTransport(respond),
        request_retry_attempts=2,request_retry_initial_delay_seconds=.1)
    sandbox=Sandbox(id="restore",harness=Harness.CODEX,image="image",runtime_url="",metadata={})
    store=ObjectStore(tmp_path/"objects")
    reference,_=store.put(b"checkpoint")
    await client.restore(sandbox,object_chunks(store,reference,maximum=10),size=10)
    assert calls==[False] and bodies==[b"checkpoint",b"checkpoint"]


@pytest.mark.parametrize('child,reviewer',[(True,True),(True,False),(False,True)])
async def test_only_reviewer_children_receive_review_instructions(child,reviewer):
    payloads=[]
    def respond(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200,json={'configured':True})
    runtime=RuntimeClient(transport=httpx.MockTransport(respond))
    sandbox=Sandbox(id='test',harness=Harness.CODEX,image='image',runtime_url='http://runtime',metadata={})
    await runtime.inject(sandbox,capability_token='x'*32,gateway_url='http://gateway',
        proxy_url='http://proxy',harness='codex',model='model',child_mode=child,reviewer_mode=reviewer)
    assert payloads[0].get('reviewer_mode',False)==(child and reviewer)


@pytest.mark.parametrize('mode,downloads',[('delta',1),('reordered',0),('bad-index',8),('missing',8),('tampered',8)])
async def test_checkpoint_reuses_only_verified_same_thread_ranges(tmp_path, mode, downloads):
    from contextlib import AsyncExitStack
    chunk=1024*1024
    source=[bytes([i])*chunk for i in range(8)]
    payload=b''.join(source)
    digest=hashlib.sha256(payload).hexdigest()
    hashes=[hashlib.sha256(block).hexdigest() for block in source]
    ranges=[];deleted=[];ticks=[]
    class Stream(httpx.AsyncByteStream):
        def __init__(self,body):self.body=body
        async def __aiter__(self):yield self.body
    async def base():
        if mode=='missing':raise OSError('fixture unavailable')
        if mode=='reordered':
            for part in reversed(source):yield part
            return
        for i,block in enumerate(source):
            yield b'z'*chunk if mode=='tampered' or i==3 else block
    async def progress(current,total):
        assert total==len(payload)
        ticks.append(current)
    def respond(request):
        if request.method=='POST':
            return httpx.Response(200,json={'snapshot_id':request.url.path.split('/')[-1],
                'size':len(payload),'sha256':digest,'chunk_bytes':chunk,
                'block_sha256':hashes if mode!='bad-index' else ['wrong']})
        if request.method=='DELETE':
            deleted.append(request.url.path)
            return httpx.Response(200,json={'deleted':True})
        first,last=map(int,request.headers['range'][6:].split('-'))
        ranges.append(first)
        return httpx.Response(206,headers={'content-range':f'bytes {first}-{last}/{len(payload)}',
            'x-checkpoint-sha256':digest},stream=Stream(payload[first:last+1]))
    runtime=RuntimeClient(transport=httpx.MockTransport(respond),staging_root=tmp_path/'stage')
    sandbox=Sandbox(id='s',harness=Harness.CODEX,image='image',runtime_url='http://runtime',metadata={})
    async with AsyncExitStack() as scope:
        staged=await runtime.checkpoint(sandbox,maximum=16*chunk,base=base(),progress=progress,scope=scope)
        try:
            assert staged.path.read_bytes()==payload
            assert len(ranges)==downloads and staged.reused_bytes==(8-downloads)*chunk
            assert ticks==[0,len(payload)] and not deleted
            if mode=='delta':assert ranges==[3*chunk]
        finally:
            staged.remove()
    assert len(deleted)==1 and deleted[0].endswith(staged.snapshot_id)
