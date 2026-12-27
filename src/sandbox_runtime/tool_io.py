"""Bounded CLI failures. A transport failure never authorizes a second write."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from urllib.error import HTTPError, URLError

import httpx


_LIMIT = 8192
_CODE = re.compile(r"[a-z][a-z0-9_]{0,79}")
_write = ContextVar("tool_write", default=False)


class Parser(argparse.ArgumentParser):
    """Usage failures keep exit 2. Never include the original command line."""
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
    "tool_input_invalid":"Correct the indicated fields before submitting.",
    "tool_access_denied":"Check the active Turn capability. Do not request secrets.",
    "tool_state_conflict":"Refresh the original request and inspect its current version.",
    "file_source_missing":"Check the source path and verify that the file still exists.",
    "file_source_outside_workspace":"Use a controlled work or temporary source.",
    "file_cleanup_source_invalid":"Use a source under project/work or omit cleanup.",
    "file_storage_full":"Free space in disposable storage and check the original file.",
    "public_activity_limit_exceeded":"Stop publishing more activity in this execution.",
    "task_decision_conflict":"A different decision was recorded. Do not replace it.",
    "artifact_size_mismatch":"Fetch the original artifact again. Do not regenerate it.",
    "artifact_digest_mismatch":"Keep the previous file. Fetch the original artifact again.",
    "request_invalid":"Check required fields, types and the current schema.",
}


class ToolFailure(Exception):
    def __init__(self, code, *, phase="execution", unknown=False, status=0,
                 request_id="", retryable=False, guidance=""):
        self.receipt = {
            "code": code, "phase": phase, "retryable": bool(retryable and not unknown),
            "side_effect_state": "unknown" if unknown else "none",
            "action": ("Check the original operation first. Do not resubmit automatically."
                       if unknown else guidance or _GUIDANCE.get(code) or ("Retry the same read after a delay." if retryable
                       else "Check the request and the original task state before continuing.")),
        }
        if status:
            self.receipt["http_status"] = status
        if valid_request_id(request_id):
            self.receipt["request_id"] = request_id
        super().__init__(code)


def writing(value=True):
    _write.set(value)


def reject(status, headers, raw):
    code = ""
    try:
        value = json.loads(raw[:_LIMIT])
        detail = value.get("detail", value) if isinstance(value, dict) else None
        if isinstance(detail, dict):
            detail = detail.get("code") or detail.get("error_code")
        if isinstance(detail, str) and _CODE.fullmatch(detail):
            code = detail
    except (ValueError, TypeError, RecursionError):
        pass
    transient = status in (408, 429) or status >= 500
    fallback = {401:"tool_access_denied",403:"tool_access_denied",404:"tool_not_found",
                409:"tool_state_conflict",422:"request_invalid",429:"tool_rate_limited"}
    code = code or fallback.get(status,"tool_service_unavailable" if transient else "tool_request_failed")
    raise ToolFailure(code, phase="submission" if _write.get() else "status",
        status=status, request_id=headers.get("x-request-id","") if headers else "",
        unknown=_write.get() and (transient or code.endswith(("_unknown","_pending","_unconfirmed"))),
        retryable=transient and not _write.get() and code!="public_activity_limit_exceeded")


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
    if not isinstance(value,dict) or not value or value.get("ok") is False:
        invalid_receipt(headers)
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
    value=checked(response,**kwargs)
    if validate and not validate(value):
        invalid_receipt(getattr(response,"headers",{}))
    print(response.text)
    return 0


def guarded(tool):
    def decorate(fn):
        @wraps(fn)
        def run(*args,**kwargs):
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
