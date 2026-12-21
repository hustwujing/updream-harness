import hashlib
import os
from pathlib import Path
import threading

import pytest

from sandbox_harness.common.contracts.projectfs import ProjectFSError
from sandbox_runtime.projectfs import (ProjectFS,ProjectFSCache,ProjectFSManifest)


def manifest(digest,size,*,generation=1,version=3):
    return ProjectFSManifest.parse("turn",generation,[{"id":"file","path":"assets/source.bin",
        "object_ref":"sha256:"+digest,"sha256":digest,"size":size,
        "mime":"application/octet-stream","version":version}])


def test_lazy_read_hydrates_once_and_supports_seek(tmp_path):
    data=b"0123456789"*100;digest=hashlib.sha256(data).hexdigest();calls=[]
    def fetch(entry,target):calls.append(entry.path);target.write_bytes(data)
    fs=ProjectFS(ProjectFSCache(tmp_path/"cache",maximum_bytes=10_000),tmp_path/"work",fetch)
    fs.activate(manifest(digest,len(data)))
    assert fs.getattr("assets/source.bin")=={"size":len(data),"mode":0o100444,
        "mtime_ns":0,"overlay":False}
    assert calls==[]
    first=fs.open("assets/source.bin");assert fs.read(first.handle,7,13)==data[13:20]
    fs.release(first.handle);second=fs.open("assets/source.bin")
    assert fs.read(second.handle,20,900)==data[900:920];fs.release(second.handle)
    assert calls==["assets/source.bin"]


def test_cache_reports_hydration_and_later_hits_without_controlling_io(tmp_path):
    data=b'reported-content';digest=hashlib.sha256(data).hexdigest();events=[]
    def fetch(entry,target):target.write_bytes(data)
    fs=ProjectFS(ProjectFSCache(tmp_path/'cache',maximum_bytes=10_000),tmp_path/'work',
        fetch,report_access=lambda *value:events.append(value))
    fs.activate(manifest(digest,len(data)))
    first=fs.open('assets/source.bin');fs.release(first.handle)
    second=fs.open('assets/source.bin');fs.release(second.handle)
    assert [row[1] for row in events]==['started','finished','cache_hit']
    assert all(row[0].path=='assets/source.bin' for row in events)
    silent=ProjectFS(ProjectFSCache(tmp_path/'silent',maximum_bytes=10_000),
        tmp_path/'silent-work',fetch,report_access=lambda *_:(_ for _ in ()).throw(
            RuntimeError('progress unavailable')))
    silent.activate(manifest(digest,len(data)))
    opened=silent.open('assets/source.bin');assert silent.read(opened.handle,100,0)==data
    silent.release(opened.handle)


def test_concurrent_open_uses_one_fetch(tmp_path):
    data=b"x"*4096;digest=hashlib.sha256(data).hexdigest();barrier=threading.Barrier(2);calls=[]
    def fetch(entry,target):calls.append(entry.path);barrier.wait();target.write_bytes(data)
    fs=ProjectFS(ProjectFSCache(tmp_path/"cache",maximum_bytes=10_000),tmp_path/"work",fetch)
    fs.activate(manifest(digest,len(data)));handles=[]
    def run():
        value=fs.open("assets/source.bin");handles.append(value);assert fs.read(value.handle,1,0)==b"x"
    first=threading.Thread(target=run);second=threading.Thread(target=run)
    first.start();barrier.wait();second.start();first.join();second.join()
    for value in handles:fs.release(value.handle)
    assert calls==["assets/source.bin"]


def test_checkout_overlay_redirects_new_reads_but_keeps_old_handle(tmp_path):
    original=b"old-content";digest=hashlib.sha256(original).hexdigest();invalidated=[]
    def fetch(entry,target):target.write_bytes(original)
    fs=ProjectFS(ProjectFSCache(tmp_path/"cache",maximum_bytes=10_000),tmp_path/"work",fetch,
        invalidated.append);fs.activate(manifest(digest,len(original)))
    old=fs.open("assets/source.bin");checkout=fs.checkout("assets/source.bin","checkout-1","source.bin")
    Path(checkout.work_path).write_bytes(b"new-content-after-two-edits")
    current=fs.open("assets/source.bin")
    assert fs.read(old.handle,100,0)==original
    assert fs.read(current.handle,100,0)==b"new-content-after-two-edits"
    assert fs.getattr("assets/source.bin")["overlay"] is True
    assert invalidated[-1]=="assets/source.bin"
    fs.release(old.handle);fs.release(current.handle)
    with pytest.raises(PermissionError):fs.open("assets/source.bin",os.O_RDWR)


