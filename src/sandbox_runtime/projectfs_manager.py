"""Lifecycle manager for the two ProjectFS FUSE mounts."""
from __future__ import annotations

import errno
from concurrent.futures import ThreadPoolExecutor
import http.client
import math
import os
from pathlib import Path,PurePosixPath
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import quote,urlsplit

from sandbox_harness.common.contracts.projectfs import (ProjectFSError,
    ProjectFSErrorCode,projectfs_error)
from .projectfs import ProjectFS,ProjectFSCache,ProjectFSManifest
from .projectfs_fuse import mount as fuse_mount


MAX_RANGES_PER_FILE=16


def _display_bytes(value:int)->str:
    if value>=1024*1024:return f"{value/1024/1024:.1f} MB"
    if value>=1024:return f"{value/1024:.1f} KB"
    return f"{value} B"


def projectfs_activity_events(entry,state:str,current:int,total:int,
                              chunks_current:int=0,chunks_total:int=0)->list[dict]:
    filename=PurePosixPath(entry.path).name
    if state=='cache_hit':description=f"{filename} · 缓存命中 · {_display_bytes(total)}"
    elif state=='started':description=f"{filename} · 准备加载 · 0 B/{_display_bytes(total)}"
    elif state=='finished':description=f"{filename} · 加载完成 · {_display_bytes(total)}"
    elif state=='failed':description=f"{filename} · 加载失败"
    else:
        chunks=(f" · {chunks_current}/{chunks_total} 分块" if chunks_total else "")
        description=(f"{filename} · {_display_bytes(current)}/{_display_bytes(total)}"+chunks)
    payload={"activity_id":"project-file-fetch:"+entry.project_file_id,
        "name":"按需加载项目文件","detail":{"description":description,
            "filename":filename,"bytes_current":max(0,int(current)),
            "bytes_total":max(0,int(total)),"chunks_current":max(0,int(chunks_current)),
            "chunks_total":max(0,int(chunks_total)),"cache_hit":state=='cache_hit'}}
    if state=='failed':payload['is_error']=True
    if state=='cache_hit':return [{"kind":"step_started","payload":payload},
        {"kind":"step_finished","payload":payload}]
    kind={'started':'step_started','finished':'step_finished','failed':'step_finished'}.get(
        state,'step_progress')
    return [{"kind":kind,"payload":payload}]


