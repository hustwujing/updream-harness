"""Read-only lazy Project File view with explicit editable checkout overlays."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import threading
import time
from typing import Callable, Iterable

from sandbox_harness.common.contracts.projectfs import (ProjectFSError,
    ProjectFSErrorCode,projectfs_error)


_DIGEST=re.compile(r"^[0-9a-f]{64}$")
_ROLES=frozenset({"assets","artifacts"})


def private_directory(path:Path,*,boundary:Path)->Path:
    boundary=Path(boundary).resolve();path=Path(path)
    path.mkdir(parents=True,exist_ok=True,mode=0o700);resolved=path.resolve()
    if (not resolved.is_relative_to(boundary) or path.is_symlink() or not path.is_dir()
            or path.stat().st_uid!=os.geteuid() or not os.access(path,os.R_OK|os.W_OK|os.X_OK)):
        raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
            "A Project File writable directory failed its ownership or path boundary check")
    return resolved


@dataclass(frozen=True)
class ProjectFileEntry:
    path:str
    object_ref:str
    sha256:str
    size:int
    mime:str="application/octet-stream"
    project_file_id:str=""
    version:int=0

    @classmethod
    def parse(cls,value:dict)->"ProjectFileEntry":
        path=str(value.get("path") or "")
        pure=PurePosixPath(path)
        digest=str(value.get("sha256") or "")
        size=value.get("size")
        if (not path or pure.is_absolute() or ".." in pure.parts or len(pure.parts)<2
                or pure.parts[0] not in _ROLES or any(not part for part in pure.parts)
                or not _DIGEST.fullmatch(digest) or value.get("object_ref")!="sha256:"+digest
                or not isinstance(size,int) or size<0
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}",str(
                    value.get("project_file_id") or value.get("id") or ""))):
            raise projectfs_error(ProjectFSErrorCode.MANIFEST_INVALID,
                "The frozen Project File manifest contains an invalid entry")
        return cls(path=pure.as_posix(),object_ref="sha256:"+digest,sha256=digest,size=size,
            mime=str(value.get("mime") or "application/octet-stream"),
            project_file_id=str(value.get("project_file_id") or value.get("id") or ""),
            version=int(value.get("version") or 0))


@dataclass(frozen=True)
class ProjectFSManifest:
    turn_id:str
    generation:int
    entries:dict[str,ProjectFileEntry]

    @classmethod
    def parse(cls,turn_id:str,generation:int,values:Iterable[dict])->"ProjectFSManifest":
        if not turn_id or generation<1:
            raise projectfs_error(ProjectFSErrorCode.MANIFEST_INVALID,
                "The frozen Project File manifest identity is invalid")
        entries={}
        for value in values:
            entry=ProjectFileEntry.parse(value)
            if entry.path in entries:
                raise projectfs_error(ProjectFSErrorCode.MANIFEST_INVALID,
                    "The frozen Project File manifest contains a duplicate path")
            entries[entry.path]=entry
        for path in entries:
            parent=PurePosixPath(path).parent
            while len(parent.parts)>1:
                if parent.as_posix() in entries:
                    raise projectfs_error(ProjectFSErrorCode.MANIFEST_INVALID,
                        "A Project File path conflicts with a directory in the frozen manifest")
                parent=parent.parent
        return cls(turn_id,generation,entries)


@dataclass(frozen=True)
class Checkout:
    checkout_id:str
    source_path:str
    work_path:str
    source_project_file_id:str
    source_version:int
    source_sha256:str


@dataclass
class OpenFile:
    handle:int
    path:str
    local_path:Path
    digest:str
    overlay:bool
    descriptor:int


class ProjectFSCache:
    def __init__(self,root:Path,*,maximum_bytes:int,boundary:Path|None=None):
        base=Path(boundary or Path(root).parent).resolve()
        self.root=private_directory(root,boundary=base)
        self.objects=private_directory(self.root/"objects",boundary=self.root)
        self.staging=private_directory(self.root/"staging",boundary=self.root)
        for stale in self.staging.iterdir():
            if stale.is_file() or stale.is_symlink():stale.unlink(missing_ok=True)
            else:raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
                "The Project File staging directory contains an unexpected entry")
        self.maximum_bytes=max(1,int(maximum_bytes))
        self._condition=threading.Condition();self._fetching=set();self._references={}
        self._reservations:dict[str,int]={}

    def _target(self,digest:str)->Path:
        if not _DIGEST.fullmatch(digest):raise ValueError("projectfs_digest_invalid")
        target=(self.objects/digest[:2]/digest[2:]).resolve()
        if not target.is_relative_to(self.objects):raise ValueError("projectfs_cache_path_invalid")
        return target

    @staticmethod
    def _verify(path:Path,entry:ProjectFileEntry)->bool:
        if not path.is_file() or path.is_symlink() or path.stat().st_size!=entry.size:return False
        with path.open("rb") as stream:return hashlib.file_digest(stream,"sha256").hexdigest()==entry.sha256

    def _reserve_locked(self,entry:ProjectFileEntry)->None:
        if entry.size>self.maximum_bytes:
            raise projectfs_error(ProjectFSErrorCode.CACHE_CAPACITY_EXCEEDED,
                "The Project File is larger than the configured local cache capacity")
        values=[];total=sum(self._reservations.values())
        for path in self.objects.glob("*/*"):
            if not path.is_file() or path.is_symlink():continue
            info=path.stat();digest=path.parent.name+path.name
            if digest not in self._reservations:total+=info.st_size
            values.append((info.st_atime_ns,path,info.st_size,digest))
        for _,path,size,digest in sorted(values):
            if total+entry.size<=self.maximum_bytes:break
            if self._references.get(digest) or digest in self._fetching:continue
            path.unlink(missing_ok=True);total-=size
            try:path.parent.rmdir()
            except OSError:pass
        if total+entry.size>self.maximum_bytes:
            raise projectfs_error(ProjectFSErrorCode.CACHE_CAPACITY_EXCEEDED,
                "The Project File cache is full while files are still in use",retryable=True)
        self._reservations[entry.sha256]=entry.size

    @staticmethod
    def _report(callback,entry,state,current,total,chunks_current=0,chunks_total=0)->None:
        if callback is None:return
        try:callback(entry,state,current,total,chunks_current,chunks_total)
        except Exception:pass

    def acquire(self,entry:ProjectFileEntry,fetch:Callable[[ProjectFileEntry,Path],None],
                report=None)->Path:
        target=self._target(entry.sha256)
        with self._condition:
            while entry.sha256 in self._fetching:self._condition.wait()
            if self._verify(target,entry):
                self._references[entry.sha256]=self._references.get(entry.sha256,0)+1
                os.utime(target,None);self._report(
                    report,entry,'cache_hit',entry.size,entry.size);return target
            self._reserve_locked(entry)
            self._fetching.add(entry.sha256)
        temporary=self.staging/(entry.sha256+"."+str(os.getpid())+"."+str(threading.get_ident())+".part")
        try:
            self._report(report,entry,'started',0,entry.size)
            temporary.unlink(missing_ok=True);fetch(entry,temporary)
            if not self._verify(temporary,entry):
                raise projectfs_error(ProjectFSErrorCode.OBJECT_IDENTITY_MISMATCH,
                    "Project File content did not match its frozen size and SHA-256")
            target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            try:os.chmod(temporary,0o400);os.replace(temporary,target)
            except OSError:
                if not self._verify(target,entry):raise
            with self._condition:
                self._references[entry.sha256]=self._references.get(entry.sha256,0)+1
            os.utime(target,None);self._report(
                report,entry,'finished',entry.size,entry.size);return target
        except BaseException:
            self._report(report,entry,'failed',0,entry.size)
            raise
        finally:
            temporary.unlink(missing_ok=True)
            with self._condition:
                self._fetching.discard(entry.sha256);self._reservations.pop(entry.sha256,None)
                self._condition.notify_all()

    def retain(self,digest:str)->None:
        with self._condition:self._references[digest]=self._references.get(digest,0)+1

    def release(self,digest:str)->None:
        with self._condition:
            count=self._references.get(digest,0)
            if count<=1:self._references.pop(digest,None)
            else:self._references[digest]=count-1

    def prune(self)->None:
        values=[];total=0
        for path in self.objects.glob("*/*"):
            if not path.is_file() or path.is_symlink():continue
            info=path.stat();total+=info.st_size;values.append((info.st_atime_ns,path,info.st_size,
                path.parent.name+path.name))
        for _,path,size,digest in sorted(values):
            if total<=self.maximum_bytes:break
            with self._condition:
                if self._references.get(digest) or digest in self._fetching:continue
            path.unlink(missing_ok=True);total-=size
            try:path.parent.rmdir()
            except OSError:pass


class ProjectFS:
    def __init__(self,cache:ProjectFSCache,work_root:Path,
                 fetch:Callable[[ProjectFileEntry,Path],None],invalidate:Callable[[str],None]|None=None,
                 report_error:Callable[[str,ProjectFSError],None]|None=None,report_access=None):
        self.cache=cache;self.work_root=Path(work_root).resolve();self.work_root.mkdir(
            parents=True,exist_ok=True,mode=0o700)
        self.fetch=fetch;self.invalidate=invalidate or (lambda _path:None)
        self.report_error=report_error or (lambda _path,_error:None)
        self.report_access=report_access
        self.manifest=ProjectFSManifest("inactive",1,{})
        self._overlays={};self._handles={};self._next_handle=1;self._lock=threading.RLock()

    def activate(self,manifest:ProjectFSManifest)->None:
        with self._lock:
            if (manifest.turn_id==self.manifest.turn_id
                    and manifest.generation==self.manifest.generation
                    and manifest.entries!=self.manifest.entries):
                raise projectfs_error(ProjectFSErrorCode.MANIFEST_INVALID,
                    "The frozen Project File manifest changed within one Turn generation")
            if (manifest.turn_id==self.manifest.turn_id
                    and manifest.generation<self.manifest.generation):
                raise projectfs_error(ProjectFSErrorCode.TURN_IDENTITY_MISMATCH,
                    "An older Project File generation cannot replace the active generation")
            changed=set(self.manifest.entries)|set(manifest.entries)|set(self._overlays)
            self.manifest=manifest;self._overlays={}
        for path in changed:self.invalidate(path)

    def entry(self,path:str)->ProjectFileEntry:
        normalized=PurePosixPath(path.lstrip("/")).as_posix()
        value=self.manifest.entries.get(normalized)
        if value is None:raise FileNotFoundError(normalized)
        return value

    def checkout(self,source_path:str,checkout_id:str,name:str)->Checkout:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,159}",checkout_id):
            raise projectfs_error(ProjectFSErrorCode.CHECKOUT_INVALID,
                "The editable checkout identity is invalid")
        if Path(name).name!=name or name in {".",".."}:
            raise projectfs_error(ProjectFSErrorCode.CHECKOUT_INVALID,
                "The editable checkout name is invalid")
        entry=self.entry(source_path);cached=self.cache.acquire(
            entry,self.fetch,self.report_access)
        root=(self.work_root/"checkouts"/checkout_id).resolve()
        if not root.is_relative_to(self.work_root):raise ValueError("projectfs_checkout_path_invalid")
        root.mkdir(parents=True,exist_ok=True,mode=0o700);target=(root/name).resolve()
        if not target.is_relative_to(root):raise ValueError("projectfs_checkout_path_invalid")
        temporary=target.with_name("."+target.name+".checkout.tmp");temporary.unlink(missing_ok=True)
        try:
            with cached.open("rb") as source,temporary.open("xb") as output:shutil.copyfileobj(source,output)
            os.chmod(temporary,0o600);os.replace(temporary,target)
        finally:
            self.cache.release(entry.sha256);self.cache.prune()
        checkout=Checkout(checkout_id,entry.path,str(target),entry.project_file_id,
            entry.version,entry.sha256)
        with self._lock:self._overlays[entry.path]=checkout
        self.invalidate(entry.path);return checkout

    def open(self,path:str,flags:int=os.O_RDONLY)->OpenFile:
        if flags&(os.O_WRONLY|os.O_RDWR):raise PermissionError("projectfs_read_only")
        entry=self.entry(path)
        with self._lock:overlay=self._overlays.get(entry.path)
        local=Path(overlay.work_path) if overlay else self.cache.acquire(
            entry,self.fetch,self.report_access)
        if not local.is_file() or local.is_symlink():
            if not overlay:self.cache.release(entry.sha256)
            raise projectfs_error(ProjectFSErrorCode.OBJECT_IDENTITY_MISMATCH,
                "The local Project File copy is not a regular file")
        try:descriptor=os.open(local,os.O_RDONLY|os.O_NOFOLLOW)
        except BaseException:
            if not overlay:self.cache.release(entry.sha256)
            raise
        with self._lock:
            handle=self._next_handle;self._next_handle+=1
            value=OpenFile(handle,entry.path,local,entry.sha256,bool(overlay),descriptor)
            self._handles[handle]=value
        if not overlay:self.cache.prune()
        return value

    def read(self,handle:int,size:int,offset:int)->bytes:
        if size<0 or offset<0:raise ValueError("projectfs_read_range_invalid")
        with self._lock:value=self._handles.get(handle)
        if value is None:raise ValueError("projectfs_handle_invalid")
        return os.pread(value.descriptor,size,offset)

    def release(self,handle:int)->None:
        with self._lock:value=self._handles.pop(handle,None)
        if value is None:return
        os.close(value.descriptor)
        if not value.overlay:self.cache.release(value.digest)

    def getattr(self,path:str)->dict:
        entry=self.entry(path)
        with self._lock:overlay=self._overlays.get(entry.path)
        if overlay:
            info=os.stat(overlay.work_path,follow_symlinks=False)
            return {"size":info.st_size,"mode":stat.S_IFREG|0o444,"mtime_ns":info.st_mtime_ns,
                "overlay":True}
        return {"size":entry.size,"mode":stat.S_IFREG|0o444,"mtime_ns":0,"overlay":False}

    def checkout_for(self,path:str)->tuple[ProjectFileEntry,Checkout]:
        entry=self.entry(path)
        with self._lock:checkout=self._overlays.get(entry.path)
        if checkout is None:
            raise projectfs_error(ProjectFSErrorCode.PUBLISH_INVALID,
                "The Project File must be checked out before it can be published")
        return entry,checkout

    def checkout_sources(self)->list[str]:
        with self._lock:return sorted(self._overlays)

    def finalize_checkout(self,path:str,digest:str)->bool:
        entry,checkout=self.checkout_for(path);target=Path(checkout.work_path)
        try:
            if not target.is_file() or target.is_symlink():return False
            with target.open("rb") as stream:
                if hashlib.file_digest(stream,"sha256").hexdigest()!=digest:return False
            target.unlink();
            try:target.parent.rmdir()
            except OSError:pass
        except OSError:return False
        with self._lock:
            if self._overlays.get(entry.path)==checkout:self._overlays.pop(entry.path,None)
        self.invalidate(entry.path);return True

    def discard_checkout(self,path:str,checkout_id:str)->None:
        entry=self.entry(path)
        with self._lock:
            checkout=self._overlays.get(entry.path)
            if checkout and checkout.checkout_id==checkout_id:self._overlays.pop(entry.path,None)
        self.invalidate(entry.path)

