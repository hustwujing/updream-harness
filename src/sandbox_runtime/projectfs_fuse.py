"""FUSE adapter for one read-only Project File role."""
from __future__ import annotations

from errno import EACCES,EHOSTUNREACH,EIO,ENOENT,ENOSPC,ENOSYS,ENOTDIR,EROFS
import os
from pathlib import PurePosixPath
import stat

from sandbox_harness.common.contracts.projectfs import (ProjectFSError,
    ProjectFSErrorCode,projectfs_error)

from .projectfs import ProjectFS


class ProjectFSFuseOperations:
    def __init__(self,projectfs:ProjectFS,role:str):
        if role not in {"assets","artifacts"}:raise ValueError("projectfs_role_invalid")
        self.projectfs=projectfs;self.role=role

    def __call__(self,operation,*args):
        target=getattr(self,operation,None)
        if target is None:raise OSError(ENOSYS,"projectfs_operation_unsupported")
        return target(*args)

    def _project_path(self,path:str)->str:
        relative=PurePosixPath(path.lstrip("/"))
        if ".." in relative.parts:raise OSError(EACCES,"projectfs_path_invalid")
        return self.role+("/"+relative.as_posix() if relative.parts else "")

    def _children(self,path:str)->set[str]:
        prefix=self._project_path(path).rstrip("/")+"/";children=set()
        for value in self.projectfs.manifest.entries:
            if not value.startswith(prefix):continue
            suffix=value[len(prefix):]
            if suffix:children.add(suffix.split("/",1)[0])
        return children

    def getattr(self,path,fh=None):
        if path=="/" or self._children(path):
            return {"st_mode":stat.S_IFDIR|0o555,"st_nlink":2,"st_size":0,
                "st_mtime":0,"st_ctime":0,"st_atime":0}
        try:value=self.projectfs.getattr(self._project_path(path))
        except FileNotFoundError:raise OSError(ENOENT,"projectfs_not_found") from None
        return {"st_mode":value["mode"],"st_nlink":1,"st_size":value["size"],
            "st_mtime":value["mtime_ns"]/1_000_000_000,
            "st_ctime":value["mtime_ns"]/1_000_000_000,
            "st_atime":value["mtime_ns"]/1_000_000_000}

    def readdir(self,path,fh):
        children=self._children(path)
        if path!="/" and not children:
            try:self.projectfs.entry(self._project_path(path))
            except FileNotFoundError:raise OSError(ENOENT,"projectfs_not_found") from None
            raise OSError(ENOTDIR,"projectfs_not_directory")
        return [".","..",*sorted(children)]

    def open(self,path,flags):
        mutations=(os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND)
        if flags&mutations:raise OSError(EROFS,"projectfs_read_only")
        project_path=self._project_path(path)
        try:return self.projectfs.open(project_path,flags).handle
        except FileNotFoundError:raise OSError(ENOENT,"projectfs_not_found") from None
        except PermissionError:raise OSError(EROFS,"projectfs_read_only") from None
        except ProjectFSError as exc:
            self.projectfs.report_error(project_path,exc)
            errno=(EACCES if exc.code in {"projectfs_capability_expired","projectfs_access_denied"}
                else ENOSPC if exc.code=="projectfs_cache_capacity_exceeded"
                else EHOSTUNREACH if exc.retryable else EIO)
            raise OSError(errno,exc.code) from None

    def read(self,path,size,offset,fh):return self.projectfs.read(fh,size,offset)

    def release(self,path,fh):self.projectfs.release(fh);return 0

    def access(self,path,mode):
        if mode&os.W_OK:raise OSError(EROFS,"projectfs_read_only")
        self.getattr(path);return 0

    def create(self,*_):raise OSError(EROFS,"projectfs_read_only")
    def write(self,*_):raise OSError(EROFS,"projectfs_read_only")
    def truncate(self,*_):raise OSError(EROFS,"projectfs_read_only")
    def unlink(self,*_):raise OSError(EROFS,"projectfs_read_only")
    def rename(self,*_):raise OSError(EROFS,"projectfs_read_only")
    def mkdir(self,*_):raise OSError(EROFS,"projectfs_read_only")
    def rmdir(self,*_):raise OSError(EROFS,"projectfs_read_only")


def mount(projectfs:ProjectFS,role:str,target:str)->None:
    try:from fuse import FUSE
    except ImportError as exc:
        raise projectfs_error(ProjectFSErrorCode.MOUNT_UNAVAILABLE,
            "The sandbox image does not include the Project File filesystem dependency",
            fallback_allowed=True) from exc
    FUSE(ProjectFSFuseOperations(projectfs,role),target,foreground=True,nothreads=False,ro=True,
        direct_io=True,entry_timeout=0,attr_timeout=0,negative_timeout=0,fsname="updream-projectfs")

