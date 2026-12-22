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