class GatewayProjectFileFetcher:
    def __init__(self,gateway_url,token_file,*,timeout_seconds:float=300,
                 concurrency:int=4,chunk_bytes:int=8*1024*1024,progress=None):
        self.gateway_url=gateway_url;self.token_file=token_file
        self.timeout_seconds=max(1,float(timeout_seconds))
        self.concurrency=max(1,min(16,int(concurrency)))
        self.chunk_bytes=max(1024*1024,min(64*1024*1024,int(chunk_bytes)))
        self.progress=progress or (lambda *_:None)
        self._workers=ThreadPoolExecutor(max_workers=self.concurrency,
            thread_name_prefix='projectfs-fetch')
        self._close_lock=threading.Lock();self._closed=False

    def close(self)->None:
        with self._close_lock:
            if self._closed:return
            self._closed=True
        self._workers.shutdown(wait=True,cancel_futures=True)

    @staticmethod
    def _pwrite(descriptor:int,data:bytes,offset:int)->None:
        view=memoryview(data)
        while view:
            written=os.pwrite(descriptor,view,offset)
            if written<=0:raise OSError(errno.EIO,"projectfs_range_write_failed")
            view=view[written:];offset+=written

    def ranges(self,size:int)->list[tuple[int,int]]:
        if size<=0:return []
        chunk_bytes=max(self.chunk_bytes,math.ceil(size/MAX_RANGES_PER_FILE))
        return [(start,min(start+chunk_bytes,size)-1)
            for start in range(0,size,chunk_bytes)]

    def __call__(self,entry,target:Path)->None:
        try:token=Path(self.token_file()).read_text().strip()
        except OSError as exc:
            raise projectfs_error(ProjectFSErrorCode.ACCESS_DENIED,
                "The current Turn has no readable Project File capability",retryable=True) from exc
        base=str(self.gateway_url()).rstrip("/");parsed=urlsplit(base)
        if (not token or parsed.scheme not in {"http","https"} or not parsed.netloc
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise projectfs_error(ProjectFSErrorCode.ACCESS_DENIED,
                "The current Turn has no valid Project File authority")
        url=base+"/v1/project-files/"+quote(entry.project_file_id,safe="")+"/content"
        try:
            with target.open("xb") as output:
                output.truncate(entry.size);output.flush();os.fsync(output.fileno())
            if not entry.size:return
            ranges=self.ranges(entry.size)
            downloaded=0;completed=0;progress_lock=threading.Lock()
            descriptor=os.open(target,os.O_WRONLY|os.O_NOFOLLOW)
            def fetch_range(value):
                nonlocal downloaded,completed
                start,end=value;expected=end-start+1
                request=urllib.request.Request(url,headers={"Authorization":"Bearer "+token,
                    "Range":f"bytes={start}-{end}"})
                with urllib.request.urlopen(request,timeout=self.timeout_seconds) as response:
                    try:declared=int(response.headers.get("Content-Length","-1"))
                    except ValueError:declared=-1
                    status=getattr(response,"status",None)
                    if (status!=206 or declared!=expected
                            or response.headers.get("Content-Range")!=f"bytes {start}-{end}/{entry.size}"
                            or response.headers.get("X-Updream-Project-File-Sha256")!=entry.sha256):
                        raise projectfs_error(ProjectFSErrorCode.OBJECT_IDENTITY_MISMATCH,
                            "Project File range did not match its frozen receipt")
                    offset=start;remaining=expected
                    while remaining:
                        data=response.read(min(1024*1024,remaining))
                        if not data:raise projectfs_error(
                            ProjectFSErrorCode.OBJECT_IDENTITY_MISMATCH,
                            "Project File range ended before its frozen size")
                        self._pwrite(descriptor,data,offset);offset+=len(data);remaining-=len(data)
                        with progress_lock:
                            downloaded+=len(data)
                            self.progress(entry,'progress',downloaded,entry.size,completed,len(ranges))
                with progress_lock:
                    completed+=1
                    self.progress(entry,'progress',downloaded,entry.size,completed,len(ranges))
            try:
                futures=[self._workers.submit(fetch_range,value) for value in ranges]
                for future in futures:future.result()
                os.fsync(descriptor)
            finally:os.close(descriptor)
        except ProjectFSError:raise
        except urllib.error.HTTPError as exc:
            if exc.code==401:
                raise projectfs_error(ProjectFSErrorCode.CAPABILITY_EXPIRED,
                    "Project File authorization expired; retry the current Turn",retryable=True) from exc
            if exc.code==403:
                raise projectfs_error(ProjectFSErrorCode.ACCESS_DENIED,
                    "The current Turn is not allowed to read this Project File") from exc
            if exc.code==404:
                raise projectfs_error(ProjectFSErrorCode.OBJECT_UNAVAILABLE,
                    "The frozen Project File is no longer available") from exc
            raise projectfs_error(ProjectFSErrorCode.OBJECT_UNAVAILABLE,
                "Project File content is temporarily unavailable",retryable=exc.code in {
                    408,409,425,429,500,502,503,504}) from exc
        except (urllib.error.URLError,http.client.IncompleteRead,socket.timeout,TimeoutError) as exc:
            raise projectfs_error(ProjectFSErrorCode.OBJECT_UNAVAILABLE,
                "Project File content is temporarily unreachable",retryable=True) from exc
        except OSError as exc:
            if exc.errno in {errno.ENOSPC,getattr(errno,"EDQUOT",122)}:
                raise projectfs_error(ProjectFSErrorCode.CACHE_CAPACITY_EXCEEDED,
                    "The sandbox has insufficient local Project File cache space",
                    retryable=True) from exc
            raise projectfs_error(ProjectFSErrorCode.OBJECT_UNAVAILABLE,
                "The sandbox could not store the Project File locally",retryable=True) from exc


class ProjectFSManager:
    def __init__(self,workspace:Path,*,maximum_cache_bytes:int,fetch,
                 mount_function=fuse_mount,is_mount=None,unmount=None,
                 mount_timeout_seconds:float=10,report_error=None,report_access=None):
        self.workspace=Path(workspace).resolve();self.cache=ProjectFSCache(
            self.workspace/"tmp"/"projectfs-cache",maximum_bytes=maximum_cache_bytes,
            boundary=self.workspace)
        self.projectfs=ProjectFS(self.cache,self.workspace/"project"/"work",fetch,
            report_error=report_error,report_access=report_access)
        self.fetch=fetch
        self.mount_function=mount_function;self.is_mount=is_mount or self._is_mount
        self.unmount=unmount or self._unmount;self.mount_timeout_seconds=max(1,mount_timeout_seconds)
        self.targets={role:self.workspace/"project"/role for role in ("assets","artifacts")}
        self._threads={};self._errors={};self._lock=threading.RLock()

    @staticmethod
    def _is_mount(path:Path)->bool:
        if os.path.ismount(path):return True
        target=str(Path(path).resolve()).replace(" ","\\040")
        try:
            return any(line.split()[4]==target for line in Path(
                "/proc/self/mountinfo").read_text().splitlines() if len(line.split())>4)
        except OSError:return False

    @staticmethod
    def _unmount(path:Path)->None:
        subprocess.run(["fusermount3","-u",str(path)],check=True,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,timeout=10)

    def _run_mount(self,role,target):
        try:self.mount_function(self.projectfs,role,str(target))
        except BaseException as exc:
            with self._lock:self._errors[role]=exc

    def _ensure_mounts(self)->None:
        for role,target in self.targets.items():
            if self.is_mount(target):continue
            with self._lock:self._errors.pop(role,None)
            target.mkdir(parents=True,exist_ok=True,mode=0o700)
            if any(target.iterdir()):
                raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                    "The Project File mount target contains existing materialized files",
                    fallback_allowed=True)
            thread=threading.Thread(target=self._run_mount,args=(role,target),daemon=True,
                name="projectfs-"+role);self._threads[role]=thread;thread.start()
        deadline=time.monotonic()+self.mount_timeout_seconds
        while time.monotonic()<deadline:
            with self._lock:
                if self._errors:
                    error=next(iter(self._errors.values()))
                    if isinstance(error,ProjectFSError):raise error
                    raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                        "The sandbox could not mount the Project File filesystem",
                        fallback_allowed=True) from error
            if all(self.is_mount(target) for target in self.targets.values()):return
            time.sleep(.05)
        raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
            "The sandbox timed out while mounting the Project File filesystem",
            retryable=True,fallback_allowed=True)

    def _stop_mounts(self,*,strict:bool)->None:
        failures=[]
        for target in self.targets.values():
            if self.is_mount(target):
                try:self.unmount(target)
                except Exception as exc:failures.append(exc)
        for thread in self._threads.values():thread.join(timeout=2)
        self._threads.clear()
        if failures and strict:
            raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                "The failed Project File mount could not be removed safely") from failures[0]

    def configure(self,turn_id:str,generation:int,entries:list[dict])->dict:
        manifest=ProjectFSManifest.parse(turn_id,generation,entries)
        try:self._ensure_mounts()
        except BaseException as exc:
            self._stop_mounts(strict=True)
            if isinstance(exc,ProjectFSError):raise
            raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                "The sandbox could not mount the Project File filesystem",
                fallback_allowed=True) from exc
        self.projectfs.activate(manifest)
        return {"mounted":True,"turn_id":turn_id,"generation":generation,"files":len(entries),
            "bytes":sum(entry.size for entry in manifest.entries.values())}

    def checkout(self,source_path:str,checkout_id:str,name:str)->dict:
        value=self.projectfs.checkout(source_path,checkout_id,name)
        return {"checkout_id":value.checkout_id,"source_path":value.source_path,
            "source_project_file_id":value.source_project_file_id,
            "source_version":value.source_version,"source_sha256":value.source_sha256,
            "path":value.work_path,"state":"clean"}

    def status(self)->dict:
        manifest=self.projectfs.manifest
        return {"active":True,"turn_id":manifest.turn_id,
            "generation":manifest.generation,"files":len(manifest.entries)}

    def stop(self)->None:
        self._stop_mounts(strict=False)
        close=getattr(self.fetch,'close',None)
        if close:close()

    def disable(self)->None:
        self._stop_mounts(strict=True)
        close=getattr(self.fetch,'close',None)
        if close:close()

