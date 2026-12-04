"""Persistence and lease-fenced delivery for standalone tasks."""
from datetime import timedelta

from sqlalchemy import delete, func, or_, select

from sandbox_harness.common.contracts.domain import identifier, now
from .models import (ArtifactRow, ExternalTaskPrincipalRow, InternalTaskNonceRow, InternalTaskRow, InternalTaskWebhookRow, ItemRow, JobGroupRow, JobRow, OwnerAdmissionRow,
                     ThreadRow, TurnRow, canonical_digest, canonical_json)


class InternalTaskTransactions:
    async def claim_internal_task_nonce(self, appid, nonce, expires_at):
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
            async with self.connections() as db:
                principal = await db.get(ExternalTaskPrincipalRow, key)
                return principal.principal_owner_id if principal else candidate_id
        async with self.transaction() as db:
            await self.handoff._identity_lock(db, "external-task-principal", candidate_id)
            principal = await db.get(ExternalTaskPrincipalRow, key)
            if principal:
                return principal.principal_owner_id
            db.add(ExternalTaskPrincipalRow(appid=appid, extern_user_id=extern_user_id,
                principal_owner_id=candidate_id, created_at=now()))
            return candidate_id

    async def reserve_internal_task(self, owner_id, client_id, key, digest, profile, title,
                                    execution_kind="agent"):
        task_id = canonical_digest(["internal-task", owner_id, key])[:32]
        async with self.transaction() as db:
            await self.handoff._identity_lock(db, "internal-task", task_id)
            task = await db.get(InternalTaskRow, task_id)
            if task:
                if task.owner_id != owner_id or task.request_digest != digest:
                    raise RuntimeError("idempotency_conflict")
                return task_id
            await self._admit_new_work(db, owner_id, task_id)
            timestamp = now()
            db.add(ThreadRow(id=task_id, owner_id=owner_id, harness=profile.harness.value,
                model=profile.model, reasoning_level=profile.reasoning_level,
                reasoning_effort=profile.reasoning_effort, title=title,
                created_at=timestamp, updated_at=timestamp))
            db.add(InternalTaskRow(id=task_id, owner_id=owner_id, client_id=client_id,
                request_digest=digest, execution_kind=execution_kind, created_at=timestamp))
        return task_id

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

    async def list_internal_tasks(self, owner_id, limit=50):
        async with self.connections() as db:
            rows = (await db.execute(select(InternalTaskRow.id, ThreadRow.title,
                InternalTaskRow.created_at).join(ThreadRow, ThreadRow.id == InternalTaskRow.id)
                .where(InternalTaskRow.owner_id == owner_id)
                .order_by(InternalTaskRow.created_at.desc(), InternalTaskRow.id).limit(limit))).all()
        return [{"task_id": row.id, "title": row.title, "created_at": row.created_at} for row in rows]

    async def internal_task_ids(self, owner_id):
        async with self.connections() as db:
            return set(await db.scalars(select(InternalTaskRow.id).where(InternalTaskRow.owner_id == owner_id)))

    async def internal_tasks_to_observe(self, client_ids, limit=16):
        async with self.connections() as db:
            return (await db.scalars(select(InternalTaskRow).where(
                InternalTaskRow.client_id.in_(client_ids), InternalTaskRow.finished_at.is_(None))
                .order_by(InternalTaskRow.observed_at.asc().nulls_first(), InternalTaskRow.created_at)
                .limit(limit))).all()

    async def record_internal_task_status(self, task_id, value):
        async with self.transaction() as db:
            task = await db.get(InternalTaskRow, task_id, with_for_update=True)
            if not task or task.finished_at:
                return
            task.observed_at = now()
            for action in value["pending_actions"]:
                await self.enqueue_internal_task_webhook(db, task, "task.action_required",
                    identity=action["version"], action_id=action["action_id"])
            if value["status"] in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                await self.enqueue_internal_task_webhook(db, task, "task.finished",
                    identity=task.id, status=value["status"])
                task.finished_at = now()

    async def request_internal_task_cancel(self, task_id):
        async with self.transaction() as db:
            task = await db.get(InternalTaskRow, task_id, with_for_update=True)
            if task.cancel_requested_at is None:
                task.cancel_requested_at = now()

    async def internal_task_items(self, task_id, types, limit):
        async with self.connections() as db:
            return (await db.scalars(select(ItemRow).where(
                ItemRow.thread_id == task_id, ItemRow.type.in_(types))
                .order_by(ItemRow.sequence.desc()).limit(limit))).all()

    async def internal_task_queue_position(self, turn_id, max_priority):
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
            tier = queue.c.priority >= level if level == max_priority else queue.c.priority == level
            ahead = await db.scalar(select(func.count()).select_from(queue).where(tier,
                or_(queue.c.created_at < row.created_at,
                    (queue.c.created_at == row.created_at) & (queue.c.id < row.id))))
            return {"position": ahead + 1, "priority": level, "scope": "priority_tier"}

    async def internal_operation_queue_position(self, job):
        async with self.connections() as db:
            ahead = await db.scalar(select(func.count()).select_from(JobRow).where(
                JobRow.adapter == job.adapter, JobRow.state.in_(["CREATED", "QUEUED"]),
                JobRow.cancel_requested.is_(False),
                or_(JobRow.created_at < job.created_at,
                    (JobRow.created_at == job.created_at) & (JobRow.id < job.id))))
            return {"position": ahead + 1, "scope": "operation"}

    async def internal_task_job_continuations_pending(self, task_id):
        async with self.connections() as db:
            return bool(await db.scalar(select(JobGroupRow.id).where(
                JobGroupRow.thread_id == task_id, JobGroupRow.suppress_continuation.is_(False),
                JobGroupRow.continued_at.is_(None)).limit(1)))

    async def enqueue_internal_task_webhook(self, db, task, kind, *, identity, **payload):
        if not task or not task.client_id:
            return
        event_id = canonical_digest(["internal-task-webhook", task.id, kind, identity])
        await self.handoff._identity_lock(db, "internal-task-webhook", event_id)
        if await db.get(InternalTaskWebhookRow, event_id) is None:
            extern_user_id = await db.scalar(select(ExternalTaskPrincipalRow.extern_user_id).where(
                ExternalTaskPrincipalRow.principal_owner_id == task.owner_id,
                ExternalTaskPrincipalRow.appid == task.client_id))
            event = {"event_id": event_id, "type": kind, "task_id": task.id,
                     "extern_user_id": extern_user_id, **payload}
            db.add(InternalTaskWebhookRow(id=event_id, client_id=task.client_id,
                task_id=task.id, payload_json=canonical_json(event), attempts=0,
                due_at=now(), claim_id=""))

    async def claim_internal_task_webhooks(self, client_ids, limit=16):
        timestamp = now()
        async with self.transaction() as db:
            rows = (await db.scalars(select(InternalTaskWebhookRow).where(
                InternalTaskWebhookRow.client_id.in_(client_ids),
                InternalTaskWebhookRow.delivered_at.is_(None),
                InternalTaskWebhookRow.attempts < 12, InternalTaskWebhookRow.due_at <= timestamp)
                .order_by(InternalTaskWebhookRow.due_at).limit(limit)
                .with_for_update(skip_locked=True))).all()
            for row in rows:
                row.claim_id = identifier()
                row.due_at = timestamp + timedelta(seconds=30)
            return rows

    async def finish_internal_task_webhook(self, event_id, claim_id, delivered):
        async with self.transaction() as db:
            row = await db.get(InternalTaskWebhookRow, event_id, with_for_update=True)
            if row and row.claim_id == claim_id and row.delivered_at is None:
                timestamp = now()
                row.attempts += 1
                row.claim_id = ""
                if delivered:
                    row.delivered_at = timestamp
                else:
                    row.due_at = timestamp + timedelta(seconds=min(300, 2 ** row.attempts))
