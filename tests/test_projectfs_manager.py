from pathlib import Path
import hashlib
import io
import threading
import time

import pytest

from sandbox_harness.common.contracts.projectfs import ProjectFSError
from sandbox_runtime.projectfs import ProjectFileEntry
from sandbox_runtime.projectfs_manager import (GatewayProjectFileFetcher,ProjectFSManager,
    projectfs_activity_events)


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


def test_mountinfo_detects_a_mount_even_when_stat_cannot(monkeypatch,tmp_path):
    target=tmp_path/"workspace/project/assets";target.mkdir(parents=True)
    monkeypatch.setattr("sandbox_runtime.projectfs_manager.os.path.ismount",lambda _path:False)
    class MountInfo:
        def read_text(self):return f"1 0 0:1 / {target} rw - fuse projectfs rw\n"
    original=Path
    monkeypatch.setattr("sandbox_runtime.projectfs_manager.Path",
        lambda value:MountInfo() if str(value)=="/proc/self/mountinfo" else original(value))
    assert ProjectFSManager._is_mount(target) is True


def test_gateway_fetcher_uses_parallel_verified_ranges(monkeypatch,tmp_path):
    data=(b'0123456789abcdef'*1024*1024)[:10*1024*1024]
    digest=hashlib.sha256(data).hexdigest();entry=ProjectFileEntry(
        'artifacts/video.mp4','sha256:'+digest,digest,len(data),'video/mp4','file',1)
    active=0;maximum=0;ranges=[];lock=threading.Lock();progress=[]
    class Response:
        def __init__(self,start,end):
            self.start=start;self.end=end;self.body=io.BytesIO(data[start:end+1]);self.status=206
            self.headers={'Content-Length':str(end-start+1),
                'Content-Range':f'bytes {start}-{end}/{len(data)}',
                'X-Updream-Project-File-Sha256':digest}
        def __enter__(self):
            nonlocal active,maximum
            with lock:active+=1;maximum=max(maximum,active)
            time.sleep(.01);return self
        def __exit__(self,*_):
            nonlocal active
            with lock:active-=1
        def read(self,size=-1):return self.body.read(size)
    def urlopen(request,timeout):
        value=request.headers['Range'];start,end=map(int,value.removeprefix('bytes=').split('-'))
        ranges.append((start,end));return Response(start,end)
    monkeypatch.setattr('sandbox_runtime.projectfs_manager.urllib.request.urlopen',urlopen)
    token=tmp_path/'token';token.write_text('capability')
    target=tmp_path/'video.part'
    fetch=GatewayProjectFileFetcher(lambda:'http://gateway',lambda:str(token),
        concurrency=3,chunk_bytes=2*1024*1024,progress=lambda *value:progress.append(value))
    fetch(entry,target)
    assert target.read_bytes()==data and maximum>=2
    assert sorted(ranges)==[(offset,min(offset+2*1024*1024,len(data))-1)
        for offset in range(0,len(data),2*1024*1024)]
    assert progress[-1][1]=='progress' and progress[-1][2]==len(data)


def test_gateway_fetcher_bounds_range_requests_per_file(tmp_path):
    token=tmp_path/'token';token.write_text('capability')
    fetch=GatewayProjectFileFetcher(lambda:'http://gateway',lambda:str(token),
        concurrency=4,chunk_bytes=1024*1024)
    ranges=fetch.ranges(128*1024*1024)
    assert len(ranges)==16 and ranges[0][0]==0 and ranges[-1][1]==128*1024*1024-1
    assert all(left[1]+1==right[0] for left,right in zip(ranges,ranges[1:]))


def test_gateway_fetcher_bounds_parallelism_across_concurrent_files(monkeypatch,tmp_path):
    payloads={identity:(identity.encode()*1024*1024)[:4*1024*1024]
        for identity in ('file-a','file-b')}
    entries={identity:ProjectFileEntry('artifacts/'+identity+'.bin',
        'sha256:'+hashlib.sha256(data).hexdigest(),hashlib.sha256(data).hexdigest(),
        len(data),'application/octet-stream',identity,1)
        for identity,data in payloads.items()}
    active=0;maximum=0;worker_names=set();lock=threading.Lock()
    class Response:
        def __init__(self,identity,start,end):
            data=payloads[identity];self.body=io.BytesIO(data[start:end+1]);self.status=206
            self.headers={'Content-Length':str(end-start+1),
                'Content-Range':f'bytes {start}-{end}/{len(data)}',
                'X-Updream-Project-File-Sha256':entries[identity].sha256}
        def __enter__(self):
            nonlocal active,maximum
            with lock:
                active+=1;maximum=max(maximum,active);worker_names.add(threading.current_thread().name)
            time.sleep(.02);return self
        def __exit__(self,*_):
            nonlocal active
            with lock:active-=1
        def read(self,size=-1):return self.body.read(size)
    def urlopen(request,timeout):
        identity=request.full_url.split('/v1/project-files/',1)[1].split('/',1)[0]
        start,end=map(int,request.headers['Range'].removeprefix('bytes=').split('-'))
        return Response(identity,start,end)
    monkeypatch.setattr('sandbox_runtime.projectfs_manager.urllib.request.urlopen',urlopen)
    token=tmp_path/'token';token.write_text('capability')
    fetch=GatewayProjectFileFetcher(lambda:'http://gateway',lambda:str(token),
        concurrency=3,chunk_bytes=1024*1024)
    threads=[threading.Thread(target=fetch,args=(entry,tmp_path/(identity+'.part')))
        for identity,entry in entries.items()]
    for thread in threads:thread.start()
    for thread in threads:thread.join()
    fetch.close()
    assert maximum==3 and len(worker_names)<=3
    assert all((tmp_path/(identity+'.part')).read_bytes()==payloads[identity]
        for identity in payloads)


def test_projectfs_activity_events_are_content_free_and_stable():
    entry=ProjectFileEntry('artifacts/video.mp4','sha256:'+'a'*64,'a'*64,10_000,
        'video/mp4','file-1',2)
    started=projectfs_activity_events(entry,'started',0,10_000,0,3)
    progress=projectfs_activity_events(entry,'progress',4_000,10_000,1,3)
    cached=projectfs_activity_events(entry,'cache_hit',10_000,10_000,3,3)
    finished=projectfs_activity_events(entry,'finished',10_000,10_000,3,3)
    assert [row['kind'] for row in started+progress+finished]==[
        'step_started','step_progress','step_finished']
    assert [row['kind'] for row in cached]==['step_started','step_finished']
    assert all(row['payload']['activity_id']=='project-file-fetch:file-1'
        for row in started+progress+cached+finished)
    encoded=str(started+progress+cached+finished)
    assert 'sha256:' not in encoded and 'http://' not in encoded
    assert 'video.mp4' in encoded and '4000' in encoded
