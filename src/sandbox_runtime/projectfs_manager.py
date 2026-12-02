"""Lifecycle manager for the two ProjectFS FUSE mounts."""
from __future__ import annotations

import errno
import os
from pathlib import Path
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


class GatewayProjectFileFetcher:
    def __init__(self,gateway_url,token_file,*,timeout_seconds:float=300):
        self.gateway_url=gateway_url;self.token_file=token_file
        self.timeout_seconds=max(1,float(timeout_seconds))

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
        request=urllib.request.Request(base+"/v1/project-files/"+quote(
            entry.project_file_id,safe="")+"/content",headers={"Authorization":"Bearer "+token})
        try:
            with urllib.request.urlopen(request,timeout=self.timeout_seconds) as response:
                try:declared=int(response.headers.get("Content-Length","-1"))
                except ValueError:declared=-1
                if (response.headers.get("X-Updream-Project-File-Sha256")!=entry.sha256
                        or declared!=entry.size):
                    raise projectfs_error(ProjectFSErrorCode.OBJECT_IDENTITY_MISMATCH,
                        "Project File delivery did not match its frozen receipt")
                with target.open("xb") as output:
                    received=0
                    while True:
                        data=response.read(min(1024*1024,entry.size-received+1))
                        if not data:break
                        received+=len(data)
                        if received>entry.size:
                            raise projectfs_error(ProjectFSErrorCode.OBJECT_IDENTITY_MISMATCH,
                                "Project File delivery exceeded its frozen size")
                        output.write(data)
                    output.flush();os.fsync(output.fileno())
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
        except (urllib.error.URLError,socket.timeout,TimeoutError) as exc:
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
                 mount_timeout_seconds:float=10,report_error=None):
        self.workspace=Path(workspace).resolve();self.cache=ProjectFSCache(
            self.workspace/"tmp"/"projectfs-cache",maximum_bytes=maximum_cache_bytes,
            boundary=self.workspace)
        self.projectfs=ProjectFS(self.cache,self.workspace/"project"/"work",fetch,
            report_error=report_error)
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

    def disable(self)->None:
        self._stop_mounts(strict=True)

