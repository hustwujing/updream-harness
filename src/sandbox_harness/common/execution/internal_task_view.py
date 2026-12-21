"""Public task progress built from committed execution records."""
import asyncio
import json

from sandbox_harness.common.contracts.domain import EventKind, ItemType, TERMINAL, TurnState, now
from sandbox_harness.common.contracts.job_contracts import TERMINAL_JOB_STATES
from sandbox_harness.common.contracts.public_errors import public_job_result
from sandbox_harness.common.db.models import canonical_digest


def task_action(kind, value):
    if kind == "interaction":
        request = value.request
        questions = [{"id": str(question.get("id") or question.get("name") or index),
                      "label": str(question.get("question") or question.get("header")
                                   or question.get("label") or "补充信息")[:500],
                      "options": [str(option.get("label") or option.get("value") or "")[:200]
                                  if isinstance(option, dict) else str(option)[:200]
                                  for option in (question.get("options") or [])[:20]]}
                     for index, question in enumerate((request.get("questions") or [])[:20])
                     if isinstance(question, dict)]
        return {"action_id": value.id, "kind": kind, "status": value.status,
            "summary": str(request.get("prompt") or "需要补充信息")[:500],
            "decisions": ["answer"] if value.kind == "question" else ["approve", "reject"],
            "questions": questions or ([{"id": "answer", "label": "回答", "options": []}]
                                       if value.kind == "question" else []),
            "version": canonical_digest([value.id, request]), "expires_at": None}
    details = {
        "media": lambda: (f"{value.kind} · {value.model}",
            canonical_digest([value.id, value.model, value.generation_mode, value.parameters,
                              [source.model_dump(mode="json") for source in value.references], value.output_role])),
        "site": lambda: (f"发布 {value.name}", value.bundle_sha256),
        "jobs": lambda: (value.public_title or "执行任务组", value.request_digest),
    }
    summary, version = details[kind]()
    response = {"action_id": value.id, "kind": kind, "status": (
        value.state.value.lower() if kind == "jobs" else value.status),
        "summary": summary, "decisions": ["approve", "reject"], "questions": [],
        "version": version, "expires_at": value.expires_at}
    if kind == "media":
        response["details"] = {key: item for key, item in value.parameters.items()
            if isinstance(item, (int, float, bool)) or isinstance(item, str) and len(item) <= 2000}
    elif kind == "site":
        response["details"] = {"文件数": value.file_count, "站点路径": value.slug}
    return response


def media_batch_action(turn_id, drafts):
    kinds = {kind: sum(value.kind == kind for value in drafts)
             for kind in ("image", "video", "audio", "model3d")}
    statuses = {value.status for value in drafts}
    if "awaiting_confirmation" in statuses:
        status = "awaiting_confirmation"
    elif statuses and statuses <= {"confirmed"}:
        status = "confirmed"
    elif statuses and statuses <= {"cancelled", "expired"}:
        status = "cancelled"
    else:
        status = "changed"
    versions = [(value.id, task_action("media", value)["version"]) for value in drafts]
    expires = [value.expires_at for value in drafts if value.status == "awaiting_confirmation"]
    return {"action_id": "media-batch-" + turn_id, "turn_id": turn_id,
        "kind": "media_batch", "status": status,
        "summary": f"确认生成 {len(drafts)} 项内容", "decisions": ["approve", "reject"],
        "questions": [], "version": canonical_digest(["media-batch", turn_id, versions]),
        "expires_at": min(expires) if expires else None,
        "details": {"item_count": len(drafts), **{
            kind + "_count": count for kind, count in kinds.items() if count}}}


def _visible_actions(actions, include_completed):
    if include_completed:
        return actions
    return [action for action in actions if action["status"] in
            {"pending", "responding", "awaiting_confirmation", "prepared", "draft"}
            and (action["expires_at"] is None or action["expires_at"] > now())]


