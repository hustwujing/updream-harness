"""Durable Runtime staging for versioned Project File checkout publication."""
from __future__ import annotations

from dataclasses import asdict,dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading
import uuid

from sandbox_harness.common.contracts.projectfs import (ProjectFSErrorCode,
    projectfs_error)

from .projectfs import ProjectFS,private_directory


_ID=re.compile(r"^[0-9a-f]{32}$")
_DIGEST=re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ProjectFSPublish:
    publish_id:str
    sequence:int
    turn_id:str
    source_path:str
    source_project_file_id:str
    source_version:int
    source_sha256:str
    sha256:str
    size:int
    mime:str
    checkout_id:str
    checkout_name:str

    def public(self)->dict:
        return {key:value for key,value in asdict(self).items()
            if key not in {"checkout_id","checkout_name"}}


class ProjectFSPublishStore:
    def __init__(self,root:Path,work_root:Path,*,maximum_bytes:int):
        self.boundary=Path(root).parent.resolve()
        self.root=private_directory(root,boundary=self.boundary)
        self.objects=private_directory(self.root/"objects",boundary=self.root)
        self.work_root=Path(work_root).resolve();self.maximum_bytes=max(1,int(maximum_bytes))
        self.manifest=self.root/"manifest.json";self._lock=threading.RLock()

    def _directories(self)->None:
        self.root=private_directory(self.root,boundary=self.boundary)
        self.objects=private_directory(self.root/"objects",boundary=self.root)
        self.manifest=self.root/"manifest.json"

    def _load(self)->list[ProjectFSPublish]:
        self._directories()
        if not self.manifest.is_file():return []
        try:value=json.loads(self.manifest.read_text())
        except (OSError,ValueError,TypeError) as exc:
            raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                "The staged Project File publication manifest is unreadable") from exc
        rows=value.get("items") if isinstance(value,dict) and value.get("version")==1 else None
        if not isinstance(rows,list) or len(rows)>10_000:
            raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                "The staged Project File publication manifest is invalid")
        result=[];identities=set();sequences=set()
        try:
            for row in rows:
                item=ProjectFSPublish(**row)
                if (not _ID.fullmatch(item.publish_id) or item.publish_id in identities
                        or not isinstance(item.sequence,int) or item.sequence<1
                        or item.sequence in sequences or not _ID.fullmatch(item.turn_id)
                        or not re.fullmatch(r"(assets|artifacts)/[^/].*",item.source_path)
                        or not _DIGEST.fullmatch(item.source_sha256)
                        or not _DIGEST.fullmatch(item.sha256) or item.size<0
                        or not _ID.fullmatch(item.checkout_id)
                        or Path(item.checkout_name).name!=item.checkout_name):raise ValueError
                target=self.objects/item.publish_id
                if (not target.is_file() or target.is_symlink()
                        or target.stat().st_size!=item.size):raise ValueError
                identities.add(item.publish_id);sequences.add(item.sequence);result.append(item)
        except (KeyError,TypeError,ValueError) as exc:
            raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                "A staged Project File publication is invalid") from exc
        return sorted(result,key=lambda item:item.sequence)

    def _save(self,items:list[ProjectFSPublish])->None:
        temporary=self.manifest.with_name(".manifest.json.tmp")
        with temporary.open("w") as stream:
            json.dump({"version":1,"items":[asdict(item) for item in items]},stream,
                sort_keys=True,separators=(",",":"));stream.flush();os.fsync(stream.fileno())
        temporary.chmod(0o600);temporary.replace(self.manifest)

    @staticmethod
    def _identity(info)->tuple:return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns)

    def _snapshot(self,source:Path,temporary:Path)->tuple[int,str]:
        descriptor=os.open(source,os.O_RDONLY|getattr(os,"O_NOFOLLOW",0));digest=hashlib.sha256();size=0
        try:
            before=os.fstat(descriptor)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:
                raise projectfs_error(ProjectFSErrorCode.PUBLISH_INVALID,
                    "The editable checkout is not a regular independent file")
            with temporary.open("xb") as output:
                while data:=os.read(descriptor,1024*1024):
                    digest.update(data);size+=len(data);output.write(data)
                output.flush();os.fsync(output.fileno())
            after=os.fstat(descriptor);current=source.stat(follow_symlinks=False)
            if self._identity(before)!=self._identity(after) or self._identity(after)!=self._identity(current):
                raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                    "The editable checkout changed while it was being published",retryable=True)
            return size,digest.hexdigest()
        finally:os.close(descriptor)

    def publish(self,projectfs:ProjectFS,source_path:str,turn_id:str)->dict:
        if not _ID.fullmatch(turn_id):
            raise projectfs_error(ProjectFSErrorCode.TURN_IDENTITY_MISMATCH,
                "The Project File publication has no valid active Turn identity")
        entry,checkout=projectfs.checkout_for(source_path);source=Path(checkout.work_path)
        if not source.resolve().is_relative_to(self.work_root):
            raise projectfs_error(ProjectFSErrorCode.PUBLISH_INVALID,
                "The editable checkout is outside the controlled work directory")
        with self._lock:
            items=self._load();temporary=self.objects/("."+uuid.uuid4().hex+".tmp")
            try:size,digest=self._snapshot(source,temporary)
            except FileNotFoundError:
                temporary.unlink(missing_ok=True);raise
            except OSError as exc:
                temporary.unlink(missing_ok=True)
                raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                    "The editable checkout could not be read for publication",
                    retryable=True) from exc
            except BaseException:
                temporary.unlink(missing_ok=True);raise
            latest=next((item for item in reversed(items) if item.source_path==entry.path),None)
            if latest and latest.sha256==digest:
                temporary.unlink(missing_ok=True);return {**latest.public(),"staged":False}
            if not latest and digest==entry.sha256:
                temporary.unlink(missing_ok=True);return {"source_path":entry.path,
                    "sha256":digest,"size":size,"unchanged":True,"staged":False}
            if sum(item.size for item in items)+size>self.maximum_bytes:
                temporary.unlink(missing_ok=True)
                raise projectfs_error(ProjectFSErrorCode.PUBLISH_UNAVAILABLE,
                    "Staged Project File versions exceed the configured byte limit")
            identity=uuid.uuid4().hex;target=self.objects/identity
            temporary.chmod(0o400);temporary.replace(target)
            item=ProjectFSPublish(identity,max((value.sequence for value in items),default=0)+1,
                turn_id,entry.path,entry.project_file_id,entry.version,entry.sha256,digest,size,
                entry.mime,checkout.checkout_id,Path(checkout.work_path).name)
            try:self._save([*items,item])
            except BaseException:target.unlink(missing_ok=True);raise
            return {**item.public(),"staged":True}

    def seal(self,projectfs:ProjectFS,turn_id:str)->list[dict]:
        return [self.publish(projectfs,path,turn_id) for path in projectfs.checkout_sources()]

    def records(self)->list[dict]:
        with self._lock:
            items=self._load();referenced={item.publish_id for item in items}
            for path in self.objects.iterdir():
                if path.name not in referenced and (path.is_file() or path.is_symlink()):
                    path.unlink(missing_ok=True)
            return [item.public() for item in items]

    def content(self,publish_id:str)->tuple[Path,ProjectFSPublish]:
        with self._lock:
            item=next((value for value in self._load() if value.publish_id==publish_id),None)
            if item is None:raise FileNotFoundError(publish_id)
            return self.objects/publish_id,item

    def acknowledge(self,publish_id:str,digest:str,projectfs:ProjectFS|None=None)->dict:
        with self._lock:
            items=self._load();item=next((value for value in items
                if value.publish_id==publish_id),None)
            if item is None:return {"acknowledged":True,"absent":True,"checkout_cleaned":False}
            if digest!=item.sha256:
                raise projectfs_error(ProjectFSErrorCode.OBJECT_IDENTITY_MISMATCH,
                    "The Project File publication acknowledgement does not match its snapshot")
            remaining=[value for value in items if value.publish_id!=publish_id]
            self._save(remaining);(self.objects/publish_id).unlink(missing_ok=True)
            final=not any(value.source_path==item.source_path for value in remaining)
        cleaned=False
        if final:
            target=(self.work_root/"checkouts"/item.checkout_id/item.checkout_name).resolve()
            expected=(self.work_root/"checkouts"/item.checkout_id).resolve()
            if target.is_relative_to(expected) and expected.is_relative_to(self.work_root):
                try:
                    if target.is_file() and not target.is_symlink():
                        with target.open("rb") as stream:current=hashlib.file_digest(stream,"sha256").hexdigest()
                        if current==digest:
                            target.unlink();cleaned=True
                            try:target.parent.rmdir()
                            except OSError:pass
                except OSError:pass
            if cleaned and projectfs:
                try:projectfs.discard_checkout(item.source_path,item.checkout_id)
                except (FileNotFoundError,RuntimeError):pass
        return {"acknowledged":True,"absent":False,"checkout_cleaned":cleaned}
