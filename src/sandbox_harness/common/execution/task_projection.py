"""Build the bounded current public standalone-task snapshot."""
from __future__ import annotations

import json


TERMINAL_TASK_STATUSES = frozenset({"SUCCEEDED", "FAILED", "CANCELLED"})
WORK_GROUP_LIMIT = 12


def poll_after_milliseconds(status: str) -> int:
    return {
        "QUEUED": 5000,
        "RUNNING": 3000,
        "PAUSING": 2000,
        "RESUMING": 2000,
        "CANCELLING": 2000,
        "ACTION_REQUIRED": 10000,
        "PAUSED": 15000,
    }.get(status, 0)


def bounded_projection(value: dict, settings, *, generation: int, policy_digest: str) -> dict:
    result = dict(value)
    result.pop("result", None)
    result["generation"] = generation
    result["policy_digest"] = policy_digest
    result["poll_after_ms"] = poll_after_milliseconds(result.get("status", ""))
    actions = list(result.get("pending_actions") or [])[:settings.task_projection_pending_actions_limit]
    result["pending_actions"] = actions
    work_summary = dict(result.get("work_summary") or {})
    work_summary["groups"] = list(work_summary.get("groups") or [])[:WORK_GROUP_LIMIT]
    result["work_summary"] = work_summary
    progress = dict(result.get("progress") or {})
    progress["recent_steps"] = list(progress.get("recent_steps") or [])[
        :settings.task_projection_recent_steps_limit]
    message = progress.get("latest_message")
    if message:
        message = dict(message)
        limit = settings.task_projection_latest_message_max_characters
        text = str(message.get("text") or "")
        message["text"] = text[:limit] + ("…" if len(text) > limit else "")
        progress["latest_message"] = message
    result["progress"] = progress

    def encoded_size():
        return len(json.dumps(result, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), default=str).encode())

    maximum = settings.task_projection_max_bytes
    while encoded_size() > maximum and len(result["pending_actions"]) > 1:
        result["pending_actions"].pop()
    while encoded_size() > maximum and result["progress"]["recent_steps"]:
        result["progress"]["recent_steps"].pop()
    while encoded_size() > maximum and len(result["work_summary"]["groups"]) > 3:
        result["work_summary"]["groups"].pop()
    message = result["progress"].get("latest_message")
    while encoded_size() > maximum and message and len(message.get("text", "")) > 256:
        message["text"] = message["text"][:max(256, len(message["text"]) // 2)] + "…"
    while encoded_size() > maximum and len(result["work_summary"]["groups"]) > 1:
        result["work_summary"]["groups"].pop()
    if encoded_size() > maximum:
        raise RuntimeError("task_projection_size_limit")
    return json.loads(json.dumps(result, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), default=lambda value: (
            value.isoformat() if hasattr(value, "isoformat") else str(value))))
