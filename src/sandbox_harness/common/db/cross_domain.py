"""Typed API/Gateway commands whose source authority is core."""
import asyncio
import json

from sandbox_harness.common.contracts.domain import ItemType,TERMINAL,now
from .models import ArtifactRow,ItemRow,ThreadRow,TurnRow,canonical_digest
from .domain_database import DomainOutbox


class CrossDomainCommands:
    def __init__(self, core, media, sites):
        self.core, self.media, self.sites = core, media, sites

    async def relay_pending(self, limit=100):
        return await self.core.relay_remote(
            {"media":self.media.handoff,"sites":self.sites.handoff},limit=limit)

    async def _deliver_exact(self,command_id,destinations,pending_code,*,maximum_rounds=128):
        """Drive an ordered stream until this exact durable command is ACKed."""
        for _ in range(maximum_rounds):
            async with self.core.connections() as db:
                row=await db.get(DomainOutbox,command_id)
                if row is None:raise RuntimeError("remote_command_missing")
                if row.state=="acknowledged":
                    receipt=json.loads(row.receipt_json)
                    return receipt["result"]
                if row.state=="failed":
                    raise RuntimeError(row.error_code or "remote_delivery_failed")
                if row.state=="waiting_dependency" and row.next_attempt_at is not None:
                    raise RuntimeError(pending_code)
            await self.core.relay_remote(destinations,limit=100)
            await asyncio.sleep(0)
        raise RuntimeError(pending_code)

    async def _turn_scope(self, db, owner_id, thread_id, turn_id):
        version = await self.core.lifecycle.admit(db, owner_id, thread_id)
        thread = await db.get(ThreadRow, thread_id, with_for_update=True)
        if not thread or thread.owner_id != owner_id: raise KeyError("thread_not_found")
        if turn_id:
            turn = await db.get(TurnRow, turn_id, with_for_update=True)
            if not turn or turn.thread_id != thread_id: raise KeyError("turn_not_found")
            if turn.state in {state.value for state in TERMINAL}: raise RuntimeError("turn_terminal")
        return version

    async def create_media_draft(self, owner_id, thread_id, value, *, expires_at,
                                 provider_spec, reference_snapshots=None):
        command_id=canonical_digest(["media.draft",thread_id,value.idempotency_key])
        draft_id=canonical_digest([command_id,"draft"])[:32]
        async with self.core.transaction() as db:
            version=await self._turn_scope(db,owner_id,thread_id,value.turn_id)
            payload={"owner_id":owner_id,"thread_id":thread_id,"turn_id":value.turn_id,
                "owner_generation":version.owner_generation,"thread_generation":version.thread_generation,
                "draft_id":draft_id,"kind":value.kind,"model":value.model,
                "generation_mode":value.generation_mode or "","parameters":value.parameters,
                "references":reference_snapshots or [],"idempotency_key":value.idempotency_key,
                "output_role":value.output_role,"expires_at":expires_at.isoformat()}
            await self.core.enqueue_remote(db,command_id=command_id,target="media",
                kind="media.turn.draft",aggregate_id=canonical_digest([owner_id,thread_id]),
                owner_id=owner_id,thread_id=thread_id,generation=version.thread_generation,payload=payload)
        result=await self._deliver_exact(command_id,{"media":self.media.handoff},
            "media_draft_delivery_pending")
        if result.get("draft_id")!=draft_id:raise RuntimeError("media_draft_receipt_mismatch")
        draft=await self.media.get_media_draft(draft_id,owner_id)
        if not draft:raise RuntimeError("media_draft_delivery_pending")
        return draft,True

    async def seal_media_batch(self, turn_id, thread_id, owner_id):
        command_id=canonical_digest(["media.seal",thread_id,turn_id])
        async with self.core.transaction() as db:
            version=await self._turn_scope(db,owner_id,thread_id,turn_id)
            payload={"owner_id":owner_id,"thread_id":thread_id,"turn_id":turn_id,
                "owner_generation":version.owner_generation,"thread_generation":version.thread_generation}
            await self.core.enqueue_remote(db,command_id=command_id,target="media",
                kind="media.turn.seal",aggregate_id=canonical_digest([owner_id,thread_id]),
                owner_id=owner_id,thread_id=thread_id,generation=version.thread_generation,payload=payload)
        await self._deliver_exact(command_id,{"media":self.media.handoff},
            "media_batch_delivery_pending")
        result=await self.media.media_batch_status(turn_id,owner_id)
        if not result:raise RuntimeError("media_batch_delivery_pending")
        return result

    async def create_site_draft(self, owner_id, thread_id, turn_id, **values):
        command_id=canonical_digest(["site.draft",thread_id,values["idempotency_key"]])
        draft_id=canonical_digest([command_id,"draft"])[:32]
        project_id=canonical_digest([command_id,"project"])[:32]
        expires_at=values["expires_at"];requested_slug=values["slug"]
        payload={key:value for key,value in values.items() if key not in {"expires_at","slug"}}
        async with self.core.transaction() as db:
            version=await self._turn_scope(db,owner_id,thread_id,turn_id)
            payload.update({"owner_id":owner_id,"thread_id":thread_id,"turn_id":turn_id,
                "owner_generation":version.owner_generation,"thread_generation":version.thread_generation,
                "draft_id":draft_id,"project_id":project_id,"requested_slug":requested_slug,
                "expires_at":expires_at.isoformat()})
            await self.core.enqueue_remote(db,command_id=command_id,target="sites",
                kind="site.turn.draft",aggregate_id=canonical_digest([owner_id,thread_id]),
                owner_id=owner_id,thread_id=thread_id,generation=version.thread_generation,payload=payload)
        result=await self._deliver_exact(command_id,{"sites":self.sites.handoff},
            "site_draft_delivery_pending")
        if result.get("draft_id")!=draft_id:raise RuntimeError("site_draft_receipt_mismatch")
        draft=await self.sites.get_site_draft(draft_id,owner_id)
        if not draft:raise RuntimeError("site_draft_delivery_pending")
        return draft,True

    async def promote_media_job_for_thread(self, job_id, thread_id, role):
        if role not in {"workspace","delivery"}:raise ValueError("media_output_role_invalid")
        manifest=await self.media.promotion_manifest(job_id,thread_id)
        command_id=canonical_digest(["media.promote",job_id,role])
        async with self.core.transaction() as db:
            thread=await db.get(ThreadRow,thread_id,with_for_update=True)
            if not thread:raise KeyError("thread_not_found")
            version=await self.core.lifecycle.admit(db,thread.owner_id,thread_id)
            promoted=[];primary_path=""
            for item in manifest["outputs"]:
                path=item["project_path"]
                project,_=await self.core._register_project_file_locked(db,thread_id,path=path,
                    source_type="artifact",source_turn_id=manifest["turn_id"],sha256=item["sha256"],
                    size=item["size"],mime=item["mime"],object_ref=item["object_ref"])
                artifact_id=""
                if role=="delivery":
                    artifact_id=canonical_digest([
                        "media-output-artifact",manifest["turn_id"],item["id"]])[:32]
                    artifact=await db.get(ArtifactRow,artifact_id,with_for_update=True)
                    identity=(manifest["turn_id"],item["filename"],item["sha256"],
                        item["size"],item["mime"],item["object_ref"])
                    if artifact is None:
                        artifact=ArtifactRow(id=artifact_id,turn_id=identity[0],path=identity[1],
                            sha256=identity[2],size=identity[3],mime=identity[4],
                            object_ref=identity[5],partial=False,created_at=now())
                        db.add(artifact)
                    elif (artifact.turn_id,artifact.path,artifact.sha256,artifact.size,
                            artifact.mime,artifact.object_ref)!=identity or artifact.partial:
                        raise RuntimeError("media_delivery_artifact_identity_conflict")
                    item_id=canonical_digest(["media-output-item",artifact_id])[:32]
                    visible=await db.get(ItemRow,item_id,with_for_update=True)
                    payload={"artifact_id":artifact_id,"mime":item["mime"],
                        "size":item["size"],"partial":False,"source":"media",
                        "media_job_id":job_id,"media_output_id":item["id"]}
                    if visible is None:
                        timestamp=now();sequence=await self.core.next_item_sequence(db,thread_id)
                        db.add(ItemRow(id=item_id,thread_id=thread_id,
                            turn_id=manifest["turn_id"],sequence=sequence,
                            type=ItemType.ARTIFACT.value,status="completed",
                            summary=item["filename"],payload_json=json.dumps(payload),
                            created_at=timestamp,updated_at=timestamp))
                    elif (visible.thread_id!=thread_id
                            or visible.turn_id!=manifest["turn_id"]
                            or visible.type!=ItemType.ARTIFACT.value
                            or visible.summary!=item["filename"]
                            or json.loads(visible.payload_json)!=payload):
                        raise RuntimeError("media_delivery_item_identity_conflict")
                promoted.append({key:value for key,value in item.items()
                    if key!="project_path"}|{"project_file_id":project.id})
                if item["role"]=="primary":primary_path=project.path
            if not primary_path:raise RuntimeError("media_job_output_invalid")
            payload={"job_id":job_id,"thread_id":thread_id,"output_role":role,
                "project_path":primary_path,"outputs":promoted}
            await self.core.enqueue_remote(db,command_id=command_id,target="media",
                kind="media.promotion.ack",aggregate_id=job_id,owner_id=thread.owner_id,
                thread_id=thread_id,generation=version.thread_generation,payload=payload)
        await self._deliver_exact(command_id,{"media":self.media.handoff},
            "media_promotion_delivery_pending")
        return {"job_id":job_id,"output_role":role,"project_path":primary_path}