async def task_action_context(store, task_id, owner_id, *, include_completed=False):
    interactions, media, sites, jobs = await asyncio.gather(
        store.list_interactions(task_id, owner_id), store.list_media_drafts(task_id, owner_id),
        store.list_site_drafts(task_id, owner_id), store.list_job_group_drafts(task_id, owner_id))
    media_by_turn = {}
    legacy_media = []
    for value in media:
        if value.turn_id:
            media_by_turn.setdefault(value.turn_id, []).append(value)
        else:
            legacy_media.append(value)
    batch_rows = await asyncio.gather(*(store.media_batch_status(turn_id, owner_id)
        for turn_id in media_by_turn))
    batches = {turn_id: batch for turn_id, batch in zip(media_by_turn, batch_rows)}
    media_actions = [media_batch_action(turn_id, media_by_turn[turn_id])
        for turn_id, batch in batches.items()
        if batch and batch["status"] != "open"]
    media_actions.extend(task_action("media", value) for value in legacy_media)
    actions = [task_action(kind, value) for kind, rows in (
        ("interaction", interactions), ("site", sites), ("jobs", jobs)) for value in rows]
    actions.extend(media_actions)
    return _visible_actions(actions, include_completed), media, sites, jobs, batches


async def task_actions(store, task_id, owner_id, *, include_completed=False):
    actions, _, _, _, _ = await task_action_context(
        store, task_id, owner_id, include_completed=include_completed)
    return actions


def _bounded_public_value(value,*,depth=0):
    truncated=False
    if depth>=4:return str(value)[:4000],True
    if isinstance(value,str):return (value[:4000],len(value)>4000)
    if isinstance(value,(int,float,bool)) or value is None:return value,False
    if isinstance(value,list):
        rows=[]
        for item in value[:20]:
            row,changed=_bounded_public_value(item,depth=depth+1);rows.append(row);truncated|=changed
        return rows,truncated or len(value)>20
    if isinstance(value,dict):
        result={}
        for key,item in list(value.items())[:64]:
            row,changed=_bounded_public_value(item,depth=depth+1)
            result[str(key)[:120]]=row;truncated|=changed
        return result,truncated or len(value)>64
    return str(value)[:4000],True


def _public_media_references(references):
    result=[]
    for value in references[:20]:
        if hasattr(value,"model_dump"):value=value.model_dump(mode="json")
        if not isinstance(value,dict):continue
        path=str(value.get("project_path") or value.get("name") or "")
        result.append({key:item for key,item in {
            "name":path.rsplit("/",1)[-1],"role":value.get("role"),
            "usage":value.get("usage"),"mime":value.get("mime"),"size":value.get("size")
        }.items() if item not in {None,""}})
    return result


async def task_action_detail(store,task_id,owner_id,action_id,version):
    actions,media,sites,job_drafts,_=await task_action_context(
        store,task_id,owner_id,include_completed=True)
    action=next((value for value in actions if value["action_id"]==action_id),None)
    if action is None:raise KeyError("task_action_not_found")
    if action["version"]!=version:raise RuntimeError("task_action_version_changed")
    items=[];truncated=False
    if action["kind"] in {"media","media_batch"}:
        rows=([value for value in media if value.turn_id==action.get("turn_id")]
            if action["kind"]=="media_batch" else [value for value in media if value.id==action_id])
        for value in rows:
            parameters,changed=_bounded_public_value(value.parameters);truncated|=changed
            items.append({"id":value.id,"kind":value.kind,"model":value.model,
                "generation_mode":value.generation_mode,"output_role":value.output_role,
                "status":value.status,"parameters":parameters,
                "references":_public_media_references(value.references)})
    elif action["kind"]=="site":
        value=next((row for row in sites if row.id==action_id),None)
        if value:items=[{"id":value.id,"kind":"site","name":value.name,"slug":value.slug,
            "file_count":value.file_count,"total_size":value.total_size}]
    elif action["kind"]=="jobs":
        frozen=await store.get_job_group_draft_request(action_id,owner_id)
        if frozen:
            for value in frozen.jobs[:20]:
                parameters,changed=_bounded_public_value(value.parameters);truncated|=changed
                items.append({"id":value.local_job_id,"kind":value.kind.value,
                    "adapter":value.adapter,"descriptor_id":value.descriptor_id,
                    "parameters":parameters,"expected_outputs":[{
                        "role":row.artifact_role,"minimum":row.min_items,"maximum":row.max_items,
                        "mime_patterns":list(row.mime_patterns)} for row in value.expected_outputs]})
    return {"task_id":task_id,"action_id":action_id,"version":version,
        "kind":action["kind"],"status":action["status"],"summary":action["summary"],
        "details":action.get("details") or {},"questions":action.get("questions") or [],
        "items":items,"truncated":truncated}


