"""Owner-scoped private Skill drafts, immutable versions and Turn bindings."""
from __future__ import annotations

import json,re,unicodedata
from datetime import timedelta
from pathlib import PurePosixPath

from sqlalchemy import delete,func,or_,select

from sandbox_harness.common.contracts.domain import identifier,now
from .models import (InteractionRow,ThreadRow,TurnRow,TurnUserSkillRow,TurnUserSkillUsageRow,
    UserSkillDraftFileRow,UserSkillDraftRow,UserSkillFileRow,UserSkillOperationRow,
    UserSkillRow,UserSkillVersionRow,canonical_digest,canonical_json)


USER_SKILL_SLUG=re.compile(r"^[a-z][a-z0-9-]{0,62}[a-z0-9]$|^[a-z]$")


def valid_user_skill_path(value:str)->bool:
    path=PurePosixPath(value)
    return bool(value==unicodedata.normalize("NFC",value) and "\\" not in value
        and not path.is_absolute() and 1<=len(path.parts)<=12
        and len(value)<=500 and all(part not in {"",".",".."} and len(part)<=120
        and not part.startswith(".") and not any(ord(character)<32 for character in part)
        for part in path.parts))


class UserSkillTransactions:
    @staticmethod
    def _set_user_skill_state(row,state,timestamp):
        if row.state==state:return False
        row.state=state
        if state in {"DISABLED","DELETED"}:
            row.default_enabled=False
        if state=="DELETED":
            row.deleted_at=timestamp
        else:row.deleted_at=None
        row.generation+=1;row.updated_at=timestamp
        return True

    @staticmethod
    def _mark_user_skill_deleted(row,timestamp):
        UserSkillTransactions._set_user_skill_state(row,"DELETED",timestamp)

    @staticmethod
    def user_skill_view(row,version=None,draft=None):
        return {"id":row.id,"slug":row.slug,"name":row.name,"description":row.description,
            "state":row.state,"default_enabled":row.default_enabled,
            "active_version_id":row.active_version_id,
            "active_version":version.version if version else None,
            "active_digest":version.digest if version else "",
            "draft_id":draft.id if draft else "","draft_state":draft.state if draft else "",
            "generation":row.generation,"created_at":row.created_at,"updated_at":row.updated_at}

    async def list_user_skills(self,owner_id,*,include_deleted=False):
        async with self.connections() as db:
            query=select(UserSkillRow).where(UserSkillRow.owner_id==owner_id)
            if not include_deleted:query=query.where(UserSkillRow.state!="DELETED")
            rows=list((await db.scalars(query.order_by(UserSkillRow.updated_at.desc()))).all())
            versions={row.id:await db.get(UserSkillVersionRow,row.active_version_id)
                for row in rows if row.active_version_id}
            drafts={row.skill_id:row for row in (await db.scalars(select(UserSkillDraftRow).where(
                UserSkillDraftRow.owner_id==owner_id))).all()}
            return [self.user_skill_view(row,versions.get(row.id),drafts.get(row.id)) for row in rows]

    async def get_user_skill(self,skill_id,owner_id,*,include_deleted=False):
        async with self.connections() as db:
            row=await db.get(UserSkillRow,skill_id)
            if not row or row.owner_id!=owner_id or row.state=="DELETED" and not include_deleted:
                return None
            version=await db.get(UserSkillVersionRow,row.active_version_id) if row.active_version_id else None
            draft=await db.scalar(select(UserSkillDraftRow).where(
                UserSkillDraftRow.skill_id==skill_id))
            return self.user_skill_view(row,version,draft)

    async def create_user_skill(self,owner_id,slug,name,description,initial_file):
        if not USER_SKILL_SLUG.fullmatch(slug):raise ValueError("user_skill_slug_invalid")
        timestamp=now();skill_id=identifier();draft_id=identifier()
        async with self.transaction() as db:
            if await db.scalar(select(UserSkillRow.id).where(
                    UserSkillRow.owner_id==owner_id,UserSkillRow.slug==slug)):
                raise RuntimeError("user_skill_slug_conflict")
            db.add(UserSkillRow(id=skill_id,owner_id=owner_id,slug=slug,name=name,
                description=description,state="ACTIVE",default_enabled=True,
                active_version_id="",generation=1,created_at=timestamp,updated_at=timestamp))
            db.add(UserSkillDraftRow(id=draft_id,skill_id=skill_id,owner_id=owner_id,
                base_version_id="",state="DRAFT",error_code="",generation=1,
                created_at=timestamp,updated_at=timestamp))
            db.add(UserSkillDraftFileRow(id=identifier(),draft_id=draft_id,path="SKILL.md",
                created_at=timestamp,updated_at=timestamp,**initial_file))
        return await self.get_user_skill(skill_id,owner_id)

    async def install_user_skill(self,owner_id,slug,name,description,files,*,max_count,max_versions,
                                 default_enabled=True):
        if not USER_SKILL_SLUG.fullmatch(slug):raise ValueError("user_skill_slug_invalid")
        if not files or not any(path=="SKILL.md" for path,_ in files):
            raise ValueError("user_skill_entry_missing")
        paths=[path for path,_ in files]
        if len(paths)!=len(set(paths)) or any(not valid_user_skill_path(path) for path in paths):
            raise ValueError("user_skill_file_invalid")
        timestamp=now();skill_id=identifier();version_id=identifier()
        async with self.transaction() as db:
            existing=await db.scalar(select(UserSkillRow).where(
                UserSkillRow.owner_id==owner_id,UserSkillRow.slug==slug).with_for_update())
            if existing:
                version=await db.get(UserSkillVersionRow,existing.active_version_id)
                current=list((await db.scalars(select(UserSkillFileRow).where(
                    UserSkillFileRow.version_id==existing.active_version_id))).all()) if version else []
                expected=sorted((path,value["sha256"],value["size"]) for path,value in files)
                actual=sorted((row.path,row.sha256,row.size) for row in current)
                if existing.state!="DELETED" and expected==actual:
                    return {**self.user_skill_view(existing,version),"replayed":True}
                number=(await db.scalar(select(func.max(UserSkillVersionRow.version)).where(
                    UserSkillVersionRow.skill_id==existing.id)) or 0)+1
                if number>max_versions:raise RuntimeError("user_skill_version_limit")
                manifest={"skill_id":existing.id,"slug":slug,"name":name,
                    "description":description,"files":[{"path":path,"sha256":value["sha256"],
                        "size":value["size"],"mime":value["mime"]} for path,value in files]}
                version=UserSkillVersionRow(id=version_id,skill_id=existing.id,owner_id=owner_id,
                    version=number,digest=canonical_digest(manifest),
                    manifest_json=canonical_json(manifest),state="READY",created_at=timestamp)
                db.add(version)
                for path,value in files:db.add(UserSkillFileRow(id=identifier(),
                    version_id=version_id,path=path,**value))
                existing.name=name;existing.description=description
                if existing.state=="DELETED":existing.state="ACTIVE"
                existing.deleted_at=None;existing.active_version_id=version_id
                existing.generation+=1;existing.updated_at=timestamp
                installed_id=existing.id
            else:
                count=await db.scalar(select(func.count()).select_from(UserSkillRow).where(
                    UserSkillRow.owner_id==owner_id,UserSkillRow.state!="DELETED"))
                if count>=max_count:raise RuntimeError("user_skill_count_limit")
                manifest={"skill_id":skill_id,"slug":slug,"name":name,
                    "description":description,"files":[{"path":path,"sha256":value["sha256"],
                        "size":value["size"],"mime":value["mime"]} for path,value in files]}
                digest=canonical_digest(manifest)
                skill=UserSkillRow(id=skill_id,owner_id=owner_id,slug=slug,name=name,
                    description=description,state="ACTIVE",default_enabled=default_enabled,
                    active_version_id=version_id,generation=1,created_at=timestamp,updated_at=timestamp)
                version=UserSkillVersionRow(id=version_id,skill_id=skill_id,owner_id=owner_id,
                    version=1,digest=digest,manifest_json=canonical_json(manifest),state="READY",
                    created_at=timestamp)
                db.add(skill);db.add(version)
                for path,value in files:db.add(UserSkillFileRow(id=identifier(),version_id=version_id,
                    path=path,**value))
                installed_id=skill_id
        return {**await self.get_user_skill(installed_id,owner_id),"replayed":False}

    async def ensure_user_skill_draft(self,skill_id,owner_id):
        timestamp=now()
        async with self.transaction() as db:
            skill=await db.get(UserSkillRow,skill_id,with_for_update=True)
            if not skill or skill.owner_id!=owner_id or skill.state=="DELETED":raise KeyError("user_skill_not_found")
            draft=await db.scalar(select(UserSkillDraftRow).where(
                UserSkillDraftRow.skill_id==skill_id).with_for_update())
            if draft:return draft.id
            draft=UserSkillDraftRow(id=identifier(),skill_id=skill.id,owner_id=owner_id,
                base_version_id=skill.active_version_id,state="DRAFT",error_code="",generation=1,
                created_at=timestamp,updated_at=timestamp);db.add(draft)
            if skill.active_version_id:
                files=list((await db.scalars(select(UserSkillFileRow).where(
                    UserSkillFileRow.version_id==skill.active_version_id))).all())
                for row in files:db.add(UserSkillDraftFileRow(id=identifier(),draft_id=draft.id,
                    path=row.path,object_ref=row.object_ref,sha256=row.sha256,size=row.size,mime=row.mime,
                    created_at=timestamp,updated_at=timestamp))
            return draft.id

    async def list_user_skill_draft_files(self,skill_id,owner_id,*,include_object_refs=False):
        async with self.connections() as db:
            draft=await db.scalar(select(UserSkillDraftRow).where(
                UserSkillDraftRow.skill_id==skill_id,UserSkillDraftRow.owner_id==owner_id))
            if not draft:raise KeyError("user_skill_draft_not_found")
            rows=(await db.scalars(select(UserSkillDraftFileRow).where(
                UserSkillDraftFileRow.draft_id==draft.id).order_by(UserSkillDraftFileRow.path))).all()
            return [{"id":row.id,"path":row.path,"sha256":row.sha256,"size":row.size,
                "mime":row.mime,**({"object_ref":row.object_ref} if include_object_refs else {})}
                for row in rows]

    async def get_user_skill_draft_file(self,skill_id,owner_id,path):
        async with self.connections() as db:
            draft=await db.scalar(select(UserSkillDraftRow).where(
                UserSkillDraftRow.skill_id==skill_id,UserSkillDraftRow.owner_id==owner_id))
            if not draft:return None
            row=await db.scalar(select(UserSkillDraftFileRow).where(
                UserSkillDraftFileRow.draft_id==draft.id,UserSkillDraftFileRow.path==path))
            return ({"id":row.id,"path":row.path,"sha256":row.sha256,"size":row.size,
                "mime":row.mime,"object_ref":row.object_ref} if row else None)

    async def list_user_skill_versions(self,skill_id,owner_id):
        async with self.connections() as db:
            skill=await db.get(UserSkillRow,skill_id)
            if not skill or skill.owner_id!=owner_id:raise KeyError("user_skill_not_found")
            rows=(await db.scalars(select(UserSkillVersionRow).where(
                UserSkillVersionRow.skill_id==skill_id).order_by(
                    UserSkillVersionRow.version.desc()))).all()
            return [{"id":row.id,"version":row.version,"digest":row.digest,"state":row.state,
                "created_at":row.created_at,"active":row.id==skill.active_version_id} for row in rows]

    async def activate_user_skill_version(self,skill_id,version_id,owner_id):
        async with self.transaction() as db:
            skill=await db.get(UserSkillRow,skill_id,with_for_update=True)
            version=await db.get(UserSkillVersionRow,version_id)
            if (not skill or skill.owner_id!=owner_id or skill.state=="DELETED" or not version
                    or version.skill_id!=skill.id or version.state!="READY"):
                raise KeyError("user_skill_version_not_found")
            skill.active_version_id=version.id;skill.generation+=1;skill.updated_at=now()

    async def put_user_skill_draft_file(self,skill_id,owner_id,path,value):
        if not valid_user_skill_path(path):raise ValueError("user_skill_path_invalid")
        timestamp=now()
        async with self.transaction() as db:
            draft=await db.scalar(select(UserSkillDraftRow).where(
                UserSkillDraftRow.skill_id==skill_id,UserSkillDraftRow.owner_id==owner_id)
                .with_for_update())
            if not draft:raise KeyError("user_skill_draft_not_found")
            row=await db.scalar(select(UserSkillDraftFileRow).where(
                UserSkillDraftFileRow.draft_id==draft.id,UserSkillDraftFileRow.path==path)
                .with_for_update())
            conflict=await db.scalar(select(UserSkillDraftFileRow.path).where(
                UserSkillDraftFileRow.draft_id==draft.id,
                func.lower(UserSkillDraftFileRow.path)==path.lower(),
                UserSkillDraftFileRow.path!=path))
            if conflict:raise ValueError("user_skill_path_conflict")
            if row:
                row.object_ref=value["object_ref"];row.sha256=value["sha256"]
                row.size=value["size"];row.mime=value["mime"];row.updated_at=timestamp
            else:db.add(UserSkillDraftFileRow(id=identifier(),draft_id=draft.id,path=path,
                created_at=timestamp,updated_at=timestamp,**value))
            draft.generation+=1;draft.state="DRAFT";draft.error_code="";draft.updated_at=timestamp

    async def put_user_skill_draft_files(self,skill_id,owner_id,values):
        timestamp=now()
        async with self.transaction() as db:
            draft=await db.scalar(select(UserSkillDraftRow).where(
                UserSkillDraftRow.skill_id==skill_id,UserSkillDraftRow.owner_id==owner_id)
                .with_for_update())
            if not draft:raise KeyError("user_skill_draft_not_found")
            for path,value in values:
                if not valid_user_skill_path(path):raise ValueError("user_skill_path_invalid")
                row=await db.scalar(select(UserSkillDraftFileRow).where(
                    UserSkillDraftFileRow.draft_id==draft.id,UserSkillDraftFileRow.path==path)
                    .with_for_update())
                conflict=await db.scalar(select(UserSkillDraftFileRow.path).where(
                    UserSkillDraftFileRow.draft_id==draft.id,
                    func.lower(UserSkillDraftFileRow.path)==path.lower(),
                    UserSkillDraftFileRow.path!=path))
                if conflict:raise ValueError("user_skill_path_conflict")
                if row:
                    row.object_ref=value["object_ref"];row.sha256=value["sha256"]
                    row.size=value["size"];row.mime=value["mime"];row.updated_at=timestamp
                else:db.add(UserSkillDraftFileRow(id=identifier(),draft_id=draft.id,path=path,
                    created_at=timestamp,updated_at=timestamp,**value))
            draft.generation+=1;draft.state="DRAFT";draft.error_code="";draft.updated_at=timestamp

    async def delete_user_skill_draft_file(self,skill_id,owner_id,path):
        async with self.transaction() as db:
            draft=await db.scalar(select(UserSkillDraftRow).where(
                UserSkillDraftRow.skill_id==skill_id,UserSkillDraftRow.owner_id==owner_id)
                .with_for_update())
            if not draft:raise KeyError("user_skill_draft_not_found")
            row=await db.scalar(select(UserSkillDraftFileRow).where(
                UserSkillDraftFileRow.draft_id==draft.id,UserSkillDraftFileRow.path==path))
            if not row:raise KeyError("user_skill_file_not_found")
            await db.delete(row);draft.generation+=1;draft.updated_at=now()

    async def publish_user_skill(self,skill_id,owner_id):
        timestamp=now()
        async with self.transaction() as db:
            skill=await db.get(UserSkillRow,skill_id,with_for_update=True)
            draft=await db.scalar(select(UserSkillDraftRow).where(
                UserSkillDraftRow.skill_id==skill_id,UserSkillDraftRow.owner_id==owner_id)
                .with_for_update())
            if not skill or skill.owner_id!=owner_id or skill.state=="DELETED" or not draft:
                raise KeyError("user_skill_not_found")
            files=list((await db.scalars(select(UserSkillDraftFileRow).where(
                UserSkillDraftFileRow.draft_id==draft.id).order_by(UserSkillDraftFileRow.path))).all())
            if not files or files[0].path!="SKILL.md" and not any(row.path=="SKILL.md" for row in files):
                raise ValueError("user_skill_entry_missing")
            manifest={"skill_id":skill.id,"slug":skill.slug,"name":skill.name,
                "description":skill.description,"files":[{"path":row.path,"sha256":row.sha256,
                    "size":row.size,"mime":row.mime} for row in files]}
            digest=canonical_digest(manifest)
            existing=await db.scalar(select(UserSkillVersionRow).where(
                UserSkillVersionRow.skill_id==skill.id,UserSkillVersionRow.digest==digest))
            if existing:version=existing
            else:
                number=(await db.scalar(select(func.max(UserSkillVersionRow.version)).where(
                    UserSkillVersionRow.skill_id==skill.id)) or 0)+1
                version=UserSkillVersionRow(id=identifier(),skill_id=skill.id,owner_id=owner_id,
                    version=number,digest=digest,manifest_json=canonical_json(manifest),state="READY",
                    created_at=timestamp);db.add(version)
                for row in files:db.add(UserSkillFileRow(id=identifier(),version_id=version.id,
                    path=row.path,object_ref=row.object_ref,sha256=row.sha256,size=row.size,mime=row.mime))
            skill.active_version_id=version.id;skill.generation+=1;skill.updated_at=timestamp
            await db.execute(delete(UserSkillDraftFileRow).where(
                UserSkillDraftFileRow.draft_id==draft.id));await db.delete(draft)
            return {"skill_id":skill.id,"version_id":version.id,"version":version.version,
                "digest":version.digest,"manifest":manifest}

    async def update_user_skill(self,skill_id,owner_id,*,name=None,description=None,default_enabled=None):
        async with self.transaction() as db:
            row=await db.get(UserSkillRow,skill_id,with_for_update=True)
            if not row or row.owner_id!=owner_id or row.state=="DELETED":raise KeyError("user_skill_not_found")
            if name is not None:row.name=name
            if description is not None:row.description=description
            if default_enabled is not None:row.default_enabled=default_enabled
            row.generation+=1;row.updated_at=now()

    async def delete_user_skill(self,skill_id,owner_id):
        async with self.transaction() as db:
            row=await db.get(UserSkillRow,skill_id,with_for_update=True)
            if not row or row.owner_id!=owner_id:raise KeyError("user_skill_not_found")
            self._mark_user_skill_deleted(row,now())

    async def set_user_skill_enabled(self,skill_id,owner_id,enabled):
        async with self.transaction() as db:
            row=await db.get(UserSkillRow,skill_id,with_for_update=True)
            if not row or row.owner_id!=owner_id or row.state=="DELETED":
                raise KeyError("user_skill_not_found")
            self._set_user_skill_state(row,"ACTIVE" if enabled else "DISABLED",now())

    async def restore_user_skill(self,skill_id,owner_id):
        async with self.transaction() as db:
            row=await db.get(UserSkillRow,skill_id,with_for_update=True)
            if not row or row.owner_id!=owner_id:raise KeyError("user_skill_not_found")
            self._set_user_skill_state(row,"ACTIVE",now())

    async def create_user_skill_url_import(self,skill_id,owner_id,url):
        timestamp=now();identity=identifier()
        async with self.transaction() as db:
            skill=await db.get(UserSkillRow,skill_id)
            draft=await db.scalar(select(UserSkillDraftRow).where(
                UserSkillDraftRow.skill_id==skill_id,UserSkillDraftRow.owner_id==owner_id))
            if not skill or skill.owner_id!=owner_id or skill.state=="DELETED" or not draft:
                raise KeyError("user_skill_draft_not_found")
            active=await db.scalar(select(UserSkillOperationRow).where(
                UserSkillOperationRow.skill_id==skill_id,
                UserSkillOperationRow.state.in_(["PENDING","RUNNING"])).with_for_update())
            if active:
                if json.loads(active.request_json).get("url")==url:return active.id
                raise RuntimeError("user_skill_import_in_progress")
            db.add(UserSkillOperationRow(id=identity,owner_id=owner_id,skill_id=skill_id,
                draft_id=draft.id,kind="url_import",state="PENDING",
                request_json=canonical_json({"url":url,"draft_generation":draft.generation}),
                claim_owner="",attempts=0,
                error_code="",created_at=timestamp,updated_at=timestamp))
        return identity

    async def get_user_skill_operation(self,operation_id,owner_id):
        async with self.connections() as db:
            row=await db.get(UserSkillOperationRow,operation_id)
            if not row or row.owner_id!=owner_id:return None
            return {"operation_id":row.id,"skill_id":row.skill_id,"kind":row.kind,
                "state":row.state,"error_code":row.error_code,"attempts":row.attempts,
                "created_at":row.created_at,"updated_at":row.updated_at}

    async def claim_user_skill_operations(self,owner,*,limit,lease_seconds,max_attempts=5):
        timestamp=now()
        async with self.transaction() as db:
            rows=list((await db.scalars(select(UserSkillOperationRow).where(
                UserSkillOperationRow.state.in_(["PENDING","RUNNING"]),or_(
                UserSkillOperationRow.claim_expires_at.is_(None),
                UserSkillOperationRow.claim_expires_at<=timestamp)).order_by(
                    UserSkillOperationRow.created_at).limit(limit).with_for_update(
                        skip_locked=True))).all())
            result=[]
            for row in rows:
                if row.attempts>=max_attempts:
                    row.state="FAILED";row.error_code="user_skill_import_retry_exhausted"
                    row.claim_owner="";row.claim_expires_at=None;row.updated_at=timestamp;continue
                skill=await db.get(UserSkillRow,row.skill_id)
                if not skill or skill.state=="DELETED":
                    row.state="OBSOLETE";row.updated_at=timestamp;continue
                row.state="RUNNING";row.claim_owner=owner
                row.claim_expires_at=timestamp+timedelta(seconds=lease_seconds)
                row.attempts+=1;row.updated_at=timestamp
                result.append({"id":row.id,"owner_id":row.owner_id,"skill_id":row.skill_id,
                    "draft_id":row.draft_id,"kind":row.kind,"request":json.loads(row.request_json)})
            return result

    async def finish_user_skill_operation(self,operation_id,owner,*,files=None,error_code=""):
        timestamp=now()
        async with self.transaction() as db:
            row=await db.get(UserSkillOperationRow,operation_id,with_for_update=True)
            if not row or row.claim_owner!=owner or row.state!="RUNNING":return False
            skill=await db.get(UserSkillRow,row.skill_id)
            draft=await db.get(UserSkillDraftRow,row.draft_id,with_for_update=True)
            request=json.loads(row.request_json)
            if not skill or skill.state=="DELETED" or not draft:
                row.state="OBSOLETE";row.claim_owner="";row.claim_expires_at=None
                row.updated_at=timestamp;return True
            if draft.generation!=request.get("draft_generation"):
                row.state="OBSOLETE";row.claim_owner="";row.claim_expires_at=None
                row.updated_at=timestamp;return True
            if error_code:
                row.state="FAILED";row.error_code=error_code
            else:
                for path,value in files or []:
                    current=await db.scalar(select(UserSkillDraftFileRow).where(
                        UserSkillDraftFileRow.draft_id==draft.id,
                        UserSkillDraftFileRow.path==path).with_for_update())
                    if current:
                        current.object_ref=value["object_ref"];current.sha256=value["sha256"]
                        current.size=value["size"];current.mime=value["mime"];current.updated_at=timestamp
                    else:db.add(UserSkillDraftFileRow(id=identifier(),draft_id=draft.id,path=path,
                        created_at=timestamp,updated_at=timestamp,**value))
                draft.generation+=1;draft.updated_at=timestamp
                row.state="COMPLETED";row.error_code=""
            row.claim_owner="";row.claim_expires_at=None;row.updated_at=timestamp
            return True

    async def freeze_turn_user_skills(self,db,turn,owner_id,requested,*,inherit_turn_id=""):
        if inherit_turn_id:
            inherited=list((await db.scalars(select(TurnUserSkillRow).where(
                TurnUserSkillRow.turn_id==inherit_turn_id))).all())
            for row in inherited:db.add(TurnUserSkillRow(id=identifier(),turn_id=turn.id,
                skill_id=row.skill_id,version_id=row.version_id,slug=row.slug,digest=row.digest,
                mode=row.mode,manifest_json=row.manifest_json,created_at=now()))
            return
        query=select(UserSkillRow).where(UserSkillRow.owner_id==owner_id,
            UserSkillRow.state=="ACTIVE",UserSkillRow.active_version_id!="")
        explicit=requested is not None
        if explicit:
            values=list(dict.fromkeys(requested));query=query.where(UserSkillRow.id.in_(values or [""]))
        else:query=query.where(UserSkillRow.default_enabled==True)
        skills=list((await db.scalars(query)).all())
        if explicit and len(skills)!=len(set(requested)):raise ValueError("user_skill_not_found")
        if len(skills)>20:raise ValueError("user_skill_turn_count_limit")
        for skill in skills:
            version=await db.get(UserSkillVersionRow,skill.active_version_id)
            if not version or version.state!="READY":raise RuntimeError("user_skill_version_unavailable")
            db.add(TurnUserSkillRow(id=identifier(),turn_id=turn.id,skill_id=skill.id,
                version_id=version.id,slug=skill.slug,digest=version.digest,
                mode="required" if explicit else "auto",manifest_json=version.manifest_json,
                created_at=now()))

    async def turn_user_skills(self,turn_id):
        async with self.connections() as db:
            rows=list((await db.scalars(select(TurnUserSkillRow).where(
                TurnUserSkillRow.turn_id==turn_id).order_by(TurnUserSkillRow.slug))).all())
            result=[]
            for row in rows:
                files=list((await db.scalars(select(UserSkillFileRow).where(
                    UserSkillFileRow.version_id==row.version_id).order_by(UserSkillFileRow.path))).all())
                result.append({"skill_id":row.skill_id,"version_id":row.version_id,"slug":row.slug,
                    "digest":row.digest,"mode":row.mode,"manifest":json.loads(row.manifest_json),
                    "files":[{"path":item.path,"object_ref":item.object_ref,"sha256":item.sha256,
                        "size":item.size,"mime":item.mime} for item in files]})
            return result

    async def _record_turn_user_skill_usage(self,db,turn_id,payload):
        skill_id=str(payload.get("skill_id") or "");script=bool(payload.get("script"))
        binding=await db.scalar(select(TurnUserSkillRow).where(
            TurnUserSkillRow.turn_id==turn_id,TurnUserSkillRow.skill_id==skill_id))
        if not binding:raise ValueError("user_skill_not_frozen")
        row=await db.scalar(select(TurnUserSkillUsageRow).where(
            TurnUserSkillUsageRow.turn_id==turn_id,TurnUserSkillUsageRow.skill_id==skill_id)
            .with_for_update());timestamp=now()
        if row:
            row.activation_count+=1;row.script_run_count+=1 if script else 0;row.updated_at=timestamp
        else:db.add(TurnUserSkillUsageRow(id=identifier(),turn_id=turn_id,skill_id=skill_id,
            version_id=binding.version_id,activation_count=1,script_run_count=1 if script else 0,
            activated_at=timestamp,created_at=timestamp,updated_at=timestamp))

    async def record_turn_user_skill_usage(self,turn_id,payload):
        async with self.transaction() as db:
            await self._record_turn_user_skill_usage(db,turn_id,payload)

    async def required_turn_user_skills_missing(self,db,turn_id):
        required=list((await db.scalars(select(TurnUserSkillRow).where(
            TurnUserSkillRow.turn_id==turn_id,TurnUserSkillRow.mode=="required"))).all())
        used=set((await db.scalars(select(TurnUserSkillUsageRow.skill_id).where(
            TurnUserSkillUsageRow.turn_id==turn_id))).all())
        approvals=list((await db.execute(select(InteractionRow.request_json,
            InteractionRow.response_json).where(InteractionRow.turn_id==turn_id,
            InteractionRow.kind=="approval",InteractionRow.status.in_(["responding","responded"])))).all())
        deleted={request.get("skill_id") for request,response in (
            (json.loads(request_json),json.loads(response_json))
            for request_json,response_json in approvals)
            if request.get("skill_action")=="delete" and response.get("action")=="approve"}
        return [row.slug for row in required if row.skill_id not in used|deleted]

    async def required_user_skills_missing(self,turn_id):
        async with self.connections() as db:
            return await self.required_turn_user_skills_missing(db,turn_id)

    async def purge_deleted_user_skills(self,before,limit):
        async with self.transaction() as db:
            rows=list((await db.scalars(select(UserSkillRow).where(
                UserSkillRow.state=="DELETED",UserSkillRow.deleted_at<before).order_by(
                    UserSkillRow.deleted_at).limit(limit).with_for_update(skip_locked=True))).all())
            purged=[]
            for skill in rows:
                if await db.scalar(select(TurnUserSkillRow.id).where(
                        TurnUserSkillRow.skill_id==skill.id).limit(1)):continue
                draft_ids=select(UserSkillDraftRow.id).where(UserSkillDraftRow.skill_id==skill.id)
                version_ids=select(UserSkillVersionRow.id).where(UserSkillVersionRow.skill_id==skill.id)
                await db.execute(delete(UserSkillDraftFileRow).where(
                    UserSkillDraftFileRow.draft_id.in_(draft_ids)))
                await db.execute(delete(UserSkillOperationRow).where(
                    UserSkillOperationRow.skill_id==skill.id))
                await db.execute(delete(UserSkillDraftRow).where(UserSkillDraftRow.skill_id==skill.id))
                await db.execute(delete(UserSkillFileRow).where(
                    UserSkillFileRow.version_id.in_(version_ids)))
                await db.execute(delete(UserSkillVersionRow).where(
                    UserSkillVersionRow.skill_id==skill.id))
                await db.delete(skill);purged.append(skill.id)
            return purged
