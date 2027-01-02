from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from .instructions import runtime_instructions
from .state import capability_token_file


STABLE_ERROR_CODE=re.compile(r"^[a-z][a-z0-9_.-]{0,159}$")


_NATIVE_ERRORS = {
    "contextWindowExceeded": "model_context_exceeded",
    "serverOverloaded": "model_service_overloaded",
    "unauthorized": "model_access_denied",
    "badRequest": "model_request_invalid",
    "responseStreamDisconnected": "model_stream_incomplete",
    "responseStreamConnectionFailed": "model_connection_failed",
    "responseTooManyFailedAttempts": "model_response_failed",
}
_MODEL_STATUS = {400:"model_request_invalid",401:"model_access_denied",403:"model_access_denied",
    413:"model_request_too_large",429:"model_rate_limited",503:"model_service_overloaded",
    502:"model_upstream_unavailable",504:"model_response_timeout"}


def _native_model_error(value):
    # Codex uses both unit variants and single-key externally tagged enums.
    if isinstance(value,str):
        return _NATIVE_ERRORS.get(value)
    if not isinstance(value,dict):
        return None
    variant,body=next(iter(value.items())) if len(value)==1 else ("",None)
    if variant not in (*_NATIVE_ERRORS,"httpConnectionFailed","httpStatusCode"):
        return None
    status=(body.get("httpStatusCode") if isinstance(body,dict)
            else body if variant=="httpStatusCode" else None)
    if isinstance(status,str) and status.isascii() and status.isdigit() and len(status)==3:
        status=int(status)
    if type(status) is int and status in _MODEL_STATUS:
        return _MODEL_STATUS[status]
    return _NATIVE_ERRORS.get(variant)


def normalize_error_code(value) -> str:
    """Reduce arbitrary native error payloads to one bounded public-safe code."""
    def local_budget(item)->bool:
        if isinstance(item,dict):return any(local_budget(key) or local_budget(child)
            for key,child in item.items())
        if isinstance(item,(list,tuple)):return any(local_budget(child) for child in item)
        return 'model_token_budget_exhausted' in str(item or '').lower()
    def rate_limited(item) -> bool:
        if isinstance(item,dict):
            return any((str(key).lower() in {"httpstatuscode","status","status_code","code"}
                    and str(child)=="429")
                or rate_limited(child) for key,child in item.items())
        if isinstance(item,(list,tuple)):return any(rate_limited(child) for child in item)
        text=str(item or "").lower()
        return text=="429" or "rate_limit" in text or "rate limit" in text or "too many" in text
    if local_budget(value):return "model_token_budget_exhausted"
    native=_native_model_error(value)
    if native:return native
    if rate_limited(value):return "model_rate_limited"
    if isinstance(value,str) and STABLE_ERROR_CODE.fullmatch(value):return value
    return "harness_failed"


@dataclass(frozen=True)
class HarnessCommand:
    argv: list[str]
    environment: dict[str, str]
    streaming_input: bool = False
    control_input: bool = False
    batched_completion: bool = False
    replay_user_messages: bool = False