def test_new_turn_clears_overlay_and_uses_new_manifest(tmp_path):
    old=b"old";new=b"new";objects={hashlib.sha256(old).hexdigest():old,
        hashlib.sha256(new).hexdigest():new}
    def fetch(entry,target):target.write_bytes(objects[entry.sha256])
    fs=ProjectFS(ProjectFSCache(tmp_path/"cache",maximum_bytes=10_000),tmp_path/"work",fetch)
    old_digest=hashlib.sha256(old).hexdigest();new_digest=hashlib.sha256(new).hexdigest()
    fs.activate(manifest(old_digest,len(old),generation=1));checkout=fs.checkout(
        "assets/source.bin","checkout","source.bin");Path(checkout.work_path).write_bytes(b"work")
    fs.activate(manifest(new_digest,len(new),generation=2,version=4))
    handle=fs.open("assets/source.bin");assert fs.read(handle.handle,10,0)==new;fs.release(handle.handle)
    assert fs.getattr("assets/source.bin")["overlay"] is False


@pytest.mark.parametrize("received",[b"wrong",b"rig",b""])
def test_invalid_download_never_enters_cache(tmp_path,received):
    data=b"right";digest=hashlib.sha256(data).hexdigest()
    def fetch(entry,target):target.write_bytes(received)
    fs=ProjectFS(ProjectFSCache(tmp_path/"cache",maximum_bytes=10_000),tmp_path/"work",fetch)
    fs.activate(manifest(digest,len(data)))
    with pytest.raises(ProjectFSError,match="identity_mismatch") as failure:
        fs.open("assets/source.bin")
    assert failure.value.public()=={"code":"projectfs_object_identity_mismatch",
        "reason":"Project File content did not match its frozen size and SHA-256",
        "retryable":False,"fallback_allowed":False}
    assert not list((tmp_path/"cache"/"objects").glob("*/*"))


def test_manifest_rejects_unsafe_paths_and_object_identity():
    digest="a"*64
    for value in ({"path":"../secret","sha256":digest,"object_ref":"sha256:"+digest,"size":1},
            {"path":"assets/a","sha256":digest,"object_ref":"sha256:"+"b"*64,"size":1}):
        with pytest.raises(ProjectFSError,match="projectfs_manifest_invalid"):
            ProjectFSManifest.parse("turn",1,[value])
    with pytest.raises(ProjectFSError,match="projectfs_manifest_invalid"):
        ProjectFSManifest.parse("turn",1,[
            {"id":"one","path":"assets/conflict","sha256":digest,
                "object_ref":"sha256:"+digest,"size":1},
            {"id":"two","path":"assets/conflict/child","sha256":digest,
                "object_ref":"sha256:"+digest,"size":1}])


def test_cache_capacity_is_bounded_while_open_files_are_pinned(tmp_path):
    first=b"a"*8;second=b"b"*8;values={hashlib.sha256(first).hexdigest():first,
        hashlib.sha256(second).hexdigest():second}
    rows=[{"id":str(index),"path":f"assets/{index}.bin","object_ref":"sha256:"+digest,
        "sha256":digest,"size":len(data)} for index,(digest,data) in enumerate(values.items())]
    def fetch(entry,target):target.write_bytes(values[entry.sha256])
    fs=ProjectFS(ProjectFSCache(tmp_path/"cache",maximum_bytes=12),tmp_path/"work",fetch)
    fs.activate(ProjectFSManifest.parse("turn",1,rows));opened=fs.open("assets/0.bin")
    with pytest.raises(ProjectFSError,match="projectfs_cache_capacity_exceeded") as failure:
        fs.open("assets/1.bin")
    assert failure.value.retryable is True
    fs.release(opened.handle)
    second_open=fs.open("assets/1.bin");fs.release(second_open.handle)


def test_same_turn_generation_cannot_change_frozen_manifest(tmp_path):
    first=b"a";second=b"b"
    first_digest=hashlib.sha256(first).hexdigest();second_digest=hashlib.sha256(second).hexdigest()
    fs=ProjectFS(ProjectFSCache(tmp_path/"cache",maximum_bytes=10),tmp_path/"work",
        lambda *_:None)
    fs.activate(manifest(first_digest,1))
    with pytest.raises(ProjectFSError,match="projectfs_manifest_invalid"):
        fs.activate(manifest(second_digest,1))
