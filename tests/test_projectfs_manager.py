from pathlib import Path
import hashlib
import threading

import pytest

from sandbox_harness.common.contracts.projectfs import ProjectFSError
from sandbox_runtime.projectfs_manager import ProjectFSManager


class Mounts:
    def __init__(self):self.values=set();self.stop=threading.Event()
    def mount(self,projectfs,role,target):
        self.values.add(str(target));self.stop.wait(2)
    def mounted(self,target):return str(target) in self.values
    def unmount(self,target):self.values.discard(str(target));self.stop.set()


def test_manager_mounts_activates_checkouts_and_unmounts(tmp_path):
    data=b"project";digest=hashlib.sha256(data).hexdigest();mounts=Mounts()
    def fetch(entry,target):target.write_bytes(data)
    manager=ProjectFSManager(tmp_path/"workspace",maximum_cache_bytes=1024*1024,fetch=fetch,
        mount_function=mounts.mount,is_mount=mounts.mounted,unmount=mounts.unmount)
    result=manager.configure("turn",1,[{"id":"file","path":"assets/a.bin",
        "object_ref":"sha256:"+digest,"sha256":digest,"size":len(data),"version":2}])
    assert result=={"mounted":True,"turn_id":"turn","generation":1,"files":1,"bytes":7}
    checkout=manager.checkout("assets/a.bin","checkout","a.bin")
    assert Path(checkout["path"]).read_bytes()==data and checkout["source_version"]==2
    manager.stop();assert not mounts.values


def test_manager_rejects_nonempty_mount_target(tmp_path):
    mounts=Mounts();workspace=tmp_path/"workspace";(workspace/"project"/"assets").mkdir(parents=True)
    (workspace/"project"/"assets"/"existing").write_text("x")
    manager=ProjectFSManager(workspace,maximum_cache_bytes=1024*1024,
        fetch=lambda *_:None,mount_function=mounts.mount,is_mount=mounts.mounted,
        unmount=mounts.unmount,mount_timeout_seconds=1)
    with pytest.raises(ProjectFSError,match="projectfs_mount_unavailable") as failure:
        manager.configure("turn",1,[])
    assert failure.value.fallback_allowed is True
