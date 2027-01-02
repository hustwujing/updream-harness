"""Bounded CLI failures. A transport failure never authorizes a second write."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from urllib.error import HTTPError, URLError

import httpx

from sandbox_harness.common.contracts.tool_registry import COMMANDS, READS, ERRORS, REFERENCE_FAILURES


_LIMIT = 8192
_CODE = re.compile(r"[a-z][a-z0-9_]{0,79}")
_write = ContextVar("tool_write", default=False)


_active=ContextVar("active_cli",default="")
_command=ContextVar("cli_command",default="")


def preflight(args):
    tool=_active.get()
    command=({"progress":"publish","review":"submit"}.get(tool)
             or getattr(args,"command",None) or getattr(args,"decision",None) or getattr(args,"kind",None))
    if not tool:
        return
    if command not in COMMANDS[tool]:
        raise ToolFailure("tool_input_invalid",phase="input_validation")
    _command.set(command)
    def require(condition,field):
        if not condition:
            raise ToolFailure("tool_input_invalid",phase="input_validation",
                              guidance="Check "+field+" with --help before submitting.")
    for key in ("job_id","draft_id","group_id","artifact_id","skill_id"):
        value=getattr(args,key,None)
        if value is not None:
            require(re.fullmatch(r"[A-Za-z0-9_-]{1,160}",value),key)
    if getattr(args,"idempotency_key",""):
        require(8<=len(args.idempotency_key)<=160,"idempotency-key")
    if tool in ("background","preview"):
        timeout=getattr(args,"timeout",None)
        if timeout is not None:
            require(math.isfinite(timeout) and (timeout>0 if command=="wait" else .1<=timeout<=86400),"timeout")
        grace=getattr(args,"terminate_grace",None)
        if grace is not None:require(.01<=grace<=10,"terminate-grace")
        if command=="start":require(0<len(args.name.strip())<=120 and len(args.argv)<=257,"name or argv")
    if tool=="progress":
        require(re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}",args.code),"code")
        require(0<len(args.title.strip())<=120 and len(args.detail)<=500 and
                not re.search(r"[\x00-\x1f\x7f]",args.title+args.detail),"title or detail")
    if tool=="task":
        for key in ("reason","summary","next_step"):
            if hasattr(args,key):require(0<len(getattr(args,key).strip())<=1000,key)
        for key in ("deliverable","validation"):
            require(len(getattr(args,key,[]))<=64,key)
    if tool=="interact":
        require(0<len(args.prompt.strip())<=4000 and len(args.question)<=20 and len(args.option)<=50,"prompt, questions or options")
    if tool=="file":
        if hasattr(args,"name"):
            require(0<len(args.name.strip())<=1000 and not Path(args.name).is_absolute()
                    and ".." not in Path(args.name).parts,"name")
        if command=="deliver":require(Path(args.source).is_absolute() and len(args.source)<=2000,"source")
    if tool=="artifact" and command=="emit":
        require(args.generation>=1 and args.position>=0,"generation or position")
        require(re.fullmatch(r"[a-z][a-z0-9_-]*",args.role) and 0<len(args.item_key)<=160,"role or item-key")


class Parser(argparse.ArgumentParser):
    """Usage failures keep exit 2. Never include the original command line."""
    def parse_args(self,*args,**kwargs):
        value=super().parse_args(*args,**kwargs)
        preflight(value)
        return value

    def error(self,message):
        hint="Check the command arguments with --help."
        if message.startswith(("invalid media draft: ","invalid media parameters: ","request_invalid: check ",
                               "the following arguments are required: ","--timeout must ","--port must ",
                               "--ready-timeout must ","start requires an argv","site source must ",
                               "site name must ","--question must ")):
            hint=message[:360]
        self.exit(2,json.dumps({"error_code":"tool_input_invalid","phase":"input_validation",
            "retryable":False,"side_effect_state":"none","action":hint},ensure_ascii=False)+"\n")


def valid_request_id(value):
    return isinstance(value,str) and bool(re.fullmatch(r"[a-f0-9]{32}",value))


def is_write():
    return _write.get()


_GUIDANCE={
    **{code: action for code, (_, _, action) in REFERENCE_FAILURES.items()},
    "media_reference_video_duration_exceeded": "Shorten the selected input video or combined references to the reported duration limit.",
    "tool_timeout":"The response timed out. Check whether the original request completed.",
    "tool_connection_failed":"The connection was interrupted. Check the original operation and route.",
    "tool_service_unavailable":"The service is unavailable. Check readiness and existing task state.",
    "tool_rate_limited":"Respect the service cooldown. Do not switch credentials or create duplicate work.",
    "tool_request_failed":"Check request fields and the original task status before continuing.",
    "tool_unknown_failure":"Use the request ID to investigate. Do not assume the operation failed safely.",
    "tool_local_io_failed":"Check the local path, file type and workspace permissions.",
    "background_request_failed":"Inspect the original background Job before scheduling anything else.",
    "background_runtime_unavailable":"Check whether the original runtime is available. Preserve completed outputs.",
    "file_source_absolute_required":"Use the absolute path of the authorized source returned by the file tool.",
    "file_io_failed":"Verify source and destination in the granted workspace. Keep the original until verified.",
    "projectfs_not_configured":"Use the current materialized project files. Do not attempt to mount storage.",
    "tool_not_found":"Check the exact ID and current scope before looking up the existing resource.",
    "file_permission_denied":"Use the granted workspace or request access. Never change protections.",
    "file_source_changed":"Inspect the current source and verify its version before another delivery.",
    "file_path_invalid":"Check the allowed root, filename and role. Do not bypass path checks.",
    "file_link_not_allowed":"Select the authorized regular file, not a link.",
    "file_source_not_regular":"Choose a single regular file inside the authorized workspace.",
    "artifact_stage_failed":"Check collection status and the saved candidate before rebuilding anything.",
    "projectfs_cache_capacity_exceeded":"Report the cache capacity limit. Do not delete managed sources.",
    "projectfs_access_denied":"Check the frozen file grant. Do not bypass the read-only mount.",
    "projectfs_checkout_invalid":"Check the exact frozen source path and use an editable checkout.",
    "projectfs_publish_invalid":"Verify the existing checkout and its source before publishing.",
    "media_batch_sealed":"Inspect the sealed batch and await its continuation. Do not commit again.",
    "media_batch_empty":"Check the draft list and current Turn before attempting a commit.",
    "media_output_unavailable":"Check the same Job and its terminal state. Do not regenerate.",
    "media_batch_identity_conflict":"Check the existing batch identity. Do not create a replacement.",
    "site_draft_idempotency_conflict":"Compare the existing draft and input. Never rotate keys to bypass a conflict.",
    "media_draft_idempotency_conflict":"Check the original draft. Do not resubmit under another key.",
    "provider_preflight_invalid_reference_bindings_mismatch":"Match each reference ID, role and usage to the frozen catalog.",
    "job_adapter_must_match_descriptor_id":"Use the exact adapter from the selected catalog descriptor.",
    "background_wait_incomplete":"Observation ended. Check the original Job without starting it again.",
    "background_job_not_found":"Verify this sandbox and the original background Job ID.",
    "preview_not_externally_bound":"Use sandbox-preview with a declared public listener and check readiness.",
    "preview_readiness_failed":"Check the declared port and HTTP response before another preview.",
    "user_skill_script_timeout":"Inspect partial output and the original run before any further action.",
    "user_skill_not_found":"Check the exact owner Skill slug or frozen version.",
    "user_skill_not_available":"Check the activated private version for this Turn. Do not install a replacement.",
    "task_decision_reason_required":"Provide the missing reason for the requested task decision.",

    "tool_receipt_invalid":"Verify the original operation and its identity. Do not repeat a write.",
    "media_batch_delivery_pending":"Check the current batch. Do not create another draft or commit again.",
    "media_draft_delivery_pending":"Check the current draft before continuing. Do not submit another generation.",
    "site_draft_delivery_pending":"Wait for the original publication draft. Do not create a second deployment.",
    "idempotency_conflict":"Compare the original request with the current input. Do not switch keys to bypass a conflict.",
    "job_incompatible_runtime_requirements":"Check the current profile and split incompatible independent tasks.",
    "job_child_network_denied":"Use approved inputs from the parent instead of repeating a blocked network request.",
    "projectfs_file_not_found":"Check the frozen project manifest and exact path for this Turn.",
    "tool_state_conflict":"Check the latest state and version before deciding the next step.",
    "tool_input_invalid":"Correct the indicated fields before submitting.",
    "tool_access_denied":"Check the active Turn capability. Do not request secrets.",
    "file_source_missing":"Check the source path and verify that the file still exists.",
    "file_source_outside_workspace":"Use a controlled work or temporary source.",
    "file_cleanup_source_invalid":"Use a source under project/work or omit cleanup.",
    "file_storage_full":"Free space in disposable storage and check the original file.",
    "public_activity_limit_exceeded":"Stop publishing more activity in this execution.",
    "task_decision_conflict":"A different decision was recorded. Do not replace it.",
    "artifact_size_mismatch":"Fetch the original artifact again. Do not regenerate it.",
    "artifact_digest_mismatch":"Keep the previous file. Fetch the original artifact again.",
    "native_access_denied":"Check permissions or upload the source.",
    "native_path_missing":"Check paths and previous outputs.",
    "native_dependency_missing":"Check available commands and dependencies.",
    "native_timeout":"Check existing results and reduce scope.",
    "native_render_failed":"Check codec and filter settings.",
    "native_assertion_failed":"Check intermediate results.",
    "media_reference_video_dimensions_invalid": "Check the reference video against the model's dimension limits. Correct the input before retrying. Changing output resolution does not change the input.",
    "request_invalid":"Check required fields, types and the current schema.",
}


class ToolFailure(Exception):
    def __init__(self, code, *, phase="execution", unknown=False, status=0,
                 request_id="", retryable=False, guidance=""):
        self.receipt = {
            "code": code, "phase": phase, "retryable": bool(retryable and not unknown),
            "side_effect_state": "unknown" if unknown else "none",
            "action": ((_GUIDANCE.get(code,"") + " Check the original operation first. Do not resubmit automatically.").strip()
                       if unknown else guidance or (
                           _GUIDANCE.get(code,"Check the original task state.") +
                           (" Retry only the same read after a delay." if retryable else ""))),
        }
        if status:
            self.receipt["http_status"] = status
        if valid_request_id(request_id):
            self.receipt["request_id"] = request_id
        super().__init__(code)


def reference_failure(tool, code, *, unknown=False, status=0, request_id=""):
    """Format only catalogued diagnostics. Never quote an exception or an HTTP body."""
    if not isinstance(code, str) or code not in REFERENCE_FAILURES:
        code = "reference_media_unavailable"
    phase, message, action = REFERENCE_FAILURES[code]
    if unknown:
        phase = "submission"
        action = "确认单可能已创建，请先核对原请求和任务记录，不要换标识重复提交。"
    error = ToolFailure(code, phase=phase, status=status, request_id=request_id, unknown=unknown)
    return {**error.receipt, "error_code": code, "tool": tool, "message": message, "action": action}


def writing(value=None):
    if value is None:
        value=f"{_active.get()}.{_command.get()}" not in READS
    _write.set(value)


def _dimension_receipt(detail):
    # Only numeric observations may be copied from the gateway into a tool error.
    fields = ("video_index", "width", "height", "min_side", "max_side", "min_pixels", "max_pixels")
    if not all(type(detail.get(k)) is int and 0 < detail[k] <= 2**31 - 1 for k in fields):
        return None
    ratios = ("min_ratio", "max_ratio")
    if not all(type(detail.get(k)) in (int, float) and 0 < detail[k] <= 1000 for k in ratios):
        return None
    return {k: detail[k] for k in fields + ratios}


def reject(status, headers, raw):
    reference = None
    code = ""
    unknown_effect = retry_denied = False
    try:
        value = json.loads(raw[:_LIMIT])
        detail = value.get("detail", value) if isinstance(value, dict) else None
        # An external envelope can restrict recovery, never authorize another write.
        for envelope in (value,detail):
            if isinstance(envelope,dict):
                unknown_effect |= envelope.get("side_effect_state") == "unknown"
                retry_denied |= envelope.get("retryable") is False
        if isinstance(detail, dict):
            if status == 422 and detail.get("code") == "media_reference_video_dimensions_invalid":
                reference = _dimension_receipt(detail)
            if status == 422 and detail.get("code") == "media_reference_video_duration_exceeded":
                seconds, limit = detail.get("actual_seconds"), detail.get("max_seconds")
                if (detail.get("scope") in ("single", "total")
                        and type(seconds) in (float, int) and type(limit) in (float, int)
                        and 0 < limit <= seconds < 2**31):
                    reference = dict(scope=detail["scope"], actual_seconds=seconds, max_seconds=limit)
            detail = detail.get("code") or detail.get("error_code")
        if isinstance(detail, str) and _CODE.fullmatch(detail):
            code = detail
    except (ValueError, TypeError, RecursionError):
        pass
    transient = status in (408, 429) or status >= 500
    fallback = {401:"tool_access_denied",403:"tool_access_denied",404:"tool_not_found",
                409:"tool_state_conflict",422:"request_invalid",429:"tool_rate_limited"}
    uncertain=code.endswith(("_unknown","_pending","_unconfirmed"))
    code = code or fallback.get(status,"tool_service_unavailable" if transient else "tool_request_failed")
    if code not in ERRORS:
        code="tool_unknown_failure"
    failure = ToolFailure(code, phase="submission" if _write.get() else "status",
        status=status, request_id=headers.get("x-request-id","") if headers else "",
        unknown=_write.get() and (transient or uncertain or unknown_effect),
        retryable=transient and not _write.get() and not (retry_denied or unknown_effect or uncertain)
            and code in {"tool_timeout","tool_connection_failed","tool_service_unavailable","tool_rate_limited"})

    if reference and not unknown_effect:
        failure.receipt["reference"] = reference
    raise failure


def invalid_receipt(headers=None):
    raise ToolFailure("tool_receipt_invalid", phase="validation", unknown=_write.get(),
                      request_id=(headers or {}).get("x-request-id",""))


def decode(raw, *, headers=None, allow_list=False, allow_null=False):
    try:
        value=json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        invalid_receipt(headers)
    if allow_null and value is None:
        return value
    if allow_list and isinstance(value,list):
        return value
    if (not isinstance(value,dict) or not value or
            any(value[key] is not True for key in ("ok","success") if key in value)):
        invalid_receipt(headers)
    return value


def receipt(raw, *, headers=None, operation=None):
    value=decode(raw,headers=headers)
    tool,command=operation or (_active.get(),_command.get())
    fields=COMMANDS[tool][command].split()
    for key in fields:
        item=value.get(key)
        if key in {"skills","items","models","capabilities","jobs"}:
            valid=isinstance(item,list) and all(isinstance(row,dict) for row in item)
        elif key in {"accepted","requires_confirmation"}:valid=item is True
        elif key in {"replayed","cleanup_source","staged"}:valid=type(item) is bool
        elif key in {"size","draft_count","generation"}:valid=type(item) is int and item>=0
        elif key=="sha256":valid=isinstance(item,str) and re.fullmatch("[a-f0-9]{64}",item)
        elif key=="interaction_id" and value.get("blocked") is True:valid=item==""
        elif key=="group":valid=isinstance(item,dict) and bool(item.get("id"))
        else:valid=isinstance(item,str) and bool(item.strip())
        if not valid:invalid_receipt(headers)
    return value


def checked(response, **kwargs):
    headers=getattr(response,"headers",{})
    if not response.is_success:
        reject(response.status_code,headers,response.text)
    return decode(response.text,headers=headers,**kwargs)


def prepared_group(value):
    mode=value.get("mode")
    member=value.get("draft" if mode=="draft" else "group")
    return mode in ("draft","committed") and isinstance(member,dict) and bool(member.get("id"))


def checked_output(response, *, validate=None, **kwargs):
    if not response.is_success:
        reject(response.status_code,getattr(response,"headers",{}),response.text)
    value=receipt(response.text,headers=getattr(response,"headers",{}))
    if validate and not validate(value):
        invalid_receipt(getattr(response,"headers",{}))
    print(response.text)
    return 0


def guarded(tool):
    def decorate(fn):
        @wraps(fn)
        def run(*args,**kwargs):
            active=_active.set(tool)
            command=_command.set("")
            token=_write.set(False)
            try:
                try:
                    return fn(*args,**kwargs)
                except HTTPError as exc:
                    reject(exc.code,exc.headers,exc.read(_LIMIT))
                except (TimeoutError,httpx.TimeoutException):
                    raise ToolFailure("tool_timeout",unknown=_write.get(),retryable=not _write.get())
                except (URLError,httpx.HTTPError,ConnectionError):
                    raise ToolFailure("tool_connection_failed",unknown=_write.get(),retryable=not _write.get())
                except OSError:
                    raise ToolFailure("tool_local_io_failed",phase="collection",unknown=_write.get(),
                                      guidance="Check the file path, permissions and available space.")
                except (ValueError,UnicodeError):
                    raise ToolFailure("tool_input_invalid",phase="input_validation",
                                      guidance="Check JSON syntax, required fields and types.")
            except ToolFailure as exc:
                print(json.dumps({"error_code":exc.receipt["code"],"tool":tool,
                                  **exc.receipt},ensure_ascii=False),file=sys.stderr)
                if tool in {"background","interact","preview"}:
                    raise SystemExit(1) from None
                return 1
            finally:
                _write.reset(token)
                _command.reset(command)
                _active.reset(active)
        return run
    return decorate


def download(url,headers,output:Path,*,timeout:int):
    """Stage in the destination directory and publish only a verified file."""
    temporary=None
    try:
        with httpx.stream("GET",url,headers=headers,timeout=timeout) as response:
            if not response.is_success:
                raw=bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk[:_LIMIT-len(raw)])
                    if len(raw)>=_LIMIT:
                        break
                reject(response.status_code,response.headers,raw)
            length=response.headers.get("content-length","")
            digest=response.headers.get("x-updream-artifact-sha256","")
            if not re.fullmatch(r"[0-9]{1,19}",length) or not re.fullmatch(r"[a-f0-9]{64}",digest):
                invalid_receipt(response.headers)
            expected=int(length)
            hasher=hashlib.sha256()
            size=0
            with tempfile.NamedTemporaryFile(dir=output.parent,prefix="."+output.name+".",
                                             suffix=".partial",delete=False) as stream:
                temporary=Path(stream.name)
                for chunk in response.iter_bytes():
                    size+=len(chunk)
                    if size>expected:
                        raise ToolFailure("artifact_size_mismatch",phase="validation")
                    hasher.update(chunk)
                    stream.write(chunk)
                if size!=expected:
                    raise ToolFailure("artifact_size_mismatch",phase="validation")
                if hasher.hexdigest()!=digest:
                    raise ToolFailure("artifact_digest_mismatch",phase="validation")
                stream.flush()
                os.fsync(stream.fileno())
        os.replace(temporary,output)
        return size,digest
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