def command(harness: str, model: str, native_thread_id: str = "") -> HarnessCommand:
    gateway = os.environ["HARNESS_GATEWAY_URL"].rstrip("/")
    token_file = str(capability_token_file())
    capability_token = Path(token_file).read_text().strip()
    preload = "--require=/usr/local/lib/sandbox-playwright-proxy.cjs"
    node_options = " ".join(filter(None, [os.environ.get("NODE_OPTIONS", ""), preload]))
    common = {"HARNESS_CAPABILITY_TOKEN_FILE": token_file, "HARNESS_MODEL": model,
        "NODE_OPTIONS": node_options}
    override = os.environ.get("HARNESS_COMMAND_JSON")
    if override:
        value = json.loads(override)
        return HarnessCommand(list(value[harness]), common, streaming_input=harness == "claude")
    if harness == "codex":
        compact_limit=max(1,int(os.environ.get('HARNESS_COMPACT_TOKEN_LIMIT','100000')))
        post_turn_percent=max(0,min(100,int(os.environ.get('HARNESS_POST_TURN_COMPACT_PERCENT','60'))))
        codex_home = Path("/workspace/state/codex")
        codex_home.mkdir(parents=True, exist_ok=True)
        config = "\n".join([
            "model = " + json.dumps(model),
            'model_provider = "sandbox_gateway"',
            'approval_policy = "never"',
            'sandbox_mode = "danger-full-access"',
            "model_reasoning_effort = " + json.dumps(os.environ.get("HARNESS_REASONING_EFFORT", "high")),
            f'model_auto_compact_token_limit = {compact_limit}',
            'model_auto_compact_token_limit_scope = "total"',
            f'model_post_turn_compact_threshold_percent = {post_turn_percent}',
            '[model_providers.sandbox_gateway]',
            'name = "Sandbox Harness capability gateway"',
            "base_url = " + json.dumps(gateway + "/v1/models/codex"),
            'wire_api = "responses"',
            'env_key = "OPENAI_API_KEY"',
            'requires_openai_auth = false',
            'request_max_retries = 1',
            'stream_max_retries = 1',
            '[model_providers.sandbox_gateway.capabilities]',
            'remote_compaction = "unsupported"',
            '[features]',
            'multi_agent = true',
            'multi_agent_v2 = true',
            '[shell_environment_policy]',
            'inherit = "all"',
            'ignore_default_excludes = false',
            'experimental_use_profile = false',
            'set = { PATH = '+json.dumps(os.environ.get('PATH',''))+
                ', BASH_ENV = '+json.dumps(os.environ.get('BASH_ENV',''))+
                ', HARNESS_CAPABILITY_TOKEN_FILE = '+json.dumps(token_file)+' }',
            '',
        ])
        (codex_home / "config.toml").write_text(config)
        argv = ["python", "-m", "sandbox_runtime.codex_runner", "--model", model]
        if native_thread_id:
            argv += ["--thread-id", native_thread_id]
        return HarnessCommand(argv, {**common, "CODEX_HOME": str(codex_home), "OPENAI_API_KEY": capability_token},
            streaming_input=True, control_input=True, batched_completion=True)
    if harness == "claude":
        argv = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                "--include-partial-messages", "--replay-user-messages",
                "--permission-mode", "bypassPermissions", "--append-system-prompt", runtime_instructions(),
                "--model", model]
        if native_thread_id:
            argv += ["--resume", native_thread_id]
        return HarnessCommand(argv, {**common, "CLAUDE_CONFIG_DIR": "/workspace/state/claude",
            # Leave room for native summarization before a long tool round.
            "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "160000",
            "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "75",
            "ANTHROPIC_BASE_URL": gateway + "/v1/models/claude",
            "ANTHROPIC_API_KEY": capability_token}, streaming_input=True, replay_user_messages=True)
    if harness == "deepseek":
        argv = ["python", "-m", "sandbox_runtime.deepseek_runner", "--model", model]
        if native_thread_id:
            argv += ["--session-id", native_thread_id]
        return HarnessCommand(argv, {
            **common,
            "DSH_HOME": "/workspace/state/dsh",
            "DSH_PERMISSION_MODE": "danger-full-access",
            "DEEPSEEK_BASE_URL": gateway + "/v1/models/deepseek",
            "DEEPSEEK_API_KEY": capability_token,
            "DEEPSEEK_REASONING_EFFORT": os.environ.get("HARNESS_REASONING_EFFORT", "high"),
        }, streaming_input=True, control_input=True)
    raise ValueError("Unsupported Harness")


