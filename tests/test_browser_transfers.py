import hashlib
import io
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.services.api.transfers import Transfers


class Bucket:
    def __init__(self):
        self.parts = {}
        self.data = {}

    def create_multipart_upload(self, Key, **kw):
        self.parts[Key] = {}
        return {"UploadId": Key}

    def list_parts(self, Key, **kw):
        return {"Parts":[dict(PartNumber=i,Size=len(b),ETag=str(i)) for i,b in self.parts[Key].items()]}

    def upload_part(self, Key, PartNumber, Body, **kw):
        self.parts[Key][PartNumber] = Body

    def complete_multipart_upload(self, Key, **kw):
        self.data[Key] = b"".join(self.parts.pop(Key).values())

    def get_object(self, Key, **kw):
        return {"Body":io.BytesIO(self.data[Key])}

    def copy_object(self, Key, CopySource, **kw):
        self.data[Key] = self.data[CopySource["Key"]]

    def delete_object(self, Key, **kw):
        self.data.pop(Key,None)

    def abort_multipart_upload(self, Key, **kw):
        self.parts.pop(Key,None)


def test_resume_is_owner_bound_and_hash_checked(tmp_path, monkeypatch):
    cfg=Settings(data_root=tmp_path,browser_transfer_enabled=True)
    bucket=Bucket()
    store=SimpleNamespace(client=bucket,public_client=bucket,bucket="example",prefix="tmp",
        public_endpoint="https://example.org",_key=lambda digest:"objects/"+digest)
    def call(owner,action,data=b""):
        return Transfers(cfg,store).exchange(owner,digest,4,action,1,data,False)
    digest=hashlib.sha256(b"test").hexdigest()
    assert call("a","prepare")["done"]==[]
    call("a","part",b"test")
    assert call("b","prepare")["done"]==[]
    assert call("a","prepare")["done"]==[1]
    call("b","part",b"oops")
    with pytest.raises(HTTPException,match="upload_digest_mismatch"):
        call("b","complete")
    assert call("a","complete")==b"test"
    t=Transfers(cfg,store)
    url=t.download("a",SimpleNamespace(sha256=digest,object_ref="sha256:"+digest),"attachment","application/octet-stream")
    assert digest not in url
    assert len(bucket.data)==2
    future=time.time()+90000
    monkeypatch.setattr(time,"time",lambda:future)
    t.cleanup()
    assert bucket.data=={"objects/"+digest:b"test"}


def test_repeat_upload_is_owner_scoped_and_requires_live_object(tmp_path):
    from fastapi.testclient import TestClient
    from sandbox_harness.services.api.app import create_app
    from sandbox_harness.services.api.sessions import COOKIE, Sessions

    secret = "isolated-transfer-test-secret"
    app = create_app(Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///"+str(tmp_path/"transfer.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        session_signing_key=secret))
    sessions = Sessions(secret)
    first, second = sessions.resolve(None)[1], sessions.resolve(None)[1]
    data = b"\x00\x00\x00\x10ftypavif\x00\x00\x00\x00" + b"x" * 1048576
    digest = hashlib.sha256(data).hexdigest()
    with TestClient(app) as client:
        def owner(token):
            client.cookies.clear()
            client.cookies.set(COOKIE, token)

        def call(action, **extra):
            params = dict(digest=digest, size=len(data), name="renamed.jpg", mime="image/jpeg", reuse=1)
            return client.post("/api/uploads/"+action, params={**params, **extra})

        def thread():
            return client.post("/api/threads", json={"harness":"codex","model":"gpt-5.6"}).json()["id"]

        owner(first)
        uploaded = client.post("/api/uploads?name=original.jpg", content=data).json()
        assert call("prepare").json() == {"reusable": True}
        assert call("prepare",reuse=0).json() == {"fallback": True}
        assert call("complete",size=len(data)-1).json() == {"reusable": False}
        assert call("complete",digest="wrong").status_code == 422
        assert call("complete").json() == {**uploaded,"name":"renamed.jpg","mime":"image/avif"}
        target = thread()
        assert call("complete",thread_id=target).json()["path"] == "assets/renamed.jpg"
        owner(second)
        assert call("prepare").json() == {"fallback": True}
        assert call("complete").json() == {"reusable": False}
        assert call("complete",thread_id=target).status_code == 404
        source = thread()
        assert client.post(f"/api/threads/{source}/project-files?path=assets/original.jpg",content=data).is_success
        assert call("prepare").json() == {"reusable": True}
        copied = call("complete",thread_id=thread()).json()
        assert copied["sha256"] == digest
        assert client.post(f"/api/threads/{source}/project-files?path=assets/original.jpg",content=b"changed").is_success
        assert client.delete("/api/project-files/"+copied["id"]).is_success
        assert call("complete").json() == {"reusable": False}
        owner(first)
        app.state.objects.delete(uploaded["object_ref"])
        assert call("complete").json() == {"reusable": False}


def test_reuse_reads_only_a_bounded_prefix_on_s3(tmp_path):
    from sandbox_harness.common.storage.objects import S3ObjectStore
    from unittest.mock import Mock

    data = b"a" * 50000
    client = Mock()
    client.head_object.return_value = {"ContentLength":len(data)}
    client.get_object.return_value = {"Body":io.BytesIO(data[:4096])}
    objects = S3ObjectStore(bucket="fixture", prefix="test", client=client)
    transfer = Transfers(Settings(data_root=tmp_path), objects)
    digest = hashlib.sha256(data).hexdigest()
    assert transfer.reusable_header(digest,len(data)) == data[:4096]
    assert client.get_object.call_args.kwargs["Range"] == "bytes=0-4095"
    assert transfer.reusable_header(digest,len(data)+1) is None
    assert transfer.reusable_header(digest,len(data)-1) is None
    client.get_object.assert_called_once()
    client.copy_object.assert_not_called()