def _work_group(group_id, kind, label, state, *, total, completed=0, failed=0,
                unknown=0, cancelled=0, waiting_confirmation=0, active=0, items=None, progress=None):
    value = {"id": group_id, "type": kind, "label": label, "state": state,
        "total": total, "completed": completed, "failed": failed,
        "cancelled": cancelled, "waiting_confirmation": waiting_confirmation,
        "active": active, "items": items or {}}
    if unknown:value["unknown"]=unknown
    if type(progress) is int:
        value["progress"] = max(0, min(100, progress))
    return value


def task_work_summary(media_drafts, media_batches, media_jobs, jobs, site_drafts,
                      site_jobs, job_drafts):
    groups = []
    media_by_turn = {}
    for draft in media_drafts:
        if draft.turn_id:
            media_by_turn.setdefault(draft.turn_id, []).append(draft)
    media_job_by_draft = {value.draft_id: value for value in media_jobs}
    for turn_id, drafts in media_by_turn.items():
        batch = media_batches.get(turn_id) or {}
        counts = {kind: sum(value.kind == kind for value in drafts)
                  for kind in ("image", "video", "audio", "model3d")}
        completed = failed = cancelled = waiting = active = unknown = 0
        collecting = running = False
        progress_values = []
        for draft in drafts:
            job = media_job_by_draft.get(draft.id)
            if job:
                if job.status == "succeeded":
                    completed += 1; progress_values.append(100)
                elif job.status == "unknown":
                    unknown += 1
                elif job.status == "failed":
                    failed += 1
                elif job.status == "cancelled":
                    cancelled += 1
                else:
                    active += 1
                    collecting = collecting or job.phase in {
                        "response_received", "downloading", "object_staged", "committed"}
                    running = running or job.status in {"submitted", "running", "retry_eligible"}
                    if type(job.progress) is int:progress_values.append(job.progress)
            elif draft.status == "awaiting_confirmation":
                if batch.get("status") == "open":active += 1
                else:waiting += 1
            elif draft.status == "confirmed":
                active += 1
            else:
                cancelled += 1
        if waiting:
            state = "waiting_confirmation"
        elif active:
            state = ("preparing" if batch.get("status") == "open" else
                     "collecting" if collecting else "running" if running else "queued")
        elif unknown:
            state = "unknown"
        elif failed:
            state = "failed"
        elif completed:
            state = "completed"
        else:
            state = "cancelled"
        progress = (round(sum(progress_values) / len(drafts))
                    if len(progress_values) == len(drafts) else None)
        groups.append(_work_group("media:" + turn_id, "media", "内容生成", state,
            total=len(drafts), completed=completed, failed=failed, cancelled=cancelled,
            waiting_confirmation=waiting, active=active, unknown=unknown,
            items={key:value for key,value in counts.items() if value}, progress=progress))

    jobs_by_group = {}
    for job in jobs:
        jobs_by_group.setdefault(job.group_id, []).append(job)
    job_labels = {"operation":"固定任务", "harness":"并行处理", "provider":"内容处理",
                  "site":"页面处理", "document":"文档处理"}
    for group_id, rows in jobs_by_group.items():
        states = [value.state.value for value in rows]
        kinds = [value.kind.value for value in rows]
        completed = states.count("SUCCEEDED")
        failed = sum(value in {"FAILED", "BLOCKED"} for value in states)
        unknown = states.count("UNKNOWN")
        cancelled = states.count("CANCELLED")
        active = len(rows) - completed - failed - cancelled - unknown
        if active:
            state = ("cancelling" if "CANCELLING" in states else "paused" if all(
                value == "PAUSED" for value in states if value not in {"SUCCEEDED", "FAILED", "CANCELLED"})
                else "running" if any(value in {"RUNNING", "WAITING_EXTERNAL", "PAUSING"}
                    for value in states) else "queued")
        elif unknown:state = "unknown"
        elif failed:state = "failed"
        elif completed:state = "completed"
        else:state = "cancelled"
        distinct = set(kinds)
        public_titles={value.group_public_title for value in rows if value.group_public_title}
        label = (next(iter(public_titles)) if len(public_titles)==1 else
            job_labels.get(next(iter(distinct)), "并行任务") if len(distinct) == 1 else "并行任务")
        groups.append(_work_group("jobs:" + group_id,
            next(iter(distinct)) if len(distinct) == 1 else "subtask", label, state,
            total=len(rows), completed=completed, failed=failed, cancelled=cancelled,
            active=active, unknown=unknown, items={key:kinds.count(key) for key in sorted(distinct)}))

    confirmed_groups = set(jobs_by_group)
    for draft in job_drafts:
        if (draft.state.value not in {"DRAFT", "AWAITING_CONFIRMATION"}
                or draft.confirmed_group_id in confirmed_groups):
            continue
        groups.append(_work_group("job-draft:" + draft.id, "subtask",
            draft.public_title or "并行任务",
            "waiting_confirmation", total=1, waiting_confirmation=1,
            items={"subtask":1}))

    site_jobs_by_project = {}
    for value in site_jobs:
        current = site_jobs_by_project.get(value.project_id)
        if current is None or value.created_at > current.created_at:
            site_jobs_by_project[value.project_id] = value
    site_drafts_by_project = {}
    for value in site_drafts:
        current = site_drafts_by_project.get(value.project_id)
        if current is None or value.expires_at > current.expires_at:
            site_drafts_by_project[value.project_id] = value
    for project_id in sorted(set(site_jobs_by_project) | set(site_drafts_by_project)):
        job = site_jobs_by_project.get(project_id); draft = site_drafts_by_project.get(project_id)
        if job:
            if job.status == "succeeded":
                state, completed, failed, cancelled, waiting, active = "completed", 1, 0, 0, 0, 0
            elif job.status in {"failed", "retry_exhausted"}:
                state, completed, failed, cancelled, waiting, active = "failed", 0, 1, 0, 0, 0
            elif job.status == "cancelled":
                state, completed, failed, cancelled, waiting, active = "cancelled", 0, 0, 1, 0, 0
            else:
                state, completed, failed, cancelled, waiting, active = (
                    "collecting" if job.phase in {"uploading", "activating", "verifying_files"}
                    else "queued" if job.status in {"created", "retry_wait"} else "running"), 0, 0, 0, 0, 1
            progress = job.progress
        elif draft and draft.status == "awaiting_confirmation":
            state, completed, failed, cancelled, waiting, active, progress = (
                "waiting_confirmation", 0, 0, 0, 1, 0, None)
        elif draft and draft.status in {"cancelled", "expired"}:
            state, completed, failed, cancelled, waiting, active, progress = (
                "cancelled", 0, 0, 1, 0, 0, None)
        else:
            state, completed, failed, cancelled, waiting, active, progress = (
                "preparing", 0, 0, 0, 0, 1, None)
        groups.append(_work_group("site:" + project_id, "site", "页面发布", state,
            total=1, completed=completed, failed=failed, cancelled=cancelled,
            waiting_confirmation=waiting, active=active, items={"site":1}, progress=progress))

    order = {"unknown":0, "waiting_confirmation":0, "failed":1, "running":2, "collecting":2,
             "queued":3, "preparing":3, "cancelling":3, "paused":4,
             "completed":5, "cancelled":6}
    groups.sort(key=lambda value:(order.get(value["state"], 9), value["id"]))
    unknown_total=sum(value.get("unknown",0) for value in groups)
    return {"total":sum(value["total"] for value in groups),
        "completed":sum(value["completed"] for value in groups),
        "active":sum(value["active"] for value in groups),
        "waiting_confirmation":sum(value["waiting_confirmation"] for value in groups),
        "failed":sum(value["failed"] for value in groups),
        **({"unknown":unknown_total} if unknown_total else {}),
        "cancelled":sum(value["cancelled"] for value in groups), "groups":groups}


