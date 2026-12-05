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
        "jobs": lambda: ("执行任务组", value.request_digest),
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


async def task_actions(store, task_id, owner_id, *, include_completed=False):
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
    media_actions = [media_batch_action(turn_id, media_by_turn[turn_id])
        for turn_id, batch in zip(media_by_turn, batch_rows)
        if batch and batch["status"] != "open"]
    media_actions.extend(task_action("media", value) for value in legacy_media)
    actions = [task_action(kind, value) for kind, rows in (
        ("interaction", interactions), ("site", sites), ("jobs", jobs)) for value in rows]
    actions.extend(media_actions)
    if include_completed:
        return actions
    return [action for action in actions if action["status"] in
            {"pending", "responding", "awaiting_confirmation", "prepared", "draft"}
            and (action["expires_at"] is None or action["expires_at"] > now())]


async def internal_task_view(store, task_id, owner_id, max_priority, *, include_result=False,
                             recent_steps_limit=6, latest_message_max_characters=4000,
                             pending_actions_limit=20, include_queue_index=False):
    task = await store.get_internal_task(task_id, owner_id)
    if task is None:
        raise KeyError("task_not_found")
    turns, actions, jobs, media, sites, control, continuation_pending = await asyncio.gather(
        store.project_turn_stages(task_id, owner_id), task_actions(store, task_id, owner_id),
        store.list_jobs_for_thread(task_id), store.list_media_jobs(task_id, owner_id),
        store.list_site_jobs(task_id, owner_id), store.get_thread_control(task_id, owner_id),
        store.internal_task_job_continuations_pending(task_id))
    turn = turns[-1] if turns else None
    state = turn.state if turn else TurnState.QUEUED
    child_active = any(job.state not in TERMINAL_JOB_STATES for job in jobs)
    external_active = any(job.status not in {"succeeded", "failed", "cancelled", "unknown"}
                          for job in media) or any(job.status in {
                              "queued", "running", "retry_eligible", "uploading", "activating"}
                              for job in sites)
    media_batches = await asyncio.gather(*(store.media_batch_status(value.id, owner_id) for value in turns))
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
    latest_message = next((item for item in messages if item.summary and
        (item.summary != EventKind.TEXT_DELTA.value or json.loads(item.payload_json).get("text"))), None)
    activity_times = [value["updated_at"] for value in recent_steps]
    if latest_message:
        activity_times.append(latest_message.updated_at)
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
            queue = await store.internal_operation_queue_position(jobs[0])
        elif turn:
            queue = await store.internal_task_queue_position(turn.id, max_priority)
    if queue and not include_queue_index:
        queue={key:item for key,item in queue.items() if not key.startswith("_")}
    response = {"task_id": task_id, "status": status, "stage": (turn.execution_stage if turn else "queued"),
        "activity": activity if status == "RUNNING" else "", "queue": queue, "pending_actions": actions,
        "progress": progress,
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
        result = public_job_result(job.result, identity=job.id, origin="job")
        response["error"] = {"code": result.get("error_code", "task_operation_failed"),
                             "message": result.get("error_message", ""),
                             "troubleshooting_id": result.get("troubleshooting_id", "")}
    elif status == "FAILED" and turn:
        response["error"] = {"code": turn.error_code, "message": turn.error_message,
                             "troubleshooting_id": turn.troubleshooting_id}
    if include_result and status in {"SUCCEEDED", "FAILED", "CANCELLED"}:
        messages = await store.internal_task_items(task_id, [ItemType.AGENT_MESSAGE.value], 100)
        files = [artifact for attempt in turns for artifact in await store.artifacts(attempt.id)]
        response["result"] = {"text": "\n\n".join(item.summary for item in reversed(messages)),
            "artifacts": [{"id": value.id, "path": value.path, "mime": value.mime, "size": value.size}
                          for value in files]}
        response["result"]["media"] = [{"id": value.id, "kind": value.kind,
            "status": value.status, "progress": value.progress, "error_code": value.error_code,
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