def streaming_user_message(message: str, *, message_id: str = "") -> bytes:
    frame = {"type": "user", "message": {"role": "user", "content": [
        {"type": "text", "text": message},
    ]}, "parent_tool_use_id": None, "session_id": ""}
    if message_id:
        frame["uuid"] = message_id
    return (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def control_user_message(message: str, input_id: str | None = None) -> bytes:
    return (json.dumps({"type": "input", "id": input_id or __import__("uuid").uuid4().hex, "message": message},
        ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def control_interaction_response(interaction_id: str, response: dict) -> bytes:
    return (json.dumps({"type": "interaction_response", "id": interaction_id, "response": response},
        ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def normalize_many(harness, line, state=None, *, native=None):
    """One native Claude message can close multiple distinct tool calls."""
    if harness=="claude":
        if native is None:
            try:native=json.loads(line)
            except (TypeError,ValueError):native=None
        if isinstance(native, dict) and native.get("parent_tool_use_id") and native.get("type") != "system":
            return []
        if isinstance(native,dict) and native.get("type")=="user":
            results=[part for part in (native.get("message") or {}).get("content",[])
                     if isinstance(part,dict) and part.get("type")=="tool_result"]
            if len(results)>1:
                events = [{"kind":"tool_finished","payload":{"name":"tool",
                    "tool_use_id":part.get("tool_use_id",""),"result":part.get("content",""),
                    "is_error":bool(part.get("is_error"))}} for part in results]
                return _claude_agent_events(events, state)
    event=normalize(harness,line,state)
    events = [event] if event is not None else []
    return _claude_agent_events(events, state) if harness == "claude" else events


def _claude_agent_events(events, state):
    # Direct Agent calls may finish synchronously without a task notification.
    if state is None:
        return events
    active = state.setdefault("claude_agents", {})
    output = []
    for event in events:
        output.append(event)
        payload = event["payload"]
        key = payload.get("tool_use_id")
        if not isinstance(key, str) or not 0 < len(key) <= 160:
            continue
        if event["kind"] == "tool_started" and payload.get("name") in ("Agent", "Task"):
            detail = payload.get("detail") or {}
            active[key] = isinstance(detail, dict) and detail.get("run_in_background") is True
            status = "running"
        elif event["kind"] == "tool_finished" and key in active:
            background = active.pop(key)
            if background and not payload.get("is_error"):
                continue
            status = "failed" if payload.get("is_error") else "completed"
        else:
            continue
        output.append(_agent_event({"type":"system", "task_id":key,
                                    "task_type":"local_agent", "status":status}))
    return output


def starts_assistant_message(harness: str, native: dict, state: dict) -> bool:
    """Recognize native reply boundaries. Never export the native message ID."""
    identity = None
    explicit_start = False
    if harness == "codex":
        params = native.get("params") or {}
        method = native.get("method")
        if method == "item/agentMessage/delta":
            identity = params.get("itemId")
        elif method in ("item/started", "item/completed"):
            item = params.get("item") or {}
            if item.get("type") == "agentMessage":
                identity = item.get("id")
                explicit_start = method == "item/started"
        elif native.get("type") == "item.completed":
            item = native.get("item") or {}
            if item.get("type") == "agent_message":
                identity = item.get("id")
    elif harness == "claude" and native.get("type") == "stream_event" and not native.get("parent_tool_use_id"):
        event = native.get("event") or {}
        if event.get("type") == "message_start":
            identity = (event.get("message") or {}).get("id")
            explicit_start = True
    elif harness == "deepseek" and native.get("type") == "deepseek.notification":
        event = ((native.get("event") or {}).get("payload") or {}).get("event") or {}
        if event.get("type") == "assistant/message":
            data = event.get("data") or {}
            identity = (data.get("message") or {}).get("id") or data.get("id")
    if not identity:
        if explicit_start:
            state.pop("assistant_message_id", None)
        return explicit_start
    if identity == state.get("assistant_message_id"):
        return False
    state["assistant_message_id"] = identity
    return True


def _tool_failed(item):
    return bool(item.get("is_error") or item.get("isError") or
        item.get("status") in ("failed","declined","error") or
        item.get("exitCode",item.get("exit_code")) not in (None,0))


def _agent_event(event):
    # Structured observations must not coalesce with unrelated tool text.
    identity = hashlib.sha256(json.dumps(event, sort_keys=True).encode()).hexdigest()
    return {"kind": "tool_output", "payload": {"tool_use_id": "native-" + identity,
            "event": event, "text": ""}}


def _codex_agents(item):
    receivers = item.get("receiverThreadIds", item.get("receiver_thread_ids", []))
    states = item.get("agentsStates", item.get("agents_states", {}))
    if not isinstance(receivers, list) or not isinstance(states, dict):
        return None
    agents = []
    for key in dict.fromkeys(k for k in receivers[:128] + list(states)[:128]
                             if isinstance(k, str) and 0 < len(k) <= 160):
        entry = states.get(key)
        status = entry.get("status") if isinstance(entry, dict) else None
        if status not in ("pendingInit", "running", "completed", "errored", "shutdown", "notFound"):
            if item.get("tool") not in ("spawnAgent", "spawn_agent") or item.get("status") == "failed":
                continue
            status = "running"
        agents.append({"id": key, "state": status})
    return _agent_event({"native_agents": agents}) if agents else None


def normalize(harness: str, line: str, state: dict | None = None) -> dict:
    try:
        value = json.loads(line)
    except (ValueError, TypeError):
        return {"kind": "text_delta", "payload": {"text": line + "\n"}}
    if not isinstance(value, dict):
        return {"kind": "tool_output", "payload": {"text": line}}
    kind = value.get("type") or value.get("event") or "tool_output"
    method = value.get("method", "")
    params = value.get("params") or {}
    if kind == "harness.input.completed":
        return {"kind": "step_finished", "payload": {"name": "Input completed", "input_completed": True,
            "input_ids": value.get("input_ids", []), "is_error": value.get("status") in {"failed", "interrupted", "cancelled"}}}
    if kind == "harness.interaction.requested":
        return {"kind": "waiting_user", "payload": {
            "interaction_id": str(value.get("id", "")),
            "interaction_kind": value.get("interaction_kind", "approval"),
            "prompt": value.get("prompt", "需要用户确认"),
            "options": value.get("options") or [],
            "questions": value.get("questions") or [],
        }}
    if kind == "harness.interaction.applied":
        return {"kind":"step_finished","payload":{
            "name":"Interaction applied","interaction_applied":True,
            "interaction_id":str(value.get("id", ""))}}
    if harness == "codex" and (method in ("item/started", "item/completed")
                               or kind in ("item.started", "item.completed")):
        item = (params if method else value).get("item") or {}
        if item.get("type") == "subAgentActivity":
            child = item.get("agentThreadId")
            if not isinstance(child, str) or not 0 < len(child) <= 160:
                return None
            # Completion of a spawn call only means the child was started.
            status = {"started": "running", "interacted": "running",
                      "interrupted": "cancelled", "completed": "completed"}.get(item.get("kind"))
            if status:
                return _agent_event({"native_agents": [{"id": child, "state": status}]})
            return None
        if item.get("type") in ("collabAgentToolCall", "collab_tool_call"):
            return _codex_agents(item)
    if harness == "claude" and kind == "system" and value.get("subtype") in (
            "task_started", "task_progress", "task_notification"):
        event = {k: value[k] for k in ("type", "subtype", "task_id", "task_type", "status")
                 if isinstance(value.get(k), str) and len(value[k]) <= 160}
        if state is not None and event.get("task_type") == "local_agent" and event.get("task_id"):
            tool_id = value.get("tool_use_id")
            if isinstance(tool_id, str) and tool_id in state.get("claude_agents", {}):
                state.setdefault("claude_task_tools", {})[event["task_id"]] = tool_id
        if state is not None and event.get("task_id"):
            task = event["task_id"]
            event["task_id"] = state.get("claude_task_tools", {}).get(task, task)
        for field in ("workflow_agent_tool_calls", "workflow_progress"):
            rows = value.get(field)
            if isinstance(rows, list):
                event[field] = [{k: row[k] for k in ("type", "index", "state", "toolCalls",
                                "startedAt", "durationMs") if k in row and
                                (type(row[k]) is int or isinstance(row[k], str) and len(row[k]) <= 32)}
                                for row in rows[:256] if isinstance(row, dict)]
        return _agent_event(event)
    if harness == "codex" and method == "item/agentMessage/delta":
        return {"kind": "text_delta", "payload": {"text": params.get("delta", "")}}
    if harness == "codex" and method in {"item/started", "item/completed"}:
        item = params.get("item") or {}; identity = item.get("id", ""); item_type = item.get("type", "tool")
        if item_type == "agentMessage" and method == "item/completed":
            return {"kind": "text_delta", "payload": {"text": item.get("text", ""), "snapshot": True}}
        if item_type in {"commandExecution", "fileChange", "imageView", "mcpToolCall", "dynamicToolCall"}:
            payload = {"name": item_type, "tool_use_id": identity}
            payload["detail" if method == "item/started" else "result"] = item
            if method == "item/completed":
                payload["is_error"] = _tool_failed(item)
            return {"kind": "tool_started" if method == "item/started" else "tool_finished", "payload": payload}
        return None
    if harness == "codex" and method in {"item/commandExecution/outputDelta", "item/fileChange/outputDelta"}:
        return {"kind": "tool_output", "payload": {"name": "tool", "tool_use_id": params.get("itemId", ""), "text": params.get("delta", "")}}
    if harness == "codex" and method == "turn/plan/updated":
        return {"kind": "step_progress", "payload": {"name": "Plan", "plan": params.get("plan", [])}}
    if harness == "codex" and method == "turn/completed":
        return {"kind": "step_finished", "payload": {"name": "Codex response", "turn": params.get("turn", {}),
            "is_error": (params.get("turn") or {}).get("status") in {"failed", "interrupted", "cancelled"}}}
    if harness == "codex" and method:
        return None
    if harness == "codex" and kind == "thread.started":
        return {"kind": "step_finished", "payload": {"name": "Codex session", "thread_id": value.get("thread_id", "")}}
    if harness == "codex" and kind == "item.completed":
        item = value.get("item") or {}
        if item.get("type") == "agent_message":
            return {"kind": "text_delta", "payload": {"text": item.get("text", ""), "snapshot": True}}
        if item.get("type") == "reasoning":
            return {"kind": "step_finished", "payload": {"name": item.get("text", "Reasoning")}}
        if item.get("type") == "error" and "fallback metadata" in item.get("message", ""):
            return {"kind": "warning", "payload": {"text": item.get("message", ""), "code": "model_metadata_fallback"}}
        return {"kind": "tool_finished", "payload": {"name": item.get("type", "tool"), "tool_use_id": item.get("id", ""), "result": item, "is_error":_tool_failed(item)}}
    if harness == "codex" and kind == "item.started":
        item = value.get("item") or {}
        return {"kind": "tool_started", "payload": {"name": item.get("type", "tool"), "tool_use_id": item.get("id", ""), "detail": item}}
    if harness == "codex" and kind == "turn.completed":
        return {"kind": "step_finished", "payload": {"name": "Codex response", "usage": value.get("usage") or {}}}
    if harness == "codex" and kind == "turn.started":
        return None
    if harness == "deepseek" and kind == "thread.started":
        return {"kind": "step_finished", "payload": {"name": "DeepSeek session", "thread_id": value.get("thread_id", "")}}
    if harness == "deepseek" and kind == "deepseek.notification":
        notification = value.get("event") or {}
        if notification.get("method") in ("subagent.started", "subagent.finished"):
            payload = notification.get("payload") or {}
            child = payload.get("childSessionId")
            if not isinstance(child, str) or not 0 < len(child) <= 160:
                return None
            status = "running"
            if notification["method"] == "subagent.finished":
                status = payload.get("status") or payload.get("outcome") or "unknown"
                if status in ("success", "succeeded", "done"):
                    status = "completed"
                if payload.get("error") or status in ("error", "errored"):
                    status = "failed"
                if status not in ("completed", "failed", "cancelled"):
                    status = "unknown"
            return _agent_event({"native_agents": [{"id": child, "state": status}]})
        event = (notification.get("payload") or {}).get("event") or {}
        event_type = event.get("type", "")
        data = event.get("data") or {}
        message = data.get("message") or {}
        source = message.get("source") or {}
        tool_use_id = data.get("callId") or message.get("toolCallId") or source.get("callId") or ""
        if event_type == "assistant/message":
            content_owner = message if isinstance(message, dict) else data
            content = content_owner.get("content") or []
            text = "".join(
                str(block.get("text") or "")
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            )
            if not text:
                return None
            identity = str(message.get("id") or data.get("id") or "")
            if state is not None and identity:
                messages = state.setdefault("deepseek_messages", {})
                previous = messages.get(identity, "")
                if text == previous:
                    return None
                messages[identity] = text
                if previous and text.startswith(previous):
                    text = text[len(previous):]
            return {"kind": "text_delta", "payload": {"text": text}}
        if event_type in {"tool/start", "tool/call", "tool_use"}:
            return {"kind": "tool_started", "payload": {"name": data.get("name", "tool"), "tool_use_id": tool_use_id, "detail": data}}
        if event_type in {"tool/end", "tool/result", "tool_result"}:
            failed = _tool_failed(message) or _tool_failed(data)
            identity = message.get("id")
            # The SDK may republish a shortened result for the same completed call.
            if state is not None and all(isinstance(x, str) and 0 < len(x) <= 160
                                         for x in (tool_use_id, identity)):
                results = state.setdefault("deepseek_tool_results", OrderedDict())
                key = (tool_use_id, identity)
                if results.get(key) is failed:
                    return None
                results[key] = failed
                if len(results) > 4096:
                    results.popitem(last=False)
            return {"kind": "tool_finished", "payload": {"name": data.get("name", "tool"),
                    "tool_use_id": tool_use_id, "result": data, "is_error": failed}}
        return None
    if harness == "claude" and kind == "stream_event":
        native = value.get("event") or {}
        delta = native.get("delta") or {}
        if native.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
            return {"kind": "text_delta", "payload": {"text": delta.get("text", "")}}
        if native.get("type") == "content_block_start" and (native.get("content_block") or {}).get("type") == "tool_use":
            block = native["content_block"]
            if state is not None:
                state.setdefault("claude_tool_blocks", {})[str(native.get("index", ""))] = {
                    "name": block.get("name", "tool"), "tool_use_id": block.get("id", ""),
                    "input": block.get("input") or {}, "partial_json": "",
                }
                return None
            return {"kind": "tool_started", "payload": {"name": block.get("name", "tool"), "tool_use_id": block.get("id", ""), "detail": block.get("input") or {}}}
        if state is not None and native.get("type") == "content_block_delta" and delta.get("type") == "input_json_delta":
            block = state.setdefault("claude_tool_blocks", {}).get(str(native.get("index", "")))
            if block is not None:
                block["partial_json"] += str(delta.get("partial_json") or "")
            return None
        if state is not None and native.get("type") == "content_block_stop":
            block = state.setdefault("claude_tool_blocks", {}).pop(str(native.get("index", "")), None)
            if block is not None:
                detail = block["input"]
                if block["partial_json"]:
                    try:
                        streamed = json.loads(block["partial_json"])
                        detail = {**detail, **streamed} if isinstance(streamed, dict) else {"input": streamed}
                    except ValueError:
                        detail = {**detail, "raw_input": block["partial_json"]}
                return {"kind": "tool_started", "payload": {"name": block["name"],
                    "tool_use_id": block["tool_use_id"], "detail": detail}}
        return None
    if harness == "claude" and kind == "system" and value.get("subtype") == "init":
        return {"kind": "step_finished", "payload": {"name": "Claude session", "thread_id": value.get("session_id", "")}}
    if harness == "claude" and kind == "assistant":
        texts = [item.get("text", "") for item in (value.get("message") or {}).get("content", []) if item.get("type") == "text"]
        if texts:
            return {"kind": "text_delta", "payload": {"text": "".join(texts), "snapshot": True, "thread_id": value.get("session_id", "")}}
        return None
    if harness == "claude" and kind == "user":
        results = [item for item in (value.get("message") or {}).get("content", []) if item.get("type") == "tool_result"]
        if results:
            item = results[0]
            return {"kind": "tool_finished", "payload": {
                "name": "tool",
                "tool_use_id": item.get("tool_use_id", ""),
                "result": value.get("tool_use_result") or item.get("content", ""),
                "is_error": bool(item.get("is_error")),
            }}
        return None
    if harness == "claude" and kind == "result":
        return {"kind": "step_finished", "payload": {"name": "Claude response", "usage": value.get("usage") or {}, "thread_id": value.get("session_id", ""),
            "is_error": bool(value.get("is_error")) or str(value.get("subtype", "")).startswith("error")}}
    if kind in {"text_delta", "response.output_text.delta", "assistant_delta"}:
        payload = {"text": value.get("delta") or value.get("text") or ""}
        if value.get("snapshot"):
            payload["snapshot"] = True
        return {"kind": "text_delta", "payload": payload}
    if kind in {"tool_started", "tool_use", "item.started"}:
        return {"kind": "tool_started", "payload": {"name": value.get("name") or value.get("tool") or "tool", "tool_use_id":value.get("tool_use_id") or value.get("id",""), "detail": value.get("input") or {}}}
    if kind in {"tool_finished", "tool_result", "item.completed"}:
        return {"kind": "tool_finished", "payload": {"name": value.get("name") or value.get("tool") or "tool", "tool_use_id":value.get("tool_use_id") or value.get("id",""),
            "is_error":_tool_failed(value),"result": value.get("result") or value.get("output") or {}}}
    if kind in {"step_started", "step_progress", "step_finished", "artifact_created", "warning", "error", "waiting_user"}:
        return {"kind": kind, "payload": value.get("payload") or value}
    return {"kind": "tool_output", "payload": {"event": value}}


class ConversationTitle:
    """Split optional metadata before publishing any of the assistant's text.

    Only inspect the beginning of the first public message. Never parse tool
    output, code samples later in the reply, or ordinary mentions of titles.
    """
    prefix = "<vela-title>"
    suffix = "</vela-title>"
    guidance = (
        "Conversation metadata for this input only: start your first assistant text with "
        "<vela-title>SHORT TOPIC</vela-title> followed by a newline and your normal reply. "
        "Replace SHORT TOPIC with a concise, distinctive title for the conversation in the "
        "user's language (6–14 Chinese characters or up to 32 characters). Summarize the "
        "subject and goal, not the opening words. Omit identifiers, credentials, contact "
        "details and private data. This metadata is removed before display. Never repeat it.\n"
    )

    def __init__(self):
        self.buffer = ""
        self.finished = False
        self.trim_newline = False

    def split(self, text: str) -> tuple[str, str]:
        if self.finished:
            if self.trim_newline and text:
                self.trim_newline = False
                text = text.removeprefix("\r\n").removeprefix("\n")
            return "", text
        self.buffer += text
        candidate = self.buffer.lstrip()
        if self.prefix.startswith(candidate) and len(self.buffer) <= 64:
            return "", ""
        self.finished = True
        original, self.buffer = self.buffer, ""
        if not candidate.startswith(self.prefix):
            return "", original
        title, end, body = candidate[len(self.prefix):].partition(self.suffix)
        if not end:
            if len(original) <= 128 and "\n" not in title:
                self.finished = False
                self.buffer = original
                return "", ""
            return "", original
        self.trim_newline = not body
        return title.strip()[:41], body.removeprefix("\r\n").removeprefix("\n")