async def internal_task_view(store, task_id, owner_id, max_priority, *, include_result=False,
                             recent_steps_limit=6, latest_message_max_characters=4000,
                             pending_actions_limit=20, include_queue_index=False):
    task = await store.get_internal_task(task_id, owner_id)
    if task is None:
        raise KeyError("task_not_found")
    turns, action_context, jobs, media, sites, control, continuation_pending = await asyncio.gather(
        store.project_turn_stages(task_id, owner_id), task_action_context(store, task_id, owner_id),
        store.list_jobs_for_thread(task_id), store.list_media_jobs(task_id, owner_id),
        store.list_site_jobs(task_id, owner_id), store.get_thread_control(task_id, owner_id),
        store.internal_task_job_continuations_pending(task_id))
    actions, media_drafts, site_drafts, job_drafts, media_batch_map = action_context
    turn = turns[-1] if turns else None
    state = turn.state if turn else TurnState.QUEUED
    primary_active = state != TurnState.QUEUED and state not in TERMINAL
    child_active = any(job.state not in TERMINAL_JOB_STATES for job in jobs)
    external_active = any(job.status not in {"succeeded", "failed", "cancelled", "unknown"}
                          for job in media) or any(job.status in {
                              "queued", "running", "retry_eligible", "uploading", "activating"}
                              for job in sites)
    missing_batch_turns = [value.id for value in turns if value.id not in media_batch_map]
    missing_batches = await asyncio.gather(*(store.media_batch_status(value, owner_id)
        for value in missing_batch_turns))
    media_batch_map.update(zip(missing_batch_turns, missing_batches))
    media_batches = [media_batch_map.get(value.id) for value in turns]
    continuation_pending = continuation_pending or any(
        batch and batch["status"] not in {"continued", "blocked"} for batch in media_batches)
    status = "QUEUED"
    if actions and state not in {TurnState.FAILED, TurnState.CANCELLED}:
        status = "ACTION_REQUIRED"
    elif state != TurnState.QUEUED:
        status = {TurnState.COMPLETED: "SUCCEEDED", TurnState.FAILED: "FAILED",
                  TurnState.CANCELLED: "CANCELLED", TurnState.PAUSED: "PAUSED"}.get(state, "RUNNING")
        if status in {"RUNNING", "SUCCEEDED"} and (child_active or external_active or continuation_pending):
            status = "RUNNING"
        if turn.cancel_requested and state not in TERMINAL:
            status = "CANCELLING"
    actions = actions[:pending_actions_limit]
    if control.state.value == "PAUSING":
        status = "PAUSING"
    elif control.state.value == "RESUMING":
        status = "RESUMING"
    elif control.state.value == "PAUSED":
        participants = await store.list_pause_participants(task_id, control.generation)
        primary = next((row for row in participants if row.kind == "primary_harness"), None)
        paused_turn = next((row for row in turns
            if primary and row.id == primary.participant_id), None)
        if (paused_turn and paused_turn.state == TurnState.PAUSED
                and (not paused_turn.runtime_execution_id or primary.checkpoint_ref)):
            status = "PAUSED"
        elif paused_turn and paused_turn.state not in TERMINAL:
            status = "PAUSING"
    if task.cancel_requested_at:
        status = "CANCELLING" if child_active or external_active or turn and state not in TERMINAL else "CANCELLED"
        actions = []
    elif task.execution_kind == "operation" and status != "ACTION_REQUIRED":
        if child_active:
            status = "QUEUED" if all(job.state.value in {"CREATED", "QUEUED"} for job in jobs) else "RUNNING"
        elif jobs:
            status = "SUCCEEDED" if all(job.state.value == "SUCCEEDED" for job in jobs) else "FAILED"
    elif task.execution_kind=="agent":
        if task.completion_state=="SUCCEEDED":
            status=("ACTION_REQUIRED" if actions else "RUNNING" if (
                child_active or external_active or continuation_pending) else "SUCCEEDED")
        elif task.completion_state=="FAILED":status="FAILED"
        elif task.completion_state=="ACTION_REQUIRED":
            status=("ACTION_REQUIRED" if actions else "RUNNING" if (
                primary_active or child_active or external_active or continuation_pending)
                else "ACTION_REQUIRED")
        elif task.completion_state in {"PENDING","CONTINUING"} and status=="SUCCEEDED":
            status="RUNNING"
    items, messages = await asyncio.gather(
        store.internal_task_items(task_id, [ItemType.TOOL.value, ItemType.PLAN.value],
            max(16, recent_steps_limit * 2)),
        store.internal_task_items(task_id, [ItemType.AGENT_MESSAGE.value], 5))
    activity = ""
    for item in items:
        if not turn or item.turn_id != turn.id or item.status != "in_progress":
            continue
        name = item.summary.lower()
        if json.loads(item.payload_json).get("model_request_id"):
            activity = "正在等待模型响应"
        elif item.type == ItemType.TOOL.value:
            activity = ("正在读取资料" if any(token in name for token in ("read", "search"))
                        else "正在处理文件" if any(token in name for token in ("write", "filechange"))
                        else "正在执行工具")
        if activity:
            break
    recent_steps = []
    for item in items:
        payload = json.loads(item.payload_json)
        if item.type == ItemType.PLAN.value and payload.get("model_request_id"):
            response_characters = payload.get("response_characters")
            output_characters = payload.get("output_characters")
            recent_steps.append({"id": item.id, "kind": "model", "status": item.status,
                "updated_at": item.updated_at,
                "response_characters": max(0, response_characters) if type(response_characters) is int else 0,
                "output_characters": max(0, output_characters) if type(output_characters) is int else 0})
        elif item.type == ItemType.TOOL.value:
            recent_steps.append({"id": item.id, "kind": "tool", "status": item.status,
                "updated_at": item.updated_at})
    recent_steps = recent_steps[:recent_steps_limit]
    if task.execution_kind == "operation":
        recent_steps = [{"id": job.id, "kind": "job", "status": job.state.value,
            "updated_at": job.updated_at} for job in sorted(
                jobs, key=lambda value: value.updated_at, reverse=True)[:recent_steps_limit]]
    latest_message = next((item for item in messages if item.status == "completed" and item.summary and
        (item.summary != EventKind.TEXT_DELTA.value or json.loads(item.payload_json).get("text"))), None)
    activity_times = [value["updated_at"] for value in recent_steps]
    if latest_message:
        activity_times.append(latest_message.updated_at)
    if turn and turn.public_activity.get("updated_at"):
        activity_times.append(turn.public_activity["updated_at"])
    progress = {"recent_steps": recent_steps,
        "latest_message": ({"id": latest_message.id,
            "text": latest_message.summary[:latest_message_max_characters] + (
                "…" if len(latest_message.summary) > latest_message_max_characters else ""),
            "updated_at": latest_message.updated_at}
            if latest_message else None),
        "last_activity_at": max(activity_times, default=None)}
    queue = None
    if status == "QUEUED":
        if task.execution_kind == "operation" and jobs:
            queue = await store.internal_operation_queue_position(jobs[0],
                calculate_position=not include_queue_index)
        elif turn:
            queue = await store.internal_task_queue_position(turn.id, max_priority,
                calculate_position=not include_queue_index)
    if queue and not include_queue_index:
        queue={key:item for key,item in queue.items() if not key.startswith("_")}
    work_summary = task_work_summary(media_drafts, media_batch_map, media, jobs,
        site_drafts, sites, job_drafts)
    public_activity=(turn.public_activity if turn and status=="RUNNING" else {})
    response = {"task_id": task_id, "status": status, "stage": (turn.execution_stage if turn else "queued"),
        "activity": activity if status == "RUNNING" else "", "queue": queue, "pending_actions": actions,
        "progress": progress, "public_activity":public_activity, "work_summary": work_summary,
        "subtasks": {"total": len(jobs), "finished": sum(job.state in TERMINAL_JOB_STATES for job in jobs),
                     "succeeded": sum(job.state.value == "SUCCEEDED" for job in jobs)},
        "created_at": task.created_at, "updated_at": turn.updated_at if turn else task.created_at}
    response["controls"] = {"can_pause": task.execution_kind == "agent" and status in {"QUEUED", "RUNNING"},
        "can_resume": task.execution_kind == "agent" and status == "PAUSED" and not control.degraded,
        "can_cancel": status not in {"SUCCEEDED", "FAILED", "CANCELLED", "CANCELLING"}}
    if status in {"PAUSING", "PAUSED", "RESUMING"}:
        response["pause_generation"] = control.generation
        response["pause_degraded"] = control.degraded
    if status == "FAILED" and task.execution_kind == "operation" and jobs:
        job = next(job for job in jobs if job.state.value != "SUCCEEDED")
        result = public_job_result(job.result, identity=job.id, origin="job-worker")
        response["error"] = {"code": result.get("error_code", "task_operation_failed"),
                             "message": result.get("error_message", ""),
                             "reason": result.get("error_reason", ""),
                             "action": result.get("error_guidance", ""),
                             "troubleshooting_id": result.get("troubleshooting_id", "")}
    elif status == "FAILED" and turn:
        response["error"] = {"code": turn.error_code, "message": turn.error_message, "action": turn.error_action,
                             "troubleshooting_id": turn.troubleshooting_id}
    if include_result and status in {"SUCCEEDED", "FAILED", "CANCELLED"}:
        messages = await store.internal_task_items(task_id, [ItemType.AGENT_MESSAGE.value], 100)
        files = [artifact for attempt in turns for artifact in await store.artifacts(attempt.id)]
        response["result"] = {"text": "\n\n".join(item.summary for item in reversed(messages)),
            "artifacts": [{"id": value.id, "path": value.path, "mime": value.mime, "size": value.size}
                          for value in files],
            "completion":json.loads(task.completion_receipt_json or "{}")}
        response["result"]["media"] = [{"id": value.id, "kind": value.kind,
            "status": value.status, "progress": value.progress, "error_code": value.error_code,
            "error_message": value.error_message, "error_reason": value.error_reason,
            "error_guidance": value.error_guidance, "troubleshooting_id": value.troubleshooting_id,
            "side_effect_state": value.side_effect_state, "retry_class": value.retry_class,
            "failed_phase": value.failed_phase, "retryable": value.retryable,
            "artifacts": [{"id": output.artifact_id, "path": output.filename,
                "mime": output.mime, "size": output.size} for output in value.outputs if output.artifact_id]}
            for value in media]
        projects = await store.list_site_projects(task_id, owner_id)
        response["result"]["sites"] = [{"id": value.id, "name": value.name,
            "status": value.status, "public_url": value.public_url} for value in projects]
        if task.execution_kind == "operation":
            outputs = await asyncio.gather(*(store.list_job_artifacts(job.id) for job in jobs))
            response["result"]["artifacts"].extend(
                {"id": value.artifact_id, "path": value.filename, "mime": value.mime, "size": value.size}
                for group in outputs for value in group)
    return response
