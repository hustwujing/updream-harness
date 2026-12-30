"""Files persistence; transaction boundaries are preserved."""
from __future__ import annotations
import hashlib
import json
import re
from sqlalchemy import (func, select, tuple_, update)
from sqlalchemy.orm import aliased
from sqlalchemy.ext.asyncio import (AsyncSession)
from sqlalchemy.dialects.postgresql import (insert as postgresql_insert)
from sqlalchemy.dialects.sqlite import (insert as sqlite_insert)
from sandbox_harness.common.observability.observability import (observed)
from sandbox_harness.common.contracts.domain import (Artifact, Attachment, ItemType, ProjectFile, TurnProjectFileSnapshot, identifier, now)
from sandbox_harness.common.contracts.job_contracts import (JobRequest, OutputDisposition)
from .models import (ArtifactRow, ItemRow, JobArtifactRow, JobRow, ProjectFileRow, ThreadRow, TurnInputRow, TurnProjectFileRow, TurnRow, UploadRow, valid_project_file_path)


class FilesTransactions:
    @staticmethod
    def upload_identity(owner_id:str,object_ref:str)->str:
        return hashlib.sha256(("upload\0"+owner_id+"\0"+object_ref).encode()).hexdigest()

    @observed("db.artifact.commit")
    async def add_artifact(self, turn_id: str, *, path: str, sha256: str, size: int, mime: str, object_ref: str,
                           lease_owner: str | None = None, recovery_generation: int | None = None) -> Artifact:
        value = Artifact(id=identifier(), turn_id=turn_id, path=path, sha256=sha256, size=size, mime=mime, object_ref=object_ref, created_at=now())
        async with self.connections.begin() as db:
            if lease_owner is not None:
                await self.require_lease(db, turn_id, lease_owner, recovery_generation)
            db.add(ArtifactRow(**value.model_dump()))
        return value


    @observed("db.artifact.publish")
    async def publish_artifact(self, thread_id: str, turn_id: str, *, path: str, sha256: str,
                               size: int, mime: str, object_ref: str, partial: bool,
                               lease_owner: str, recovery_generation: int) -> tuple[Artifact, ProjectFile, bool]:
        rows=await self.publish_artifacts(thread_id,turn_id,[
            dict(path=path,sha256=sha256,size=size,mime=mime,object_ref=object_ref)],
            partial=partial,lease_owner=lease_owner,recovery_generation=recovery_generation)
        return rows[0]

    @observed("db.artifacts.publish_batch")
    async def publish_artifacts(self,thread_id:str,turn_id:str,entries:list[dict],*,
                                partial:bool,lease_owner:str,recovery_generation:int):
        """One ordered, fenced transaction. Cleanup is permitted only after return."""
        if not 1<=len(entries)<=32 or len({r['path'] for r in entries})!=len(entries):
            raise ValueError("artifact_batch_invalid")
        async with self.connections.begin() as db:
            await self.require_lease(db,turn_id,lease_owner,recovery_generation)
            turn=await db.get(TurnRow,turn_id,with_for_update=True)
            if not turn or turn.thread_id!=thread_id:
                raise KeyError("turn_not_found")
            paths={r['path'] for r in entries}
            deliveries={}
            if not partial:
                wanted={r['path']:r for r in entries}
                if wanted:
                    # Exact reviewed identity wins. Only a unique eligible
                    # filename may stand in for a different content at that same path.
                    candidates={}
                    records=(await db.execute(select(JobArtifactRow.filename,JobArtifactRow.artifact_id,
                        JobArtifactRow.sha256,JobArtifactRow.size,JobArtifactRow.mime,
                        JobArtifactRow.object_ref,JobRow.origin_turn_id).join(JobRow,JobRow.id==JobArtifactRow.job_id)
                        .where(JobRow.thread_id==thread_id,JobArtifactRow.filename.in_(wanted.keys()),
                               JobArtifactRow.output_disposition==OutputDisposition.DELIVERY.value,
                               JobArtifactRow.state=='reviewed')
                        .order_by(JobArtifactRow.created_at,JobArtifactRow.id).with_for_update(of=JobArtifactRow))).all()
                    for item in records:
                        target=wanted[item.filename]
                        if (item.sha256,item.size,item.mime)==(target['sha256'],target['size'],target['mime']):
                            deliveries.setdefault(item.filename,item)
                        if turn.internal or item.origin_turn_id==turn_id:
                            candidates[item.filename]=None if item.filename in candidates else item
                    for path,item in candidates.items():
                        if item is not None:deliveries.setdefault(path,item)
            authoritative={}
            if deliveries:
                authoritative={r.id:r for r in (await db.scalars(select(ArtifactRow).where(
                    ArtifactRow.id.in_([item.artifact_id for item in deliveries.values()])).with_for_update())).all()}
                if any(item.artifact_id not in authoritative for item in deliveries.values()):
                    raise ValueError("reviewed_artifact_missing")
            # Serialize version allocation once, including deleted versions.
            await db.execute(update(ThreadRow).where(ThreadRow.id==thread_id)
                .values(updated_at=ThreadRow.updated_at))
            latest={row.path:row for row in (await db.scalars(self._latest_files_query(thread_id)
                .where(ProjectFileRow.path.in_(['artifacts/'+path for path in paths]))
                .with_for_update(of=ProjectFileRow))).all()}
            identities={(turn_id,r['path'],r['sha256']) for r in entries}
            if not partial:
                identities.update((v.source_turn_id,v.path[len('artifacts/'):],v.sha256)
                                  for v in latest.values() if not v.deleted and v.source_turn_id)
            existing={}
            for row in (await db.scalars(select(ArtifactRow).where(
                    tuple_(ArtifactRow.turn_id,ArtifactRow.path,ArtifactRow.sha256).in_(identities))
                    .order_by(ArtifactRow.created_at,ArtifactRow.id).with_for_update())).all():
                if row.turn_id==turn_id or not row.partial:
                    existing.setdefault((row.turn_id,row.path,row.sha256),row)
            results=[]
            for entry in entries:
                path=entry['path']
                # A replay of a committed result takes precedence over later Job output.
                current=existing.get((turn_id,path,entry['sha256']))
                source=None if current else deliveries.get(path)
                data={key:getattr(source,key) if source else entry[key]
                      for key in ('sha256','size','mime','object_ref')}
                artifact=(authoritative[source.artifact_id] if source else
                          existing.get((turn_id,path,data['sha256'])))
                key='artifacts/'+path
                previous=latest.get(key)
                if previous and not previous.deleted and previous.sha256==data['sha256']:
                    project=previous
                    if not partial and artifact is None:
                        artifact=existing.get((previous.source_turn_id,path,data['sha256']))
                else:
                    project=ProjectFileRow(id=identifier(),thread_id=thread_id,path=key,
                        source_type='artifact',source_turn_id=turn_id,deleted=False,
                        version=previous.version+1 if previous else 1,created_at=now(),**data)
                    db.add(project)
                created=artifact is None
                if created:
                    artifact=ArtifactRow(id=identifier(),turn_id=turn_id,path=path,
                        partial=partial,created_at=now(),**data)
                    db.add(artifact)
                elif partial:
                    artifact.partial=True
                results.append((artifact,project,created))

            reused=[a.id for a,_,new in results if not new]
            items={}
            if reused:
                lookup=(func.jsonb_extract_path_text if db.get_bind().dialect.name=="postgresql"
                        else func.json_extract)
                field='artifact_id' if db.get_bind().dialect.name=="postgresql" else '$.artifact_id'
                for item in (await db.scalars(select(ItemRow).where(ItemRow.thread_id==thread_id,
                        ItemRow.type==ItemType.ARTIFACT.value,lookup(ItemRow.payload_json,field).in_(reused)
                        ).with_for_update())).all():
                    items[json.loads(item.payload_json)['artifact_id']]=item
            count=sum(a.id not in items for a,_,_ in results)
            if count:
                last=(await db.execute(update(ThreadRow).where(ThreadRow.id==thread_id)
                    .values(next_item_sequence=ThreadRow.next_item_sequence+count)
                    .returning(ThreadRow.next_item_sequence))).scalar_one()
                sequence=last-count
            for artifact,project,_ in results:
                item=items.get(artifact.id)
                if item is None:
                    sequence+=1
                    stamp=now()
                    db.add(ItemRow(id=identifier(),thread_id=thread_id,turn_id=turn_id,
                        sequence=sequence,type=ItemType.ARTIFACT.value,status="completed",
                        summary=artifact.path,payload_json=json.dumps({"artifact_id":artifact.id,
                            "mime":artifact.mime,"size":artifact.size,"partial":artifact.partial}),
                        created_at=stamp,updated_at=stamp))
                else:
                    payload=json.loads(item.payload_json)
                    if payload.get('partial') is not artifact.partial:
                        payload['partial']=artifact.partial
                        item.payload_json=json.dumps(payload)
                        item.updated_at=now()
            await db.flush()
            self.require_lease_row(turn,lease_owner,recovery_generation)
            return [(Artifact.model_validate({k:getattr(row,k) for k in Artifact.model_fields}),
                     self.project_file_view(project),created) for row,project,created in results]


    async def mark_turn_artifacts_partial(self, turn_id: str, *, lease_owner: str,
                                          recovery_generation: int) -> int:
        async with self.connections.begin() as db:
            await self.require_lease(db, turn_id, lease_owner, recovery_generation)
            rows = list((await db.execute(select(ArtifactRow).where(
                ArtifactRow.turn_id == turn_id,
                ArtifactRow.path.not_like("input/%")).with_for_update())).scalars().all())
            identities = {row.id for row in rows}
            for row in rows:
                row.partial = True
            if identities:
                items = list((await db.execute(select(ItemRow).where(
                    ItemRow.turn_id == turn_id,
                    ItemRow.type == ItemType.ARTIFACT.value).with_for_update())).scalars().all())
                for item in items:
                    payload = json.loads(item.payload_json)
                    if payload.get("artifact_id") in identities and payload.get("partial") is not True:
                        payload["partial"] = True
                        item.payload_json = json.dumps(payload); item.updated_at = now()
            return len(rows)


    async def artifact_by_identity(self, turn_id: str, path: str, sha256: str) -> Artifact | None:
        async with self.connections() as db:
            row = (await db.execute(select(ArtifactRow).where(
                ArtifactRow.turn_id == turn_id, ArtifactRow.path == path, ArtifactRow.sha256 == sha256,
            ).limit(1))).scalar_one_or_none()
        return Artifact.model_validate({key: getattr(row, key) for key in Artifact.model_fields}) if row else None


    async def artifacts(self, turn_id: str) -> list[Artifact]:
        async with self.connections() as db:
            rows = (await db.execute(select(ArtifactRow).where(ArtifactRow.turn_id == turn_id,
                ArtifactRow.path.not_like("input/%")).order_by(ArtifactRow.created_at))).scalars().all()
        return [Artifact.model_validate({key: getattr(row, key) for key in Artifact.model_fields}) for row in rows]


    @staticmethod
    def project_file_view(row: ProjectFileRow) -> ProjectFile:
        return ProjectFile.model_validate({key: getattr(row, key) for key in ProjectFile.model_fields})


    @staticmethod
    def turn_project_file_view(row: TurnProjectFileRow) -> TurnProjectFileSnapshot:
        return TurnProjectFileSnapshot.model_validate({
            key: getattr(row, key) for key in TurnProjectFileSnapshot.model_fields})


    @staticmethod
    async def _register_project_file_locked(db: AsyncSession, thread_id: str, *, path: str,
                                            source_type: str, source_turn_id: str, sha256: str,
                                            size: int, mime: str, object_ref: str) -> tuple[ProjectFileRow, bool]:
        await db.execute(update(ThreadRow).where(ThreadRow.id == thread_id).values(updated_at=ThreadRow.updated_at))
        latest = (await db.execute(select(ProjectFileRow).where(
            ProjectFileRow.thread_id == thread_id, ProjectFileRow.path == path,
        ).order_by(ProjectFileRow.version.desc()).limit(1).with_for_update())).scalar_one_or_none()
        if latest and latest.sha256 == sha256 and not latest.deleted:
            return latest, False
        row = ProjectFileRow(id=identifier(), thread_id=thread_id, path=path,
            version=(latest.version + 1 if latest else 1), source_type=source_type,
            source_turn_id=source_turn_id, sha256=sha256, size=size, mime=mime,
            object_ref=object_ref, created_at=now())
        db.add(row)
        return row, True


    async def register_project_file(self, thread_id: str, *, path: str, source_type: str,
                                    source_turn_id: str, sha256: str, size: int, mime: str,
                                    object_ref: str, lease_owner: str | None = None,
                                    recovery_generation: int | None = None) -> tuple[ProjectFile, bool]:
        if not valid_project_file_path(path, source_type):
            raise ValueError("Invalid managed project path")
        async with self.connections.begin() as db:
            if lease_owner is not None:
                await self.require_lease(db, source_turn_id, lease_owner, recovery_generation)
            row, created = await self._register_project_file_locked(db, thread_id, path=path,
                source_type=source_type, source_turn_id=source_turn_id, sha256=sha256,
                size=size, mime=mime, object_ref=object_ref)
        return self.project_file_view(row), created


    async def publish_project_file_version(self,thread_id:str,authority_turn_id:str,*,
            publish_id:str,source_turn_id:str,path:str,source_type:str,sha256:str,size:int,
            mime:str,object_ref:str,lease_owner:str,recovery_generation:int)->tuple[ProjectFile,bool]:
        if (not re.fullmatch(r"[0-9a-f]{32}",publish_id)
                or not valid_project_file_path(path,source_type)):
            raise ValueError("projectfs_publish_identity_invalid")
        async with self.connections.begin() as db:
            await self.require_lease(db,authority_turn_id,lease_owner,recovery_generation)
            authority=await db.get(TurnRow,authority_turn_id,with_for_update=True)
            if not authority or authority.thread_id!=thread_id:raise KeyError("turn_not_found")
            existing=await db.get(ProjectFileRow,publish_id,with_for_update=True)
            if existing:
                expected=(thread_id,path,source_type,source_turn_id,sha256,size,mime,object_ref)
                actual=(existing.thread_id,existing.path,existing.source_type,
                    existing.source_turn_id,existing.sha256,existing.size,existing.mime,
                    existing.object_ref)
                if actual!=expected:raise ValueError("projectfs_publish_identity_conflict")
                return self.project_file_view(existing),False
            latest=(await db.execute(select(ProjectFileRow).where(
                ProjectFileRow.thread_id==thread_id,ProjectFileRow.path==path).order_by(
                ProjectFileRow.version.desc()).limit(1).with_for_update())).scalar_one_or_none()
            if latest and latest.sha256==sha256 and not latest.deleted:
                return self.project_file_view(latest),False
            row=ProjectFileRow(id=publish_id,thread_id=thread_id,path=path,
                version=(latest.version+1 if latest else 1),source_type=source_type,
                source_turn_id=source_turn_id,sha256=sha256,size=size,mime=mime,
                object_ref=object_ref,created_at=now())
            db.add(row)
        return self.project_file_view(row),True


    @staticmethod
    def _latest_files_query(thread_id:str):
        # Include tombstones in the max; otherwise a deleted path would reappear.
        versions=(select(ProjectFileRow.path,func.max(ProjectFileRow.version).label("version"))
            .where(ProjectFileRow.thread_id==thread_id).group_by(ProjectFileRow.path).subquery())
        return (select(ProjectFileRow).join(versions,
            (ProjectFileRow.path==versions.c.path)&(ProjectFileRow.version==versions.c.version))
            .where(ProjectFileRow.thread_id==thread_id).order_by(ProjectFileRow.path))

    async def current_project_files(self, thread_id: str, owner_id: str | None = None) -> list[ProjectFile]:
        async with self.connections() as db:
            query=self._latest_files_query(thread_id)
            if owner_id is not None:
                query=query.join(ThreadRow,ThreadRow.id==ProjectFileRow.thread_id).where(ThreadRow.owner_id==owner_id)
            rows=(await db.execute(query)).scalars().all()
        return [self.project_file_view(row) for row in rows
                if not row.deleted and valid_project_file_path(row.path,row.source_type)]


    async def freeze_turn_project_files(self, turn_id: str, thread_id: str, *,
                                        lease_owner: str, recovery_generation: int) -> list[TurnProjectFileSnapshot]:
        async with self.connections.begin() as db:
            await self.require_lease(db, turn_id, lease_owner, recovery_generation)
            turn = await db.get(TurnRow, turn_id, with_for_update=True)
            if not turn or turn.thread_id != thread_id:
                raise KeyError("turn_not_found")
            existing = (await db.execute(select(TurnProjectFileRow).where(
                TurnProjectFileRow.turn_id == turn_id).order_by(TurnProjectFileRow.path))).scalars().all()
            if turn.project_files_frozen:
                return [self.turn_project_file_view(row) for row in existing]
            rows=(await db.execute(self._latest_files_query(thread_id)
                .with_for_update(of=ProjectFileRow))).scalars().all()
            timestamp = now()
            snapshots = []
            for source in rows:
                if source.deleted or not valid_project_file_path(source.path, source.source_type):
                    continue
                snapshot = TurnProjectFileRow(id=identifier(), turn_id=turn_id,
                    project_file_id=source.id, path=source.path, version=source.version,
                    source_type=source.source_type, source_turn_id=source.source_turn_id,
                    sha256=source.sha256, size=source.size, mime=source.mime,
                    object_ref=source.object_ref, created_at=timestamp)
                db.add(snapshot); snapshots.append(snapshot)
                db.add(ArtifactRow(id=identifier(),turn_id=turn_id,path="input/"+source.path,
                    sha256=source.sha256,size=source.size,mime=source.mime,
                    object_ref=source.object_ref,created_at=timestamp))
            turn.project_files_frozen = True
        return [self.turn_project_file_view(row) for row in snapshots]


    async def turn_project_files(self, turn_id: str, owner_id: str | None = None) -> list[TurnProjectFileSnapshot]:
        async with self.connections() as db:
            query = select(TurnProjectFileRow).join(TurnRow,
                TurnRow.id == TurnProjectFileRow.turn_id).join(ThreadRow,
                ThreadRow.id == TurnRow.thread_id).where(TurnProjectFileRow.turn_id == turn_id)
            if owner_id is not None:
                query = query.where(ThreadRow.owner_id == owner_id)
            rows = (await db.execute(query.order_by(TurnProjectFileRow.path))).scalars().all()
        return [self.turn_project_file_view(row) for row in rows]

    async def frozen_project_file(self,turn_id:str,thread_id:str,
                                  project_file_id:str)->TurnProjectFileSnapshot|None:
        async with self.connections() as db:
            row=(await db.execute(select(TurnProjectFileRow).join(TurnRow,
                TurnRow.id==TurnProjectFileRow.turn_id).where(
                    TurnProjectFileRow.turn_id==turn_id,
                    TurnProjectFileRow.project_file_id==project_file_id,
                    TurnRow.thread_id==thread_id))).scalar_one_or_none()
        return self.turn_project_file_view(row) if row else None


    async def turn_input_artifacts(self,turn_id:str,owner_id:str|None=None)->list[dict]:
        async with self.connections() as db:
            if owner_id is not None and not (await db.execute(select(TurnRow.id).join(
                    ThreadRow,ThreadRow.id==TurnRow.thread_id).where(TurnRow.id==turn_id,
                    ThreadRow.owner_id==owner_id))).scalar_one_or_none():return []
            query=select(TurnProjectFileRow).join(TurnRow,
                TurnRow.id==TurnProjectFileRow.turn_id).join(ThreadRow,
                ThreadRow.id==TurnRow.thread_id).where(TurnProjectFileRow.turn_id==turn_id)
            if owner_id is not None:query=query.where(ThreadRow.owner_id==owner_id)
            snapshots=(await db.execute(query.order_by(TurnProjectFileRow.path))).scalars().all()
            artifacts=(await db.execute(select(ArtifactRow).where(ArtifactRow.turn_id==turn_id,
                ArtifactRow.path.like("input/%")).order_by(
                    ArtifactRow.created_at,ArtifactRow.id))).scalars().all()
            inputs=(await db.scalars(select(TurnInputRow).where(TurnInputRow.turn_id==turn_id)
                .order_by(TurnInputRow.sequence))).all()
        by_id={row.id:row for row in artifacts}
        by_identity={}
        for artifact in artifacts:
            by_identity.setdefault((artifact.path,artifact.sha256),[]).append(artifact)
        sequence_by_id={}
        for pending in inputs:
            for attachment in json.loads(pending.attachments_json):
                artifact=by_id.get(self.input_artifact_id(pending.id,attachment['name']))
                if artifact is None and pending.status=='applied':
                    legacy=by_identity.get(('input/inbox/'+attachment['name'],attachment['sha256']),[])
                    artifact=legacy[-1] if legacy else None
                if artifact:sequence_by_id[artifact.id]=pending.sequence
        snapshots_by_path={row.path:row for row in snapshots}
        # Keep every immutable ID for existing Child grants. Path lookup in the
        # Runtime chooses the last row, so aliases follow input sequence, even
        # when an earlier input is prepared again after worker replacement.
        ordered=sorted(artifacts,key=lambda row:(row.path,sequence_by_id.get(row.id,0),
            row.created_at,row.id))
        values=[]
        for artifact in ordered:
            path=artifact.path.removeprefix('input/')
            snapshot=snapshots_by_path.get(path)
            values.append({'artifact':Artifact.model_validate({key:getattr(artifact,key)
                    for key in Artifact.model_fields}),
                'project_file_id':snapshot.project_file_id if snapshot else '',
                'project_path':path,'source_type':snapshot.source_type if snapshot else 'attachment'})
        return values


    async def project_file_history(self, thread_id: str, path: str, owner_id: str) -> list[ProjectFile]:
        async with self.connections() as db:
            rows = (await db.execute(select(ProjectFileRow).join(ThreadRow,
                ThreadRow.id == ProjectFileRow.thread_id).where(
                    ProjectFileRow.thread_id == thread_id, ProjectFileRow.path == path,
                    ThreadRow.owner_id == owner_id,
                ).order_by(ProjectFileRow.version.desc()))).scalars().all()
        return [self.project_file_view(row) for row in rows]


    async def restore_project_file_version(self, file_id: str, owner_id: str) -> tuple[ProjectFile, bool]:
        async with self.connections.begin() as db:
            source = (await db.execute(select(ProjectFileRow).join(ThreadRow,
                ThreadRow.id == ProjectFileRow.thread_id).where(
                    ProjectFileRow.id == file_id, ThreadRow.owner_id == owner_id,
                ).with_for_update())).scalar_one_or_none()
            if not source:
                raise KeyError("project_file_not_found")
            latest = (await db.execute(select(ProjectFileRow).where(
                ProjectFileRow.thread_id == source.thread_id,
                ProjectFileRow.path == source.path,
            ).order_by(ProjectFileRow.version.desc()).limit(1).with_for_update())).scalar_one()
            if not latest.deleted and latest.sha256 == source.sha256:
                return self.project_file_view(latest), False
            row = ProjectFileRow(id=identifier(), thread_id=source.thread_id, path=source.path,
                version=latest.version + 1, source_type=source.source_type,
                source_turn_id=source.source_turn_id, sha256=source.sha256, size=source.size,
                mime=source.mime, object_ref=source.object_ref, deleted=False, created_at=now())
            db.add(row)
        return self.project_file_view(row), True


    async def apply_managed_file_versions(self, thread_id: str, owner_id: str,
                                          changes: list[dict]) -> list[ProjectFile]:
        async with self.connections.begin() as db:
            thread = (await db.execute(select(ThreadRow).where(
                ThreadRow.id == thread_id, ThreadRow.owner_id == owner_id).with_for_update()
            )).scalar_one_or_none()
            if not thread:
                raise KeyError("thread_not_found")
            latest_by_path = {}
            for change in changes:
                path = change["path"]
                latest = (await db.execute(select(ProjectFileRow).where(
                    ProjectFileRow.thread_id == thread_id, ProjectFileRow.path == path,
                ).order_by(ProjectFileRow.version.desc()).limit(1).with_for_update())).scalar_one_or_none()
                expected = change.get("expected_version")
                if expected is None:
                    if latest and not latest.deleted:
                        raise RuntimeError("managed_project_version_conflict")
                elif not latest or latest.deleted or latest.version != expected:
                    raise RuntimeError("managed_project_version_conflict")
                latest_by_path[path] = latest
            result = []
            for change in changes:
                latest = latest_by_path[change["path"]]
                if change["kind"] == "missing":
                    if latest:
                        row = ProjectFileRow(id=identifier(), thread_id=thread_id,
                            path=latest.path, version=latest.version + 1,
                            source_type=latest.source_type, source_turn_id=latest.source_turn_id,
                            sha256=latest.sha256, size=latest.size, mime=latest.mime,
                            object_ref=latest.object_ref, deleted=True, created_at=now())
                        db.add(row); result.append(row)
                    continue
                row, _ = await self._register_project_file_locked(db, thread_id,
                    path=change["path"], source_type=change["source_type"], source_turn_id="",
                    sha256=change["sha256"], size=change["size"], mime=change["mime"],
                    object_ref=change["object_ref"])
                result.append(row)
        return [self.project_file_view(row) for row in result]


    async def rename_project_file(self, file_id: str, owner_id: str, new_path: str) -> ProjectFile:
        async with self.connections.begin() as db:
            source = (await db.execute(select(ProjectFileRow).join(ThreadRow,
                ThreadRow.id == ProjectFileRow.thread_id).where(
                    ProjectFileRow.id == file_id, ThreadRow.owner_id == owner_id,
                ).with_for_update())).scalar_one_or_none()
            if not source or source.deleted:
                raise KeyError("project_file_not_found")
            latest_source = (await db.execute(select(ProjectFileRow).where(
                ProjectFileRow.thread_id == source.thread_id, ProjectFileRow.path == source.path,
            ).order_by(ProjectFileRow.version.desc()).limit(1).with_for_update())).scalar_one()
            if latest_source.id != source.id:
                raise RuntimeError("project_file_version_stale")
            target = (await db.execute(select(ProjectFileRow).where(
                ProjectFileRow.thread_id == source.thread_id, ProjectFileRow.path == new_path,
            ).order_by(ProjectFileRow.version.desc()).limit(1).with_for_update())).scalar_one_or_none()
            if target and not target.deleted:
                raise RuntimeError("project_file_path_exists")
            timestamp = now()
            tombstone = ProjectFileRow(id=identifier(), thread_id=source.thread_id, path=source.path,
                version=source.version + 1, source_type=source.source_type, source_turn_id=source.source_turn_id,
                sha256=source.sha256, size=source.size, mime=source.mime, object_ref=source.object_ref,
                deleted=True, created_at=timestamp)
            row = ProjectFileRow(id=identifier(), thread_id=source.thread_id, path=new_path,
                version=(target.version + 1 if target else 1), source_type=source.source_type,
                source_turn_id=source.source_turn_id, sha256=source.sha256, size=source.size,
                mime=source.mime, object_ref=source.object_ref, deleted=False, created_at=timestamp)
            db.add_all([tombstone, row])
        return self.project_file_view(row)


    async def delete_project_file(self, file_id: str, owner_id: str) -> ProjectFile:
        async with self.connections.begin() as db:
            source = (await db.execute(select(ProjectFileRow).join(ThreadRow,
                ThreadRow.id == ProjectFileRow.thread_id).where(
                    ProjectFileRow.id == file_id, ThreadRow.owner_id == owner_id,
                ).with_for_update())).scalar_one_or_none()
            if not source or source.deleted:
                raise KeyError("project_file_not_found")
            latest = (await db.execute(select(ProjectFileRow).where(
                ProjectFileRow.thread_id == source.thread_id, ProjectFileRow.path == source.path,
            ).order_by(ProjectFileRow.version.desc()).limit(1).with_for_update())).scalar_one()
            if latest.id != source.id:
                raise RuntimeError("project_file_version_stale")
            row = ProjectFileRow(id=identifier(), thread_id=source.thread_id, path=source.path,
                version=source.version + 1, source_type=source.source_type,
                source_turn_id=source.source_turn_id, sha256=source.sha256, size=source.size,
                mime=source.mime, object_ref=source.object_ref, deleted=True, created_at=now())
            db.add(row)
        return self.project_file_view(row)


    async def get_project_file_for_owner(self, file_id: str, owner_id: str) -> ProjectFile | None:
        async with self.connections() as db:
            row = (await db.execute(select(ProjectFileRow).join(ThreadRow,
                ThreadRow.id == ProjectFileRow.thread_id).where(
                    ProjectFileRow.id == file_id, ThreadRow.owner_id == owner_id,
                ))).scalar_one_or_none()
        return self.project_file_view(row) if row else None


    async def resolve_project_file_reference(self, thread_id: str, owner_id: str, *,
                                             file_id: str = "", path: str = "") -> ProjectFile | None:
        async with self.connections() as db:
            if file_id:
                row = (await db.execute(select(ProjectFileRow).join(ThreadRow,
                    ThreadRow.id == ProjectFileRow.thread_id).where(
                        ProjectFileRow.id == file_id, ProjectFileRow.thread_id == thread_id,
                        ThreadRow.owner_id == owner_id,
                    ))).scalar_one_or_none()
                if not row:
                    return None
                latest = (await db.execute(select(ProjectFileRow).where(
                    ProjectFileRow.thread_id == thread_id, ProjectFileRow.path == row.path,
                ).order_by(ProjectFileRow.version.desc()).limit(1))).scalar_one()
                if latest.id != row.id or latest.deleted:
                    return None
            else:
                row = (await db.execute(select(ProjectFileRow).join(ThreadRow,
                    ThreadRow.id == ProjectFileRow.thread_id).where(
                        ProjectFileRow.thread_id == thread_id, ProjectFileRow.path == path,
                        ThreadRow.owner_id == owner_id,
                    ).order_by(ProjectFileRow.version.desc()).limit(1))).scalar_one_or_none()
                if not row or row.deleted:
                    return None
        return self.project_file_view(row)


    async def get_artifact(self, artifact_id: str) -> Artifact | None:
        async with self.connections() as db:
            row = await db.get(ArtifactRow, artifact_id)
        return Artifact.model_validate({key: getattr(row, key) for key in Artifact.model_fields}) if row else None


    async def message_attachment(self, thread_id: str, item_id: str, position: int,
                                 owner_id: str) -> Attachment | None:
        """Resolve the exact upload frozen on a visible chat message, including pending inputs."""
        if position < 0:
            return None
        async with self.connections() as db:
            encoded = await db.scalar(select(ItemRow.payload_json).join(
                ThreadRow, ThreadRow.id == ItemRow.thread_id).where(
                ItemRow.id == item_id, ItemRow.thread_id == thread_id,
                ItemRow.type == ItemType.USER_MESSAGE.value, ThreadRow.owner_id == owner_id))
            if not encoded:
                return None
            payload = json.loads(encoded)
            files = payload.get("attachments") or []
            if payload.get("internal") or position >= len(files):
                return None
            value = Attachment.model_validate(files[position])
            upload = await db.get(UploadRow, self.upload_identity(owner_id, value.object_ref))
            if not upload or upload.sha256 != value.sha256 or upload.size != value.size:
                return None
            return value

    async def get_artifact_for_owner(self, artifact_id: str, owner_id: str) -> Artifact | None:
        async with self.connections() as db:
            row = (await db.execute(select(ArtifactRow).join(TurnRow, TurnRow.id == ArtifactRow.turn_id)
                .join(ThreadRow, ThreadRow.id == TurnRow.thread_id).where(
                    ArtifactRow.id == artifact_id, ThreadRow.owner_id == owner_id))).scalar_one_or_none()
        return Artifact.model_validate({key: getattr(row, key) for key in Artifact.model_fields}) if row else None


    async def validate_job_input_artifacts(self, owner_id: str, thread_id: str,
                                           jobs: tuple[JobRequest, ...]) -> None:
        identities={item.artifact_id for job in jobs for item in job.input_artifacts}
        if not identities:return
        async with self.connections() as db:
            rows=(await db.execute(select(ArtifactRow.id).join(TurnRow,
                TurnRow.id==ArtifactRow.turn_id).join(ThreadRow,
                ThreadRow.id==TurnRow.thread_id).where(ArtifactRow.id.in_(identities),
                TurnRow.thread_id==thread_id,ThreadRow.owner_id==owner_id))).scalars().all()
        if set(rows)!=identities:raise RuntimeError('job_input_artifact_outside_scope')


    async def reusable_upload(self, owner_id: str, digest: str, size: int) -> bool:
        """Only verified uploads by this owner, never a global CAS existence probe."""
        reference = "sha256:" + digest
        async with self.connections() as db:
            row = await db.get(UploadRow, self.upload_identity(owner_id, reference))
            if row is not None:
                return (row.owner_id, row.object_ref, row.sha256, row.size) == (
                    owner_id, reference, digest, size)
            # Direct project uploads have no UploadRow. A later version or a
            # tombstone invalidates that path as evidence of current access.
            newer = aliased(ProjectFileRow)
            superseded = select(newer.id).where(
                newer.thread_id == ProjectFileRow.thread_id, newer.path == ProjectFileRow.path,
                newer.version > ProjectFileRow.version).exists()
            source = await db.scalar(select(ProjectFileRow.thread_id).join(
                ThreadRow, ThreadRow.id == ProjectFileRow.thread_id).where(
                ThreadRow.owner_id == owner_id, ProjectFileRow.source_type == "upload",
                ProjectFileRow.object_ref == reference, ProjectFileRow.sha256 == digest,
                ProjectFileRow.size == size, ProjectFileRow.deleted.is_(False), ~superseded
            ).limit(1))
        return bool(source and not await self.committing_thread_deletions(owner_id, thread_id=source))

    async def record_upload(self, owner_id: str, attachment) -> None:
        async with self.connections.begin() as db:
            values={"id":self.upload_identity(owner_id,attachment.object_ref),
                "owner_id":owner_id,"object_ref":attachment.object_ref,
                "sha256":attachment.sha256,"size":attachment.size,"name":attachment.name,
                "mime":attachment.mime,"created_at":now()}
            dialect=db.bind.dialect.name
            if dialect=="postgresql":
                statement=postgresql_insert(UploadRow).values(**values).on_conflict_do_nothing(
                    index_elements=[UploadRow.id])
            elif dialect=="sqlite":
                statement=sqlite_insert(UploadRow).values(**values).on_conflict_do_nothing(
                    index_elements=[UploadRow.id])
            else:
                raise RuntimeError("upload_idempotency_requires_supported_database")
            await db.execute(statement)


    async def attachments_owned(self, owner_id: str, attachments: list) -> bool:
        if not attachments:
            return True
        async with self.connections() as db:
            for attachment in attachments:
                row = await db.get(UploadRow,self.upload_identity(owner_id,attachment.object_ref))
                if not row or row.sha256 != attachment.sha256 or row.size != attachment.size:
                    return False
        return True

