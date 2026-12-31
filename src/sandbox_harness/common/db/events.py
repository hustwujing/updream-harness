"""Events persistence; transaction boundaries are preserved."""
from __future__ import annotations
import json
import re
import unicodedata
from .threads import automatic_title_candidate
from datetime import datetime
from sqlalchemy import (BigInteger, Text, case, func, select, text, update)
from sqlalchemy.orm import with_expression
from sqlalchemy.ext.asyncio import (AsyncSession)
from sandbox_harness.common.contracts.domain import (RuntimeEvent, Event, EventKind, Item, ItemType, TurnState, identifier, now)
from sandbox_harness.common.contracts.errors import MODEL_TRANSPORT_CODES, model_http_failure
from sandbox_harness.common.contracts.public_errors import public_error_event
from .models import (EventRow, InteractionRow, ItemRow, ThreadRow, TurnRow, UserSkillRow,canonical_json,
                     utc_datetime)


def safe_thread_title(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 40:
        return ""
    if any(unicodedata.category(c).startswith("C") for c in value):
        return ""
    title = " ".join(value.split()).strip('「」“”"。')
    if (not 2 <= len(title) <= 32 or title == "新对话"
            or re.search(r"[<>@]|://|www\.|(?:sk|ghp)[-_]|[0-9]{7}|[a-z0-9_-]{24,}", title, re.I)):
        return ""
    return title


def _public_payload(turn_id, kind, payload):
    # Older ERROR events can contain exception text. Never replay untrusted detail.
    if kind == EventKind.ERROR.value:
        code = payload.get("code") if isinstance(payload,dict) else None
        return public_error_event(turn_id, code if isinstance(code,str) else "")
    return payload


class EventsTransactions:
    @staticmethod
    async def next_item_sequence(db: AsyncSession, thread_id: str) -> int:
        sequence = (await db.execute(update(ThreadRow).where(ThreadRow.id == thread_id)
            .values(next_item_sequence=ThreadRow.next_item_sequence + 1)
            .returning(ThreadRow.next_item_sequence))).scalar_one_or_none()
        if sequence is None:
            raise KeyError("thread_not_found")
        return sequence


    async def persist_runtime_event(self, thread_id: str, turn_id: str, value: RuntimeEvent,
                                    execution_id: str, *, lease_owner: str | None = None,
                                    recovery_generation: int | None = None) -> Event:
        """Commit transcript mutation and replay receipt together; no crash gap."""
        async with self.connections.begin() as db:
            await db.execute(update(ThreadRow).where(ThreadRow.id == thread_id)
                .values(updated_at=ThreadRow.updated_at))
            turn = await db.get(TurnRow, turn_id, with_for_update=True)
            if not turn or turn.thread_id != thread_id:
                raise KeyError("turn_not_found")
            if lease_owner is not None:
                self.require_lease_row(turn, lease_owner, recovery_generation)
            if execution_id and value.runtime_sequence:
                previous = (await db.execute(select(EventRow).where(EventRow.turn_id == turn_id,
                    EventRow.source_execution_id == execution_id,
                    EventRow.source_sequence == value.runtime_sequence))).scalar_one_or_none()
                if previous:
                    return Event(turn_id=turn_id, sequence=previous.sequence, kind=EventKind(previous.kind),
                        item_id=previous.item_id, payload=json.loads(previous.payload_json), created_at=previous.created_at)
            payload = _public_payload(turn_id, value.kind.value, dict(value.payload))
            timestamp = now()
            if value.kind == EventKind.THREAD_TITLE:
                title = safe_thread_title(payload.get("title"))
                payload = {}
                if (title and not turn.task_mode and not turn.internal and lease_owner
                        and execution_id and turn.runtime_execution_id == execution_id
                        and turn.state in {"RUNNING", "AWAITING_USER"} and not turn.cancel_requested):
                    thread = await db.get(ThreadRow, thread_id)
                    if thread.active_turn_id == turn_id and await automatic_title_candidate(db, thread):
                        thread.title = title
                        payload = {"thread_title": title}
            if value.kind == EventKind.PUBLIC_ACTIVITY:
                code=str(payload.get("code") or "")
                title=str(payload.get("title") or "")
                detail=str(payload.get("detail") or "")
                if (not turn.task_mode or not re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}",code)
                        or not title or len(title)>120 or len(detail)>500
                        or title!=title.strip() or detail!=detail.strip()
                        or any(ord(character)<32 for character in title+detail)):
                    raise ValueError("public_activity_invalid")
                payload={"code":code,"title":title,"detail":detail}
                turn.public_activity_code=code;turn.public_activity_title=title
                turn.public_activity_detail=detail;turn.public_activity_updated_at=timestamp
            if value.kind==EventKind.TASK_DECISION:
                decision=str(payload.get("decision") or "")
                if (not turn.task_mode or decision not in {
                        "complete","continue","action_required","fail"}):
                    raise ValueError("task_decision_invalid")
                turn.task_decision=decision;turn.task_decision_json=canonical_json(payload)
            if value.kind==EventKind.USER_SKILL_USED:
                payload={"skill_id":str(payload.get("skill_id") or ""),
                    "slug":str(payload.get("slug") or "")[:64],
                    "script":str(payload.get("script") or "")[:500]}
                await self._record_turn_user_skill_usage(db,turn_id,payload)
                payload["name"]="使用个人 Skill："+payload["slug"]
            if ((value.kind in {EventKind.TOOL_STARTED, EventKind.STEP_STARTED} and not payload.get("model_request_id"))
                    or (value.kind == EventKind.TEXT_DELTA and payload.get("message_start") is True)):
                await db.execute(update(ItemRow).where(ItemRow.turn_id == turn_id,
                    ItemRow.type == ItemType.AGENT_MESSAGE.value, ItemRow.status == "in_progress")
                    .values(status="completed", updated_at=timestamp))
            item = None
            if value.kind not in {EventKind.TOOL_OUTPUT,EventKind.PUBLIC_ACTIVITY,EventKind.THREAD_TITLE,
                                  EventKind.TASK_DECISION}:
                item_type = {EventKind.TEXT_DELTA: ItemType.AGENT_MESSAGE,
                    EventKind.TOOL_STARTED: ItemType.TOOL, EventKind.TOOL_FINISHED: ItemType.TOOL,
                    EventKind.STEP_STARTED: ItemType.PLAN, EventKind.STEP_PROGRESS: ItemType.PLAN,
                    EventKind.STEP_FINISHED: ItemType.PLAN, EventKind.WARNING: ItemType.WARNING,
                    EventKind.USER_SKILL_USED:ItemType.PLAN,
                    EventKind.ERROR: ItemType.ERROR, EventKind.WAITING_USER: ItemType.APPROVAL,
                    EventKind.ARTIFACT_CREATED: ItemType.ARTIFACT}.get(value.kind, ItemType.REASONING)
                status = "failed" if payload.get("is_error") or value.kind == EventKind.ERROR else (
                    "completed" if value.kind in {EventKind.TOOL_FINISHED, EventKind.STEP_FINISHED,
                        EventKind.WARNING,EventKind.USER_SKILL_USED} else "in_progress")
                summary = (payload["detail"] if value.kind == EventKind.ERROR else
                           str(payload.get("name") or payload.get("text") or value.kind.value))
                if value.kind == EventKind.TEXT_DELTA:
                    item = (await db.execute(select(ItemRow).where(ItemRow.turn_id == turn_id,
                        ItemRow.type == ItemType.AGENT_MESSAGE.value, ItemRow.status == "in_progress")
                        .order_by(ItemRow.sequence.desc()).limit(1))).scalar_one_or_none()
                    if item:
                        item.summary += str(payload.get("text", "")); item.updated_at = timestamp
                        item_payload=json.loads(item.payload_json)
                        item_payload.update({"_execution_id":execution_id,
                            "_runtime_sequence":value.runtime_sequence})
                        item.payload_json=json.dumps(item_payload,ensure_ascii=False)
                elif (value.kind in {EventKind.STEP_STARTED,EventKind.STEP_PROGRESS,
                        EventKind.STEP_FINISHED} and payload.get('activity_id')):
                    candidates=(await db.execute(select(ItemRow).where(
                        ItemRow.turn_id==turn_id,
                        ItemRow.type==ItemType.PLAN.value).order_by(
                            ItemRow.sequence.desc()))).scalars().all()
                    item=next((row for row in candidates if
                        json.loads(row.payload_json).get('activity_id')==payload['activity_id']
                        and json.loads(row.payload_json).get('_execution_id',execution_id)==execution_id),None)
                    if item and not (item.status in {'completed','failed','interrupted'}
                            and status=='in_progress'):
                        item.status=status;item.summary=summary
                        item.payload_json=json.dumps({**json.loads(item.payload_json),**payload,
                            '_execution_id':execution_id,
                            '_runtime_sequence':value.runtime_sequence},ensure_ascii=False)
                        item.updated_at=timestamp
                elif value.kind == EventKind.TOOL_FINISHED and payload.get("tool_use_id"):
                    item=await self._tool_row(db,turn_id,payload["tool_use_id"],execution_id)
                    if item:
                        item.status = status
                        if payload.get("name") not in (None, "", "tool"):
                            item.summary = summary
                        item.payload_json = json.dumps({**json.loads(item.payload_json), **payload, "name": item.summary}, ensure_ascii=False)
                        item.updated_at = timestamp
                elif value.kind == EventKind.STEP_FINISHED and payload.get("background_job_id"):
                    candidates = (await db.execute(select(ItemRow).where(ItemRow.turn_id == turn_id,
                        ItemRow.type == ItemType.PLAN.value).order_by(ItemRow.sequence.desc()))).scalars().all()
                    item = next((row for row in candidates if
                        json.loads(row.payload_json).get("background_job_id") == payload["background_job_id"] and
                        json.loads(row.payload_json).get("_execution_id", execution_id) == execution_id), None)
                    if item:
                        item.status = status
                        item.summary = summary
                        item.payload_json = json.dumps({**json.loads(item.payload_json), **payload}, ensure_ascii=False)
                        item.updated_at = timestamp
                elif value.kind == EventKind.STEP_FINISHED and payload.get("interaction_applied"):
                    native_id=str(payload.get("interaction_id") or "")
                    interaction=(await db.execute(select(InteractionRow).where(
                        InteractionRow.turn_id==turn_id,
                        InteractionRow.runtime_execution_id==execution_id,
                        InteractionRow.runtime_interaction_id==native_id,
                    ).with_for_update())).scalar_one_or_none()
                    if interaction and interaction.status=="responding":
                        interaction.status="responded"
                        interaction.response_owner=""
                        interaction.response_expires_at=None
                        interaction.updated_at=timestamp
                        payload["interaction_id"]=interaction.id
                        approvals=(await db.execute(select(ItemRow).where(
                            ItemRow.turn_id==turn_id,
                            ItemRow.type==ItemType.APPROVAL.value))).scalars().all()
                        item=next((row for row in approvals if
                            json.loads(row.payload_json).get("interaction_id")==interaction.id),None)
                        if item:
                            item_payload=json.loads(item.payload_json)
                            item_payload["response"]=json.loads(interaction.response_json)
                            item.payload_json=json.dumps(item_payload,ensure_ascii=False)
                            item.status="completed";item.updated_at=timestamp
                        if turn.state==TurnState.AWAITING_USER.value:
                            turn.state=TurnState.RUNNING.value
                elif value.kind == EventKind.WAITING_USER:
                    native_id = str(payload.get("interaction_id") or "")
                    kind = payload.get("interaction_kind", "approval")
                    if not native_id or kind not in {"approval", "question"}:
                        raise ValueError("Invalid Runtime interaction")
                    skill_action=payload.get("skill_action")
                    skill_slug=payload.get("skill_slug")
                    if bool(skill_action)!=bool(skill_slug):
                        raise ValueError("user_skill_action_interaction_invalid")
                    if skill_slug:
                        if (kind!="approval" or skill_action not in {"enable","disable","delete"}
                                or not isinstance(skill_slug,str) or not re.fullmatch(
                                r"[a-z][a-z0-9-]{0,62}",skill_slug)):
                            raise ValueError("user_skill_action_interaction_invalid")
                        thread=await db.get(ThreadRow,thread_id)
                        target=await db.scalar(select(UserSkillRow).where(
                            UserSkillRow.owner_id==thread.owner_id,UserSkillRow.slug==skill_slug,
                            UserSkillRow.state!="DELETED"))
                        labels={"enable":"启用","disable":"禁用","delete":"删除"}
                        payload["skill_id"]=target.id if target else ""
                        payload["skill_generation"]=target.generation if target else 0
                        payload["prompt"]=f"{labels[skill_action]}你的个人 Skill「{skill_slug}」？"
                    interaction = (await db.execute(select(InteractionRow).where(InteractionRow.turn_id == turn_id,
                        InteractionRow.runtime_interaction_id == native_id))).scalar_one_or_none()
                    if interaction is None:
                        interaction = InteractionRow(id=identifier(), thread_id=thread_id, turn_id=turn_id,
                            runtime_execution_id=execution_id, runtime_interaction_id=native_id, kind=kind,
                            status="pending", request_json=json.dumps(payload), response_json="{}", response_key="",
                            created_at=timestamp, updated_at=timestamp)
                        db.add(interaction)
                    elif interaction.runtime_execution_id != execution_id:
                        raise RuntimeError("interaction_execution_mismatch")
                    payload["interaction_id"] = interaction.id
                    summary = str(payload.get("prompt") or "需要用户确认")
                    approvals = (await db.execute(select(ItemRow).where(ItemRow.turn_id == turn_id,
                        ItemRow.type == ItemType.APPROVAL.value))).scalars().all()
                    item = next((row for row in approvals if json.loads(row.payload_json).get("interaction_id") == interaction.id), None)
                    if interaction.status == "pending":
                        turn.state = TurnState.AWAITING_USER.value
                if item is None:
                    sequence = await self.next_item_sequence(db, thread_id)
                    item = ItemRow(id=identifier(), thread_id=thread_id, turn_id=turn_id, sequence=sequence,
                        type=item_type.value, status=status, summary=summary,
                        payload_json=json.dumps({**payload,"_execution_id":execution_id,
                            "_runtime_sequence":value.runtime_sequence},ensure_ascii=False),
                        created_at=timestamp, updated_at=timestamp)
                    db.add(item)
            if payload.get("input_completed"):
                await db.execute(update(ItemRow).where(ItemRow.turn_id == turn_id,
                    ItemRow.type == ItemType.AGENT_MESSAGE.value, ItemRow.status == "in_progress")
                    .values(status="interrupted" if payload.get("is_error") else "completed", updated_at=timestamp))
            last = (await db.execute(select(func.max(EventRow.sequence)).where(EventRow.turn_id == turn_id))).scalar() or 0
            # thread_title is a Runtime frame, not a new database event kind.
            kind = EventKind.ITEM_UPDATED if value.kind == EventKind.THREAD_TITLE else value.kind
            event = Event(turn_id=turn_id, sequence=last + 1, kind=kind, payload=payload,
                item_id=item.id if item else "", created_at=timestamp, task_mode=turn.task_mode)
            db.add(EventRow(turn_id=turn_id, sequence=event.sequence, kind=kind.value,
                item_id=event.item_id, payload_json=json.dumps(payload, ensure_ascii=False),
                source_execution_id=execution_id, source_sequence=value.runtime_sequence, created_at=timestamp))
            if value.runtime_sequence:
                turn.runtime_sequence = max(turn.runtime_sequence, value.runtime_sequence)
            if turn.task_mode:
                await self._mark_internal_task_projection(db, thread_id,
                    urgency=0 if value.kind == EventKind.WAITING_USER else 1)
        if self.events and not turn.task_mode:
            await self.events.publish(event)
        return event


    async def update_model_activity(self, item_id: str, *, phase: str, status: str, payload: dict) -> None:
        async with self.connections.begin() as db:
            row = await db.get(ItemRow, item_id, with_for_update=True)
            if not row or row.status not in {"in_progress", "interrupted"}:
                return
            model = payload["model"]
            row.summary = {"streaming": f"{model} 正在输出", "failed": f"{model} 请求失败",
                           "completed": f"{model} 响应完成"}.get(phase, f"等待 {model} 响应")
            row.payload_json = json.dumps({**json.loads(row.payload_json), **payload, "phase": phase}, ensure_ascii=False)
            row.status = status; row.updated_at = now()
            turn_id = row.turn_id
            if status in {"completed","failed"} and payload.get("model_request_id"):
                turn=await db.get(TurnRow,row.turn_id)
                thread=await db.get(ThreadRow,turn.thread_id) if turn else None
                amount=sum(int(payload.get(key) or 0) for key in ("input_tokens","output_tokens"))
                if thread and amount>=0:
                    await self._record_usage_locked(db,
                        idempotency_key="model:"+str(payload["model_request_id"]),
                        owner_id=thread.owner_id,thread_id=thread.id,turn_id=row.turn_id,
                        job_id=str(payload.get("job_id") or ""),kind="model_tokens",
                        amount=amount,unit="token",source="gateway")
        await self.append_event(turn_id, EventKind.STEP_PROGRESS if status == "in_progress" else EventKind.STEP_FINISHED,
            {"model_request_id": payload["model_request_id"], "phase": phase}, item_id=item_id)

    async def publish_model_activity_progress(self, *, turn_id: str, job_id: str,
                                              model_request_id: str,
                                              output_characters: int,
                                              response_characters: int) -> None:
        if not self.events:return
        scope='model-job' if job_id else 'model-turn';identity=job_id or turn_id
        output_characters=max(0,int(output_characters))
        response_characters=max(output_characters,int(response_characters))
        value={
            'kind':'model_character_progress','turn_id':turn_id,'job_id':job_id,
            'model_request_id':model_request_id,
            'output_characters':output_characters,
            'response_characters':response_characters,
        }
        await self.events.publish_live(scope,identity,value)
        if not job_id:
            await self.events.publish_live('turn',turn_id,value)


    async def latest_model_activity_error(self,turn_id:str,*,job_id:str="")->str:
        async with self.connections() as db:
            # Primary and delegated requests share the origin Turn. Fence the
            # request scope before ordering, using the immutable gateway event.
            if db.get_bind().dialect.name=="postgresql":
                scope=func.jsonb_extract_path_text(EventRow.payload_json,"job_id")
            else:
                scope=func.json_extract(EventRow.payload_json,"$.job_id")
            latest=(await db.execute(select(ItemRow,EventRow.source_execution_id).join(EventRow,
                (EventRow.item_id==ItemRow.id)&(EventRow.turn_id==ItemRow.turn_id)).where(
                ItemRow.turn_id==turn_id,ItemRow.type==ItemType.PLAN.value,
                EventRow.source_execution_id.startswith('gateway:'),func.coalesce(scope,'')==job_id
                ).order_by(ItemRow.sequence.desc()).limit(1))).first()
        if not latest:
            return ""
        row,source=latest
        if row.status!="failed":
            return ""
        try:value=json.loads(row.payload_json or "{}")
        except (TypeError,ValueError):return ""
        if (not isinstance(value,dict) or value.get("job_id","")!=job_id
                or not value.get("model_request_id") or source!="gateway:"+str(value["model_request_id"])):
            return ""
        code=value.get("error_code")
        if not code:
            return model_http_failure(value.get("http_status"))
        if isinstance(code,str):
            code=MODEL_TRANSPORT_CODES.get(code,code)
            if re.fullmatch(r"[a-z][a-z0-9_.-]{0,159}",code):return code
        return ""


    async def runtime_event_recorded(self, turn_id: str, execution_id: str, source_sequence: int) -> bool:
        if not execution_id or source_sequence <= 0:
            return False
        async with self.connections() as db:
            row = (await db.execute(select(EventRow.sequence).where(
                EventRow.turn_id == turn_id,
                EventRow.source_execution_id == execution_id,
                EventRow.source_sequence == source_sequence,
            ).limit(1))).scalar_one_or_none()
        return row is not None


    async def append_event(self, turn_id: str, kind: EventKind, payload: dict, *, item_id: str = "",
                           source_execution_id: str = "", source_sequence: int = 0,
                           lease_owner: str | None = None, recovery_generation: int | None = None) -> Event:
        async with self.event_lock(turn_id):
            return await self._append_event_locked(turn_id, kind, payload, item_id=item_id,
                source_execution_id=source_execution_id, source_sequence=source_sequence,
                lease_owner=lease_owner, recovery_generation=recovery_generation)


    async def _append_event_locked(self, turn_id: str, kind: EventKind, payload: dict, *, item_id: str,
                                   source_execution_id: str, source_sequence: int,
                                   lease_owner: str | None, recovery_generation: int | None) -> Event:
        async with self.connections.begin() as db:
            turn = await db.get(TurnRow, turn_id, with_for_update=True)
            if not turn:
                raise KeyError("turn_not_found")
            if lease_owner is not None:
                self.require_lease_row(turn, lease_owner, recovery_generation)
            if source_execution_id and source_sequence:
                existing = (await db.execute(select(EventRow).where(
                    EventRow.turn_id == turn_id,
                    EventRow.source_execution_id == source_execution_id,
                    EventRow.source_sequence == source_sequence,
                ).limit(1))).scalar_one_or_none()
                if existing:
                    return Event(turn_id=existing.turn_id, sequence=existing.sequence,
                        kind=EventKind(existing.kind), item_id=existing.item_id,
                        payload=json.loads(existing.payload_json), created_at=existing.created_at)
            last = (await db.execute(select(EventRow.sequence).where(EventRow.turn_id == turn_id).order_by(EventRow.sequence.desc()).limit(1))).scalar_one_or_none() or 0
            payload = _public_payload(turn_id, kind.value, payload)
            event = Event(turn_id=turn_id, sequence=last + 1, kind=kind, item_id=item_id, payload=payload)
            db.add(EventRow(turn_id=turn_id, sequence=event.sequence, kind=kind.value, item_id=item_id,
                payload_json=json.dumps(payload, ensure_ascii=False), source_execution_id=source_execution_id,
                source_sequence=source_sequence, created_at=event.created_at))
        if self.events and not (turn and turn.task_mode):
            await self.events.publish(event)
        return event


    async def event_high_water(self, turn_id: str) -> int:
        """For an already authorized thread, sample before loading its public state."""
        async with self.connections() as db:
            return int(await db.scalar(select(EventRow.sequence).where(
                EventRow.turn_id == turn_id).order_by(EventRow.sequence.desc()).limit(1)) or 0)

    async def events_after(self, turn_id: str, sequence: int, limit: int | None = None) -> list[Event]:
        async with self.connections() as db:
            query = select(EventRow).where(EventRow.turn_id == turn_id,
                EventRow.sequence > sequence).order_by(EventRow.sequence)
            if limit is not None:
                query = query.limit(limit)
            rows = (await db.execute(query)).scalars().all()
        return [Event(turn_id=row.turn_id, sequence=row.sequence, kind=EventKind(row.kind), item_id=row.item_id, payload=_public_payload(row.turn_id,row.kind,json.loads(row.payload_json)), created_at=row.created_at) for row in rows]


    async def set_turn_environment_phase(self,turn_id:str,phase:str,*,current:int=0,
            total:int=0,bytes_current:int=0,bytes_total:int=0,
            lease_owner:str,recovery_generation:int)->Event:
        allowed={"allocating_sandbox","reconciling_sandbox","retiring_sandbox","configuring_runtime","restoring_checkpoint",
            "verifying_project_files","reusing_project_files","updating_project_files",
            "adding_project_files","deleting_project_files","materializing_project_files",
            "mounting_project_files","restoring_user_skills",
            "materializing_input","starting_harness","saving_outputs","saving_checkpoint","verifying_checkpoint"}
        if (phase not in allowed or min(current,total,bytes_current,bytes_total)<0
                or current>total or bytes_current>bytes_total):
            raise ValueError("turn_environment_phase_invalid")
        return await self.append_event(turn_id,EventKind.STATE,{
            "environment_phase":phase,"environment_current":current,
            "environment_total":total,"environment_bytes_current":bytes_current,
            "environment_bytes_total":bytes_total},lease_owner=lease_owner,
            recovery_generation=recovery_generation)


    async def latest_turn_environment_phases(self,turn_ids:list[str])->dict[str,dict]:
        if not turn_ids:return {}
        async with self.connections() as db:
            latest=(select(EventRow.turn_id,func.max(EventRow.sequence).label("last_sequence"))
                .where(EventRow.turn_id.in_(turn_ids),EventRow.kind==EventKind.STATE.value,
                    EventRow.payload_json.like('%"environment_phase"%'))
                .group_by(EventRow.turn_id).subquery())
            rows=(await db.scalars(select(EventRow).join(latest,
                (latest.c.turn_id==EventRow.turn_id)&
                (latest.c.last_sequence==EventRow.sequence)))).all()
        result={}
        for row in rows:
            try:value=json.loads(row.payload_json)
            except (TypeError,ValueError):continue
            if isinstance(value,dict) and value.get("environment_phase"):
                result[row.turn_id]=value
        return result

    async def turn_sandbox_allocation_window(self, turn_id: str) -> tuple[datetime | None, str]:
        phases = ("allocating_sandbox", "reconciling_sandbox", "retiring_sandbox")
        async with self.connections() as db:
            rows = (await db.execute(select(EventRow.created_at, EventRow.payload_json).where(
                EventRow.turn_id == turn_id, EventRow.kind == EventKind.STATE.value,
                EventRow.payload_json.like('%"environment_phase"%')).order_by(EventRow.sequence))).all()
        allocation_phases = [(timestamp, phase) for timestamp, payload in rows
                             if (phase := json.loads(payload).get("environment_phase")) in phases]
        if not allocation_phases:
            return None, ""
        return utc_datetime(allocation_phases[0][0]), allocation_phases[-1][1]


    async def append_item(self, thread_id: str, turn_id: str, item_type: ItemType, *, status: str,
                          summary: str = "", payload: dict | None = None,
                          lease_owner: str | None = None, recovery_generation: int | None = None) -> Item:
        timestamp = now()
        async with self.connections.begin() as db:
            await db.execute(update(ThreadRow).where(ThreadRow.id == thread_id)
                .values(updated_at=ThreadRow.updated_at))
            turn = await db.get(TurnRow, turn_id, with_for_update=True)
            if not turn:
                raise KeyError("turn_not_found")
            if lease_owner is not None:
                self.require_lease_row(turn, lease_owner, recovery_generation)
            sequence = await self.next_item_sequence(db, thread_id)
            row = ItemRow(id=identifier(), thread_id=thread_id, turn_id=turn_id, sequence=sequence,
                type=item_type.value, status=status, summary=summary, payload_json=json.dumps(payload or {}, ensure_ascii=False),
                created_at=timestamp, updated_at=timestamp)
            db.add(row)
        return Item(id=row.id, thread_id=thread_id, turn_id=turn_id, sequence=row.sequence, type=item_type,
            status=status, summary=summary, payload=payload or {}, created_at=timestamp, updated_at=timestamp)


    async def append_agent_delta(self, thread_id: str, turn_id: str, text: str) -> Item:
        async with self.connections.begin() as db:
            await db.get(ThreadRow, thread_id, with_for_update=True)
            row = (await db.execute(select(ItemRow).where(ItemRow.turn_id == turn_id,
                ItemRow.type == ItemType.AGENT_MESSAGE.value, ItemRow.status == "in_progress")
                .order_by(ItemRow.sequence.desc()).limit(1))).scalar_one_or_none()
            if not row:
                sequence = await self.next_item_sequence(db, thread_id)
                row = ItemRow(id=identifier(), thread_id=thread_id, turn_id=turn_id, sequence=sequence,
                    type=ItemType.AGENT_MESSAGE.value, status="in_progress", summary="", payload_json="{}", created_at=now(), updated_at=now())
                db.add(row)
            row.summary += text
            row.updated_at = now()
        return Item(id=row.id, thread_id=thread_id, turn_id=turn_id, sequence=row.sequence, type=ItemType.AGENT_MESSAGE,
            status=row.status, summary=row.summary, payload=json.loads(row.payload_json), created_at=row.created_at, updated_at=row.updated_at)


    async def complete_agent_item(self, turn_id: str, status: str, *, lease_owner: str | None = None,
                                  recovery_generation: int | None = None) -> None:
        async with self.connections.begin() as db:
            turn = await db.get(TurnRow, turn_id, with_for_update=True)
            if not turn:
                raise KeyError("turn_not_found")
            if lease_owner is not None:
                self.require_lease_row(turn, lease_owner, recovery_generation)
            row = (await db.execute(select(ItemRow).where(ItemRow.turn_id == turn_id, ItemRow.type == ItemType.AGENT_MESSAGE.value).order_by(ItemRow.sequence.desc()).limit(1))).scalar_one_or_none()
            if row:
                row.status = status
                row.updated_at = now()


    @staticmethod
    async def _tool_row(db,turn_id,tool_use_id,execution_id):
        # Keep large command/output payloads out of Python until the exact
        # tool is selected. Prefer a matching execution over a legacy row.
        def field(name):
            if db.get_bind().dialect.name=="postgresql":
                return func.jsonb_extract_path_text(ItemRow.payload_json,name)
            return func.json_extract(ItemRow.payload_json,"$."+name)
        query=select(ItemRow).where(ItemRow.turn_id==turn_id,ItemRow.type==ItemType.TOOL.value,
            field("tool_use_id")==tool_use_id)
        if execution_id is not None:
            source=field("_execution_id")
            query=query.where(func.coalesce(source,execution_id)==execution_id).order_by(source.is_(None))
        return await db.scalar(query.order_by(ItemRow.sequence.desc()).limit(1))

    async def finish_tool_item(self, turn_id: str, tool_use_id: str, payload: dict) -> Item | None:
        async with self.connections.begin() as db:
            row=await self._tool_row(db,turn_id,tool_use_id,payload.get("_execution_id"))
            if not row:
                return None
            row.status = "failed" if payload.get("is_error") else "completed"
            name = str(payload.get("name") or "")
            row.summary = row.summary if name in {"", "tool"} else name
            previous = json.loads(row.payload_json)
            row.payload_json = json.dumps({**previous, **payload, "name": row.summary}, ensure_ascii=False)
            row.updated_at = now()
        return Item(id=row.id, thread_id=row.thread_id, turn_id=row.turn_id, sequence=row.sequence,
            type=ItemType.TOOL, status=row.status, summary=row.summary, payload=json.loads(row.payload_json),
            created_at=row.created_at, updated_at=row.updated_at)


    @staticmethod
    async def _include_prior_output(db, items, owner_id):
        """Supply a Turn baseline when the newest transcript window omits earlier calls."""
        current = next((item for item in reversed(items) if item.type == ItemType.PLAN
                        and item.status == "in_progress" and item.payload.get("model_request_id")
                        and not item.payload.get("job_id")), None)
        if current is None:
            return
        def field(name):
            if db.get_bind().dialect.name == "postgresql":
                return func.jsonb_extract_path_text(ItemRow.payload_json, name)
            return func.json_extract(ItemRow.payload_json, "$." + name)

        # Project only public counts, never fetch tool arguments or transcript bodies.
        def total(name):
            count = field(name).cast(Text)
            return func.sum(case((count.regexp_match(r"^[0-9]{1,15}$"), count.cast(BigInteger)), else_=0))

        output, response = (await db.execute(select(total("output_characters"), total("response_characters"))
            .select_from(ItemRow)
            .join(ThreadRow, ThreadRow.id == ItemRow.thread_id).where(
                ThreadRow.owner_id == owner_id, ItemRow.thread_id == current.thread_id,
                ItemRow.turn_id == current.turn_id, ItemRow.sequence < current.sequence,
                ItemRow.type == ItemType.PLAN.value, field("model_request_id").is_not(None),
                func.coalesce(field("job_id"), "") == ""))).one()
        current.payload["_prior_output_characters"] = int(output or 0)
        current.payload["_prior_response_characters"] = int(response or 0)

    async def items_after(self, thread_id: str, sequence: int = 0, limit: int = 200, owner_id: str | None = None, *, latest=False, before: int | None = None, compact=False) -> list[Item]:
        async with self.connections() as db:
            query = select(ItemRow).join(ThreadRow, ThreadRow.id == ItemRow.thread_id).where(
                ItemRow.thread_id == thread_id, ItemRow.sequence > sequence)
            if owner_id is not None:
                query = query.where(ThreadRow.owner_id == owner_id)
            if before is not None:
                query = query.where(ItemRow.sequence < before)
            if compact:
                # Keep all messages and errors. Avoid returning large tool buffers
                # on every refresh. A full read by sequence is still owner-scoped.
                body = ItemRow.payload_json.cast(Text)
                size = (func.octet_length(body) if db.get_bind().dialect.name == "postgresql"
                        else func.length(body))
                projection = case(((ItemRow.type == ItemType.TOOL.value) &
                    (ItemRow.status == "completed") & (size > 16384),
                    '{"_detail_deferred":true}'), else_=body)
                query = query.options(with_expression(ItemRow.payload_json, projection))
            order = ItemRow.sequence.desc() if latest else ItemRow.sequence
            rows = (await db.execute(query.order_by(order).limit(limit))).scalars().all()
            if latest:
                rows.reverse()
            items = []
            for row in rows:
                payload = json.loads(row.payload_json)
                summary = row.summary
                if row.type == ItemType.ERROR.value:
                    payload = _public_payload(row.turn_id, EventKind.ERROR.value, payload)
                    summary = payload["detail"]
                items.append(Item(id=row.id, thread_id=row.thread_id, turn_id=row.turn_id, sequence=row.sequence,
                    type=ItemType(row.type), status=row.status, summary=summary, payload=payload,
                    created_at=row.created_at, updated_at=row.updated_at))
            if latest and compact and owner_id and before is None and len(items) == limit:
                await self._include_prior_output(db, items, owner_id)
        return items


    @staticmethod
    def require_lease_row(row: TurnRow | None, owner: str,
                          generation: int | None) -> None:
        if (not row or row.lease_owner != owner or row.recovery_generation != generation
                or not row.lease_expires_at or utc_datetime(row.lease_expires_at) <= now()):
            raise RuntimeError("stale_turn_lease")


    @staticmethod
    async def require_lease(db, turn_id: str, owner: str, generation: int) -> None:
        owned = (await db.execute(update(TurnRow).where(TurnRow.id == turn_id,
            TurnRow.lease_owner == owner, TurnRow.recovery_generation == generation,
            TurnRow.lease_expires_at > now()).values(updated_at=TurnRow.updated_at)
            .returning(TurnRow.id))).scalar_one_or_none()
        if owned is None:
            raise RuntimeError("stale_turn_lease")
