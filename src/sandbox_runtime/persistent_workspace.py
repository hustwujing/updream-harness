from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
from pathlib import Path,PurePosixPath
import re
import shutil
import stat
import tarfile
import uuid

from .checkpoint_snapshots import disposable_state


class PersistentWorkspaceMirror:
    def __init__(self,workspace:Path,build_archive,*,require_mount:bool=True):
        self.workspace=workspace;self.build_archive=build_archive
        self.require_mount=require_mount;self.root:Path|None=None;self.lock=asyncio.Lock()
        self.superseded_generations=2

    def configure(self,*,mount_dir:str,binding_id:str,generation:int,thread_id:str,
                  superseded_generations:int=2)->None:
        mount=Path(mount_dir)
        if (not mount.is_absolute() or not re.fullmatch(r'[0-9a-f]{64}',binding_id)
                or type(generation) is not int or generation<1
                or type(superseded_generations) is not int
                or not 0<=superseded_generations<=100
                or not re.fullmatch(r'[A-Za-z0-9._-]{1,160}',thread_id)):
            raise ValueError('persistent_workspace_configuration_invalid')
        resolved=mount.resolve(strict=True)
        if (self.require_mount and not os.path.ismount(resolved)) or not resolved.is_dir():
            raise ValueError('persistent_workspace_mount_unavailable')
        root=resolved/'threads'/thread_id
        root.mkdir(parents=True,exist_ok=True,mode=0o700)
        if root.is_symlink() or not root.resolve().is_relative_to(resolved):
            raise ValueError('persistent_workspace_directory_invalid')
        metadata=root/'BINDING.json'
        identity={'binding_id':binding_id,'generation':generation,'thread_id':thread_id}
        if metadata.exists():
            if metadata.is_symlink() or json.loads(metadata.read_text())!=identity:
                raise ValueError('persistent_workspace_binding_conflict')
        else:
            temporary=root/('.binding-'+uuid.uuid4().hex)
            temporary.write_text(json.dumps(identity,sort_keys=True,separators=(',',':')))
            temporary.chmod(0o600);temporary.replace(metadata)
        self.root=root
        self.superseded_generations=superseded_generations

    def _paths(self,digest:str)->tuple[Path,Path]:
        if self.root is None:raise ValueError('persistent_workspace_not_configured')
        if not re.fullmatch(r'[0-9a-f]{64}',digest):
            raise ValueError('persistent_workspace_checkpoint_invalid')
        snapshots=self.root/'snapshots';snapshots.mkdir(parents=True,exist_ok=True,mode=0o700)
        return snapshots/(digest+'.tar'),snapshots/(digest+'.json')

    @staticmethod
    def _digest(path:Path)->str:
        with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

    def _publish(self,digest:str,size:int,source:Path|None=None)->dict:
        archive,manifest=self._paths(digest)
        if manifest.is_file() and archive.is_file() and not manifest.is_symlink() and not archive.is_symlink():
            value=json.loads(manifest.read_text())
            if (value=={'sha256':digest,'size':size} and archive.stat().st_size==size
                    and self._digest(archive)==digest):return value
        self._prune(digest)
        temporary=archive.with_name('.'+archive.name+'.'+uuid.uuid4().hex)
        try:
            def stage_archive():
                if source is None:
                    self.build_archive(temporary)
                else:
                    shutil.copyfile(source,temporary,follow_symlinks=False)
                    if temporary.is_symlink():
                        raise ValueError('persistent_workspace_checkpoint_changed')
            try:stage_archive()
            except OSError as exc:
                if exc.errno not in {errno.ENOSPC,getattr(errno,'EDQUOT',errno.ENOSPC)}:raise
                temporary.unlink(missing_ok=True)
                self._prune(digest,retain=0)
                try:stage_archive()
                except OSError as retry:
                    if retry.errno in {errno.ENOSPC,getattr(errno,'EDQUOT',errno.ENOSPC)}:
                        raise ValueError('persistent_workspace_quota_exceeded') from retry
                    raise
            info=temporary.stat()
            if info.st_size!=size or self._digest(temporary)!=digest:
                raise ValueError('persistent_workspace_checkpoint_changed')
            temporary.chmod(0o400);temporary.replace(archive)
            stage=manifest.with_name('.'+manifest.name+'.'+uuid.uuid4().hex)
            stage.write_text(json.dumps({'sha256':digest,'size':size},
                sort_keys=True,separators=(',',':')))
            stage.chmod(0o400);stage.replace(manifest)
            self._prune(digest)
            return {'sha256':digest,'size':size}
        finally:temporary.unlink(missing_ok=True)

    def _prune(self,current_digest:str,retain:int|None=None)->int:
        if self.root is None:return 0
        snapshots=self.root/'snapshots';values=[]
        for manifest in snapshots.glob('*.json'):
            digest=manifest.stem;archive=snapshots/(digest+'.tar')
            if (not re.fullmatch(r'[0-9a-f]{64}',digest) or digest==current_digest
                    or manifest.is_symlink() or archive.is_symlink()
                    or not manifest.is_file() or not archive.is_file()):continue
            values.append((manifest.stat().st_mtime_ns,digest,archive,manifest))
        deleted=0
        retained=self.superseded_generations if retain is None else retain
        for _,_,archive,manifest in sorted(values,reverse=True)[retained:]:
            archive.unlink(missing_ok=True);manifest.unlink(missing_ok=True);deleted+=1
        return deleted

    async def publish(self,digest:str,size:int,source:Path|None=None)->dict:
        async with self.lock:return await asyncio.to_thread(self._publish,digest,size,source)

    @staticmethod
    def _safe_member(member:tarfile.TarInfo,_destination):
        try:path=PurePosixPath(member.name)
        except ValueError as exc:raise tarfile.FilterError('checkpoint_archive_invalid') from exc
        if (path.is_absolute() or any(part in {'','..'} for part in path.parts)
                or not path.parts or path.parts[0] not in {'project','state'}
                or member.issym() or member.islnk() or member.isdev()):
            raise tarfile.FilterError('checkpoint_archive_invalid')
        return None if disposable_state(path.parts) else member

    def _restore(self,digest:str,size:int)->bool:
        archive,manifest=self._paths(digest)
        if not archive.is_file() or not manifest.is_file() or archive.is_symlink() or manifest.is_symlink():
            return False
        try:value=json.loads(manifest.read_text())
        except (OSError,ValueError,TypeError):return False
        if (value!={'sha256':digest,'size':size} or archive.stat().st_size!=size
                or self._digest(archive)!=digest):return False
        try:
            with tarfile.open(archive,'r') as source:
                source.extractall(self.workspace,filter=self._safe_member)
        except (tarfile.TarError,tarfile.FilterError,OSError) as exc:
            raise ValueError('persistent_workspace_checkpoint_invalid') from exc
        return True

    async def restore(self,digest:str,size:int)->bool:
        async with self.lock:return await asyncio.to_thread(self._restore,digest,size)

    def _delete(self,digest:str)->bool:
        archive,manifest=self._paths(digest);existed=False
        for path in (archive,manifest):
            if path.is_symlink():raise ValueError('persistent_workspace_checkpoint_invalid')
            if path.exists():path.unlink();existed=True
        return existed

    async def delete(self,digest:str)->bool:
        async with self.lock:return await asyncio.to_thread(self._delete,digest)
