from errno import ENOENT,ENOSYS,ENOTDIR,EROFS
import hashlib
import os

import pytest

from sandbox_runtime.projectfs import ProjectFS,ProjectFSCache,ProjectFSManifest
from sandbox_runtime.projectfs_fuse import ProjectFSFuseOperations


def filesystem(tmp_path):
    values={"assets/a.bin":b"abcdef","assets/nested/b.bin":b"nested",
        "artifacts/result.txt":b"result"};by_digest={hashlib.sha256(data).hexdigest():data
        for data in values.values()};rows=[]
    for index,(path,data) in enumerate(values.items()):
        digest=hashlib.sha256(data).hexdigest();rows.append({"id":str(index),"path":path,
            "object_ref":"sha256:"+digest,"sha256":digest,"size":len(data),"version":1})
    def fetch(entry,target):target.write_bytes(by_digest[entry.sha256])
    value=ProjectFS(ProjectFSCache(tmp_path/"cache",maximum_bytes=1000),tmp_path/"work",fetch)
    value.activate(ProjectFSManifest.parse("turn",1,rows));return value


def test_fuse_adapter_lists_without_hydration_and_reads_with_offsets(tmp_path):
    fs=filesystem(tmp_path);ops=ProjectFSFuseOperations(fs,"assets")
    assert ops("readdir","/",None)==[".","..","a.bin","nested"]
    assert ops.readdir("/nested",None)==[".","..","b.bin"]
    attributes=ops.getattr("/a.bin")
    assert attributes["st_size"]==6 and "st_mtime" in attributes
    assert not any(key.endswith("_ns") for key in attributes)
    assert not list((tmp_path/"cache"/"objects").glob("*/*"))
    handle=ops.open("/a.bin",os.O_RDONLY)
    assert ops.read("/a.bin",3,2,handle)==b"cde";assert ops.release("/a.bin",handle)==0
    with pytest.raises(OSError) as unsupported:ops("chmod","/a.bin",0o600)
    assert unsupported.value.errno==ENOSYS


def test_fuse_adapter_is_read_only_and_role_scoped(tmp_path):
    fs=filesystem(tmp_path);assets=ProjectFSFuseOperations(fs,"assets")
    artifacts=ProjectFSFuseOperations(fs,"artifacts")
    with pytest.raises(OSError) as error:assets.open("/a.bin",os.O_RDWR)
    assert error.value.errno==EROFS
    assert artifacts.readdir("/",None)==[".","..","result.txt"]
    with pytest.raises(OSError):assets.getattr("/result.txt")


def test_checkout_overlay_is_visible_through_fuse_path(tmp_path):
    fs=filesystem(tmp_path);ops=ProjectFSFuseOperations(fs,"assets")
    checkout=fs.checkout("assets/a.bin","edit","a.bin")
    open(checkout.work_path,"wb").write(b"changed-twice")
    assert ops.getattr("/a.bin")["st_size"]==13
    handle=ops.open("/a.bin",os.O_RDONLY)
    assert ops.read("/a.bin",100,0,handle)==b"changed-twice";ops.release("/a.bin",handle)


def test_fuse_readdir_distinguishes_missing_paths_from_regular_files(tmp_path):
    ops=ProjectFSFuseOperations(filesystem(tmp_path),"assets")
    with pytest.raises(OSError) as missing:ops.readdir("/missing",None)
    with pytest.raises(OSError) as regular:ops.readdir("/a.bin",None)
    assert missing.value.errno==ENOENT and regular.value.errno==ENOTDIR
