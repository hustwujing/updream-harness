"""Persistence and lease-fenced delivery for standalone tasks."""
import json
from datetime import timedelta

from sqlalchemy import and_, case, delete, func, or_, select

from sandbox_harness.common.contracts.domain import identifier, now
from .models import (ArtifactRow, ExternalTaskPrincipalRow, InternalTaskNonceRow, InternalTaskRow,
                     ItemRow,JobArtifactRow, JobGroupRow, JobRow, OwnerAdmissionRow, TaskProjectionDirtyRow,
                     ThreadRow,TurnOrderRow,TurnUserSkillRow, TurnRow,
                     canonical_digest,canonical_json)


class InternalTaskTransactions:
    async def _mark_internal_task_projection(self, db, task_id, *, urgency=1,
                                             delay_milliseconds=None):
        if delay_milliseconds is None:
            delay_milliseconds = (0 if urgency == 0 else
                getattr(self, "task_projection_coalesce_milliseconds", 800))
        if urgency not in {0, 1} or delay_milliseconds < 0:
            raise ValueError("task_projection_dirty_invalid")
        task = await db.get(InternalTaskRow, task_id, with_for_update=True)
        if task is None:
            return None
        timestamp = now()
        task.projection_generation += 1
        due_at = timestamp + timedelta(milliseconds=delay_milliseconds)
        if db.bind.dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        statement = insert(TaskProjectionDirtyRow).values(task_id=task.id,
            owner_id=task.owner_id, generation=task.projection_generation,
            urgency=urgency, due_at=due_at, claim_id="", claim_owner="",
            claim_expires_at=None, created_at=timestamp, updated_at=timestamp)
        statement = statement.on_conflict_do_update(
            index_elements=[TaskProjectionDirtyRow.task_id], set_={
                "generation": task.projection_generation,
                "urgency": case((TaskProjectionDirtyRow.urgency > urgency, urgency),
                    else_=TaskProjectionDirtyRow.urgency),
                "due_at": case((TaskProjectionDirtyRow.due_at > due_at, due_at),
                    else_=TaskProjectionDirtyRow.due_at),
                "updated_at": timestamp,
            })
        await db.execute(statement)
        return task.projection_generation

    async def mark_internal_task_projection(self, task_id, *, urgency=1,
                                            delay_milliseconds=None):
        async with self.transaction() as db:
            return await self._mark_internal_task_projection(db, task_id,
                urgency=urgency, delay_milliseconds=delay_milliseconds)

    async def claim_internal_task_projections(self, owner, *, limit, lease_seconds):
        if not owner or not 1 <= limit <= 512 or not 5 <= lease_seconds <= 300:
            raise ValueError("task_projection_claim_invalid")
        timestamp = now()
        async with self.transaction() as db:
            rows = list((await db.scalars(select(TaskProjectionDirtyRow).where(
                TaskProjectionDirtyRow.due_at <= timestamp,
                or_(TaskProjectionDirtyRow.claim_expires_at.is_(None),
                    TaskProjectionDirtyRow.claim_expires_at <= timestamp))
                .order_by(TaskProjectionDirtyRow.urgency, TaskProjectionDirtyRow.due_at,
                    TaskProjectionDirtyRow.task_id).limit(limit)
                .with_for_update(skip_locked=True))).all())
            for row in rows:
                row.claim_id = identifier()
                row.claim_owner = owner
                row.claim_expires_at = timestamp + timedelta(seconds=lease_seconds)
                row.updated_at = timestamp
            return [{"task_id":row.task_id, "owner_id":row.owner_id,
                     "generation":row.generation, "urgency":row.urgency,
                     "claim_id":row.claim_id} for row in rows]

    async def finish_internal_task_projection(self, task_id, claim_id, generation, *,
                                              completed, retry_seconds=0):
        timestamp = now()
        async with self.transaction() as db:
            row = await db.get(TaskProjectionDirtyRow, task_id, with_for_update=True)
            if row is None or row.claim_id != claim_id:
                return "stale"
            if completed and row.generation == generation:
                await db.delete(row)
                return "completed"
            row.claim_id = ""
            row.claim_owner = ""
            row.claim_expires_at = None
            row.due_at = timestamp + timedelta(seconds=max(0, retry_seconds))
            row.updated_at = timestamp
            return "updated" if row.generation != generation else "retry"

    async def task_projection_source(self, task_id):
        async with self.connections() as db:
            task = await db.get(InternalTaskRow, task_id)
            return ({"task_id":task.id, "owner_id":task.owner_id,
                     "generation":task.projection_generation,
                     "terminal":task.finished_at is not None}
                    if task else None)

    async def record_internal_task_projected(self, task_id, generation, status):
        async with self.transaction() as db:
            task=await db.get(InternalTaskRow,task_id,with_for_update=True)
            if not task or task.projection_generation!=generation:
                return False
            task.observed_at=now()
            task.projected_status=status
            if status in {"SUCCEEDED","FAILED","CANCELLED"} and task.finished_at is None:
                task.finished_at=now()
            return True

    async def claim_internal_task_nonce(self, appid, nonce, expires_at):
        if getattr(self, "events", None):
            ttl=max(1,int((expires_at-now()).total_seconds()))
            return await self.events.claim_task_nonce(appid,nonce,ttl)
        nonce_id = canonical_digest(["internal-task-nonce", appid, nonce])
        async with self.transaction() as db:
            if db.bind.dialect.name == "postgresql":
                from sqlalchemy.dialects.postgresql import insert
            else:
                from sqlalchemy.dialects.sqlite import insert
            result = await db.scalar(insert(InternalTaskNonceRow).values(id=nonce_id, expires_at=expires_at)
                .on_conflict_do_nothing(index_elements=[InternalTaskNonceRow.id])
                .returning(InternalTaskNonceRow.id))
            return result is not None

    async def prune_internal_task_nonces(self):
        async with self.transaction() as db:
            await db.execute(delete(InternalTaskNonceRow).where(InternalTaskNonceRow.expires_at <= now()))

    async def external_task_owner(self, appid, extern_user_id, *, create=False):
        key = (appid, extern_user_id)
        candidate_id = canonical_digest(["internal-task-client", *key])
        if not create:
            return candidate_id
        async with self.transaction() as db:
            await self.handoff._identity_lock(db, "external-task-principal", candidate_id)
            principal = await db.get(ExternalTaskPrincipalRow, key)
            if principal:
                return principal.principal_owner_id
            db.add(ExternalTaskPrincipalRow(appid=appid, extern_user_id=extern_user_id,
                principal_owner_id=candidate_id, created_at=now()))
            return candidate_id

    async def reserve_internal_task(self, owner_id, client_id, key, digest, profile, title,
                                    execution_kind="agent",priority=None,*,
                                    expected_deliverables=(),
                                    global_limit=None,app_limit=None,owner_limit=None):
        task_id = canonical_digest(["internal-task", owner_id, key])[:32]
        async with self.transaction() as db:
            await self.handoff._identity_lock(db, "internal-task", task_id)
            task = await db.get(InternalTaskRow, task_id)
            if task:
                if task.owner_id != owner_id or task.request_digest != digest:
                    raise RuntimeError("idempotency_conflict")
                return task_id
            if global_limit is not None:
                await self.handoff._identity_lock(db,"internal-task-cap","global")
                global_count=await db.scalar(select(func.count()).select_from(InternalTaskRow).where(
                    InternalTaskRow.finished_at.is_(None)))
                if global_count>=global_limit:raise RuntimeError("task_queue_global_limit")
            if app_limit is not None:
                await self.handoff._identity_lock(db,"internal-task-cap-app",client_id or "browser")
                app_count=await db.scalar(select(func.count()).select_from(InternalTaskRow).where(
                    InternalTaskRow.client_id==client_id,InternalTaskRow.finished_at.is_(None)))
                if app_count>=app_limit:raise RuntimeError("task_queue_app_limit")
            if owner_limit is not None:
                await self.handoff._identity_lock(db,"internal-task-cap-owner",owner_id)
                owner_count=await db.scalar(select(func.count()).select_from(InternalTaskRow).where(
                    InternalTaskRow.owner_id==owner_id,InternalTaskRow.finished_at.is_(None)))
                if owner_count>=owner_limit:raise RuntimeError("task_queue_owner_limit")
            await self._admit_new_work(db, owner_id, task_id)
            timestamp = now()
            db.add(ThreadRow(id=task_id, owner_id=owner_id, harness=profile.harness.value,
                model=profile.model, reasoning_level=profile.reasoning_level,
                reasoning_effort=profile.reasoning_effort, title=title,priority=priority,
                created_at=timestamp, updated_at=timestamp))
            db.add(InternalTaskRow(id=task_id, owner_id=owner_id, client_id=client_id,
                request_digest=digest, execution_kind=execution_kind,
                projection_generation=1,expected_deliverables_json=canonical_json(
                    list(expected_deliverables)),created_at=timestamp))
            db.add(TaskProjectionDirtyRow(task_id=task_id, owner_id=owner_id,
                generation=1, urgency=0, due_at=timestamp, claim_id="", claim_owner="",
                claim_expires_at=None, created_at=timestamp, updated_at=timestamp))
        return task_id

    async def settle_internal_task_turn(self,turn_id,decision,payload,*,continuation_limit):
        if decision not in {"","complete","continue","action_required","fail"}:
            raise ValueError("task_decision_invalid")
        async with self.transaction() as db:
            turn=await db.get(TurnRow,turn_id,with_for_update=True)
            if not turn or not turn.task_mode:return {"outcome":"ordinary"}
            task=await db.get(InternalTaskRow,turn.thread_id,with_for_update=True)
            if not task:raise RuntimeError("internal_task_missing")
            receipt=dict(payload or {});receipt["decision"]=decision
            if decision=="complete":
                required=set(json.loads(task.expected_deliverables_json or "[]"))
                declared=set(receipt.get("deliverable") or [])
                rows=list((await db.execute(select(ArtifactRow.path,ArtifactRow.partial,
                    JobArtifactRow.output_disposition).join(TurnRow,
                        TurnRow.id==ArtifactRow.turn_id).outerjoin(JobArtifactRow,
                        JobArtifactRow.artifact_id==ArtifactRow.id).where(
                        TurnRow.thread_id==task.id))).all())
                available={row.path.rsplit("/",1)[-1] for row in rows if not row.partial and (
                    "/" not in row.path or row.output_disposition=="delivery")}
                missing=sorted(required-available);undeclared=sorted(required-declared)
                missing_skills=await self.required_turn_user_skills_missing(db,turn_id)
                if not missing and not undeclared and not missing_skills:
                    task.completion_state="SUCCEEDED";task.completion_receipt_json=canonical_json(receipt)
                    outcome="complete"
                else:
                    decision="continue";receipt={"decision":"continue",
                        "reason":"required_deliverables_missing",
                        "next_step":"Produce and publish: "+", ".join(sorted(set(missing+undeclared))),
                        "missing":missing,"undeclared":undeclared,"unused_skills":missing_skills};outcome="continue"
            elif decision=="fail":
                task.completion_state="FAILED";task.completion_receipt_json=canonical_json(receipt)
                task.finished_at=task.finished_at or now();outcome="fail"
            elif decision=="action_required":
                task.completion_state="ACTION_REQUIRED";task.completion_receipt_json=canonical_json(receipt)
                outcome="action_required"
            else:
                outcome="continue";receipt=(receipt if decision=="continue" else {
                    "decision":"continue","reason":"task_completion_receipt_missing",
                    "next_step":"Review the original objective and continue unfinished work."})
            if outcome=="continue":
                continuation_key="task-auto-continuation-"+turn.id
                existing=(await db.execute(select(TurnRow).where(
                    TurnRow.thread_id==task.id,TurnRow.idempotency_key==continuation_key)
                    .with_for_update())).scalar_one_or_none()
                if existing:
                    task.completion_state="CONTINUING"
                    return {"outcome":"continue","receipt":json.loads(
                        task.completion_receipt_json or "{}"),"count":task.continuation_count,
                        "continuation_turn_id":existing.id}
                task.continuation_count+=1
                if task.continuation_count>continuation_limit:
                    task.completion_state="FAILED";task.finished_at=task.finished_at or now()
                    receipt={"decision":"fail","reason":"task_auto_continuation_limit"}
                    task.completion_receipt_json=canonical_json(receipt);outcome="fail"
                else:
                    task.completion_state="CONTINUING"
                    task.completion_receipt_json=canonical_json(receipt)
                    timestamp=now();message=("[task_auto_continuation] Continue the original "
                        "standalone task. Do not repeat completed external side effects. "+
                        canonical_json({"reason":receipt.get("reason","unfinished_work"),
                            "next_step":receipt.get("next_step","Continue unfinished work."),
                            "continuation_count":task.continuation_count}))
                    follower=TurnRow(id=identifier(),thread_id=task.id,
                        idempotency_key=continuation_key,message=message,public_message=message,
                        attachments_json="[]",harness=turn.harness,model=turn.model,
                        reasoning_level=turn.reasoning_level,reasoning_effort=turn.reasoning_effort,
                        delivery_mode="queue",network_access=turn.network_access,internal=True,
                        task_mode=True,runtime_image_digest=turn.runtime_image_digest,
                        runtime_code_bundle_digest=turn.runtime_code_bundle_digest,
                        runtime_bundle_digest=turn.runtime_bundle_digest,state="QUEUED",
                        submit_traceparent=turn.last_traceparent or turn.submit_traceparent,
                        created_at=timestamp,updated_at=timestamp)
                    db.add(follower);sequence=await self.next_item_sequence(db,task.id)
                    bindings=list((await db.scalars(select(TurnUserSkillRow).where(
                        TurnUserSkillRow.turn_id==turn.id))).all())
                    for binding in bindings:db.add(TurnUserSkillRow(id=identifier(),
                        turn_id=follower.id,skill_id=binding.skill_id,
                        version_id=binding.version_id,slug=binding.slug,digest=binding.digest,
                        mode=binding.mode,manifest_json=binding.manifest_json,created_at=timestamp))
                    db.add(TurnOrderRow(turn_id=follower.id,thread_id=task.id,
                        sequence=sequence,created_at=timestamp))
                    db.add(ItemRow(id=identifier(),thread_id=task.id,turn_id=follower.id,
                        sequence=sequence,type="user_message",status="completed",summary=message,
                        payload_json=canonical_json({"attachments":[],"internal":True}),
                        created_at=timestamp,updated_at=timestamp))
            turn.task_decision=decision;turn.task_decision_json=canonical_json(receipt)
            await self._mark_internal_task_projection(db,task.id,urgency=0,delay_milliseconds=0)
            return {"outcome":outcome,"receipt":receipt,"count":task.continuation_count,
                "continuation_turn_id":follower.id if outcome=="continue" else ""}

    async def bind_internal_task_inputs(self, turn_id, attachments):
        async with self.transaction() as db:
            await self.handoff._identity_lock(db, "internal-task-inputs", turn_id)
            identities = {}
            for value in attachments:
                artifact_id = canonical_digest(["internal-task-input", turn_id, value.name, value.sha256])[:32]
                if await db.get(ArtifactRow, artifact_id) is None:
                    db.add(ArtifactRow(id=artifact_id, turn_id=turn_id,
                        path=f"input/{value.name}", sha256=value.sha256, size=value.size,
                        mime=value.mime, object_ref=value.object_ref, created_at=now()))
                identities[value.name] = artifact_id
            return identities

    async def get_internal_task(self, task_id, owner_id):
        async with self.connections() as db:
            task = await db.get(InternalTaskRow, task_id)
            return task if task and task.owner_id == owner_id else None

    async def is_internal_task(self, thread_id):
        async with self.connections() as db:
            return await db.get(InternalTaskRow, thread_id) is not None

    async def list_internal_tasks(self, owner_id, limit=20, *, before_created_at=None,
                                  before_id=""):
        async with self.connections() as db:
            query=select(InternalTaskRow.id,ThreadRow.title,InternalTaskRow.created_at,
                InternalTaskRow.projected_status).join(
                    ThreadRow,ThreadRow.id==InternalTaskRow.id).where(
                    InternalTaskRow.owner_id==owner_id)
            if before_created_at is not None:
                query=query.where(or_(InternalTaskRow.created_at<before_created_at,
                    and_(InternalTaskRow.created_at==before_created_at,
                         InternalTaskRow.id<before_id)))
            rows=(await db.execute(query.order_by(InternalTaskRow.created_at.desc(),
                InternalTaskRow.id.desc()).limit(limit+1))).all()
        values=rows[:limit]
        return ([{"task_id":row.id,"title":row.title,"status":row.projected_status,
                  "created_at":row.created_at} for row in values],len(rows)>limit)

    async def internal_task_ids(self, owner_id):
        async with self.connections() as db:
            return set(await db.scalars(select(InternalTaskRow.id).where(InternalTaskRow.owner_id == owner_id)))

    async def request_internal_task_cancel(self, task_id):
        async with self.transaction() as db:
            task = await db.get(InternalTaskRow, task_id, with_for_update=True)
            if task.cancel_requested_at is None:
                task.cancel_requested_at = now()
            await self._mark_internal_task_projection(db, task_id, urgency=0)

    async def internal_task_items(self, task_id, types, limit):
        async with self.connections() as db:
            return (await db.scalars(select(ItemRow).where(
                ItemRow.thread_id == task_id, ItemRow.type.in_(types))
                .order_by(ItemRow.sequence.desc()).limit(limit))).all()

    async def internal_task_queue_position(self, turn_id, max_priority, *, calculate_position=False):
        async with self.connections() as db:
            priority = func.coalesce(ThreadRow.priority, OwnerAdmissionRow.priority, 1)
            queue = (select(TurnRow.id, TurnRow.created_at, priority.label("priority"))
                .join(ThreadRow, ThreadRow.active_turn_id == TurnRow.id)
                .outerjoin(OwnerAdmissionRow, ThreadRow.owner_id == OwnerAdmissionRow.id)
                .where(TurnRow.state == "QUEUED", TurnRow.admitted_at.is_(None),
                    TurnRow.cancel_requested.is_(False), ThreadRow.archived_at.is_(None))).subquery()
            row = (await db.execute(select(queue).where(queue.c.id == turn_id))).one_or_none()
            if row is None:
                return None
            level = min(row.priority, max_priority)
            position=None
            if calculate_position:
                tier = queue.c.priority >= level if level == max_priority else queue.c.priority == level
                ahead = await db.scalar(select(func.count()).select_from(queue).where(tier,
                    or_(queue.c.created_at < row.created_at,
                        (queue.c.created_at == row.created_at) & (queue.c.id < row.id))))
                position=ahead+1
            return {"position": position, "priority": level, "scope": "priority_tier",
                "_index_key":f"priority:{level}","_index_score":row.created_at.timestamp()}

    async def internal_operation_queue_position(self, job, *, calculate_position=False):
        position=None
        if calculate_position:
            async with self.connections() as db:
                ahead = await db.scalar(select(func.count()).select_from(JobRow).where(
                    JobRow.adapter == job.adapter, JobRow.state.in_(["CREATED", "QUEUED"]),
                    JobRow.cancel_requested.is_(False),
                    or_(JobRow.created_at < job.created_at,
                        (JobRow.created_at == job.created_at) & (JobRow.id < job.id))))
                position=ahead+1
        return {"position": position, "scope": "operation",
            "_index_key":"operation:"+canonical_digest(job.adapter),
            "_index_score":job.created_at.timestamp()}

    async def internal_task_queue_empty(self):
        async with self.connections() as db:
            queued_turn=await db.scalar(select(TurnRow.id).where(
                TurnRow.task_mode.is_(True),TurnRow.state=="QUEUED",
                TurnRow.admitted_at.is_(None),TurnRow.cancel_requested.is_(False)).limit(1))
            queued_job=await db.scalar(select(JobRow.id).join(InternalTaskRow,
                InternalTaskRow.id==JobRow.thread_id).where(JobRow.state.in_(["CREATED","QUEUED"]),
                JobRow.cancel_requested.is_(False)).limit(1))
            return queued_turn is None and queued_job is None

    async def expired_internal_task_queue_candidates(self, max_wait_seconds, limit):
        cutoff=now()-timedelta(seconds=max_wait_seconds)
        async with self.connections() as db:
            rows=(await db.execute(select(InternalTaskRow.id,InternalTaskRow.owner_id,
                ThreadRow.active_turn_id).join(ThreadRow,ThreadRow.id==InternalTaskRow.id).join(
                TurnRow,TurnRow.id==ThreadRow.active_turn_id).where(
                InternalTaskRow.finished_at.is_(None),InternalTaskRow.cancel_requested_at.is_(None),
                TurnRow.state=="QUEUED",TurnRow.created_at<=cutoff).order_by(
                TurnRow.created_at,TurnRow.id).limit(limit))).all()
            return [{"task_id":row.id,"owner_id":row.owner_id,"turn_id":row.active_turn_id}
                for row in rows]

    async def internal_task_retention_candidates(self, cutoffs, limit):
        conditions=[and_(InternalTaskRow.projected_status==status,
            InternalTaskRow.finished_at.is_not(None),InternalTaskRow.finished_at<=cutoff)
            for status,cutoff in cutoffs.items()]
        if not conditions:return []
        async with self.connections() as db:
            rows=(await db.execute(select(InternalTaskRow.id,InternalTaskRow.owner_id).where(
                or_(*conditions)).order_by(InternalTaskRow.finished_at,InternalTaskRow.id)
                .limit(limit))).all()
            return [{"task_id":row.id,"owner_id":row.owner_id} for row in rows]

    async def prune_external_task_principals(self, older_than, limit):
        async with self.transaction() as db:
            referenced=select(InternalTaskRow.owner_id).where(
                InternalTaskRow.owner_id==ExternalTaskPrincipalRow.principal_owner_id).exists()
            rows=list((await db.scalars(select(ExternalTaskPrincipalRow).where(
                ExternalTaskPrincipalRow.created_at<=older_than,~referenced).limit(limit)
                .with_for_update(skip_locked=True))).all())
            for row in rows:await db.delete(row)
            return len(rows)

    async def internal_task_job_continuations_pending(self, task_id):
        async with self.connections() as db:
            return bool(await db.scalar(select(JobGroupRow.id).where(
                JobGroupRow.thread_id == task_id, JobGroupRow.suppress_continuation.is_(False),
                JobGroupRow.continued_at.is_(None)).limit(1)))
