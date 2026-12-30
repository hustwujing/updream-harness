"""Disposable transfer sessions shared by API replicas on one filesystem."""
import asyncio
import fcntl
import hashlib
import json
import os
import re
from urllib.parse import quote
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import HTTPException
from sandbox_harness.common.observability.observability import event
from sandbox_harness.common.storage.directories import ensure_private_directory


def missing(exc):
    return getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode") == 404


class Transfers:
    def __init__(self, settings, objects):
        self.cfg = settings
        self.store = objects
        self.root = settings.data_root / "tmp" / "browser-transfers"
        self.part = settings.browser_part_mib * 1024**2

    def available(self):
        return self.cfg.browser_transfer_enabled and hasattr(self.store, "public_client")

    @contextmanager
    def lock(self, identity):
        ensure_private_directory(self.root, boundary=self.cfg.data_root)
        with (self.root / (identity[:3] + ".lock")).open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise HTTPException(429, "request_capacity_exhausted", headers={"Retry-After":"1"})
            yield self.root / (identity + ".json")

    def save(self, path, value):
        with NamedTemporaryFile(dir=self.root, mode="w", delete=False) as out:
            json.dump(value, out)
        os.replace(out.name, path)

    def target(self, key):
        return dict(Bucket=self.store.bucket, Key=key)

    def retire(self, path, state):
        client = self.store.client
        target = self.target(state["key"])
        if state.get("mid"):
            try:
                client.abort_multipart_upload(**target, UploadId=state["mid"])
            except Exception as exc:
                if not missing(exc):
                    raise
        client.delete_object(**target)
        path.unlink(missing_ok=True)

    def cleanup(self):
        if not self.root.exists():
            return
        ensure_private_directory(self.root, boundary=self.cfg.data_root)
        for path in self.root.glob("*.json"):
            if not re.fullmatch("[a-f0-9]{64}", path.stem):
                continue
            try:
                with self.lock(path.stem):
                    state = json.loads(path.read_text())
                    if state["expires"] < time.time():
                        self.retire(path, state)
            except Exception as exc:
                event("transfer.retirement.deferred",level=30,exc=exc)
                continue

    async def sweeper(self):
        while True:
            await asyncio.sleep(600)
            await asyncio.to_thread(self.cleanup)

    def public_url(self, key):
        return self.store.public_endpoint + "/" + quote(self.store.bucket,safe="") + "/" + quote(key,safe="/")

    def download(self, owner, value, disposition, mime):
        if value.object_ref != "sha256:" + value.sha256:
            raise ValueError("download_object_identity_mismatch")
        identity = hashlib.sha256(json.dumps(["download",owner,value.sha256,disposition,mime]).encode()).hexdigest()
        with self.lock(identity) as path:
            if path.exists():
                state = json.loads(path.read_text())
                if state["expires"] > time.time() + 300:
                    return self.public_url(state["key"])
                self.retire(path, state)
            key = self.store.prefix + "/browser-download/" + uuid.uuid4().hex
            self.store.client.copy_object(**self.target(key),
                CopySource=self.target(self.store._key(value.sha256)), MetadataDirective="REPLACE",
                ContentType=mime, ContentDisposition=disposition, CacheControl="private, no-store")
            self.save(path, dict(key=key, expires=time.time()+self.cfg.browser_transfer_ttl_seconds))
            return self.public_url(key)

    def reusable_header(self, digest: str, size: int) -> bytes | None:
        # iter_bytes checks actual object size against maximum before reading.
        # Check equality too: a truncated object must not yield a receipt.
        reference = "sha256:" + digest
        try:
            if self.store.size(reference, maximum=size) != size:
                return None
            return b"".join(self.store.iter_bytes(reference, maximum=size, end=min(size, 4096)-1))
        except (FileNotFoundError, ValueError):
            return None
        except Exception as exc:
            if missing(exc):
                return None
            raise

    def exchange(self, owner, digest, size, action, number, data, direct):
        if not self.available():
            if action == "prepare":
                return {"fallback": True}
            raise HTTPException(409,"upload_session_missing")
        if not re.fullmatch("[a-f0-9]{64}", digest) or not 0 < size <= self.cfg.max_attachment_bytes:
            raise HTTPException(422, "invalid_upload")
        identity = hashlib.sha256(json.dumps(["upload", owner, digest, size, self.part]).encode()).hexdigest()
        with self.lock(identity) as path:
            state = json.loads(path.read_text()) if path.exists() else None
            if state and state["expires"] <= time.time():
                self.retire(path, state)
                state = None
            client = self.store.client
            if not state:
                if action != "prepare":
                    raise HTTPException(409,"upload_session_missing")
                key = self.store.prefix + "/browser-upload/" + uuid.uuid4().hex
                mid = client.create_multipart_upload(**self.target(key), ContentType="application/octet-stream")["UploadId"]
                state = dict(key=key,mid=mid,expires=time.time()+self.cfg.browser_transfer_ttl_seconds)
                self.save(path,state)
            target = self.target(state["key"])
            count = (size + self.part - 1)//self.part
            if not state.get("mid"):
                if action == "prepare":
                    return dict(part_size=self.part,done=list(range(1,count+1)),urls={})
                if action != "complete":
                    raise HTTPException(409,"upload_already_completed")
            else:
                upload = dict(**target,UploadId=state["mid"])
                if action == "part":
                    if not 1 <= number <= count or len(data) != min(self.part,size-(number-1)*self.part):
                        raise HTTPException(422,"invalid_upload_part")
                    client.upload_part(**upload, PartNumber=number, Body=data)
                    return {"part":number}
                try:
                    listing = client.list_parts(**upload,MaxParts=1000)
                except Exception as exc:
                    if not missing(exc):
                        raise
                    try:
                        client.head_object(**target)
                    except Exception as head:
                        if not missing(head):
                            raise
                        path.unlink(missing_ok=True)
                        raise HTTPException(409,"upload_session_missing")
                    state.pop("mid")
                    self.save(path,state)
                    listing = {}
                parts = {x["PartNumber"]:x["ETag"] for x in listing.get("Parts",[])
                         if 1 <= x["PartNumber"] <= count and x["Size"] == min(self.part,size-(x["PartNumber"]-1)*self.part)}
                if action == "prepare":
                    urls = {}
                    if direct and state.get("mid"):
                        for n in range(1,count+1):
                            if n not in parts:
                                params = dict(**upload,PartNumber=n,ContentLength=min(self.part,size-(n-1)*self.part))
                                urls[n] = self.store.public_client.generate_presigned_url("upload_part",
                                    Params=params,ExpiresIn=1800)
                    return dict(part_size=self.part, done=sorted(parts) if state.get("mid") else list(range(1,count+1)),urls=urls)
                if action != "complete":
                    raise HTTPException(422,"invalid_upload")
                if state.get("mid"):
                    if len(parts)!=count:
                        raise HTTPException(409,"upload_incomplete")
                    client.complete_multipart_upload(**upload,MultipartUpload={"Parts":[
                        dict(PartNumber=n,ETag=parts[n]) for n in sorted(parts)]})
                    state.pop("mid")
                    self.save(path,state)
            # Hash real bytes, never trust a browser-provided digest or multipart ETag.
            body = client.get_object(**target)["Body"]
            h = hashlib.sha256()
            actual = 0
            head = b""
            try:
                while block := body.read(1024**2):
                    if not head:
                        head = block[:4096]
                    actual += len(block)
                    if actual > size:
                        break
                    h.update(block)
            finally:
                body.close()
            if actual!=size or h.hexdigest()!=digest:
                self.retire(path,state)
                raise HTTPException(422,"upload_digest_mismatch")
            client.copy_object(**self.target(self.store._key(digest)),CopySource=target,
                               MetadataDirective="REPLACE",ContentType="application/octet-stream")
            self.retire(path,state)
            return head
