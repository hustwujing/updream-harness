"""Public failure projections that never contain internal diagnostic text."""
from __future__ import annotations

import json
import re

from .errors import ERROR_PHASES, SIDE_EFFECT_STATES, error_reference, public_failure
from .job_errors import normalize_job_error


_INTERNAL_ERROR_FIELDS = frozenset({
    "error_detail", "exception", "exception_type", "raw_error", "stacktrace",
    "authorization", "api_key", "access_token", "refresh_token", "password", "cookie", "secret",
    "upstream_body", "provider_response", "provider_error", "error_reason",
})

_EXTERNAL_ERROR_SCHEMA="external_error.v1"
_PROVIDER_CODE=re.compile(r"[A-Za-z0-9_.-]{1,100}")
_REQUEST_ID=re.compile(r"(?i)(?:request|trace|correlation)[ _-]*id\s*[:=]\s*[A-Za-z0-9_.:-]+")
_URL=re.compile(r"(?i)https?://\S+")
_CREDENTIAL=re.compile(
    r"""(?ix)\bbearer\s+\S+|\bsk-[\w-]{12,}|(?:^|[\s"'=(])(?:/[^/\s]|[a-z]:[\\/])|
    (?:authorization|bearer|api[ _-]*key|access[ _-]*key|cookie|password|secret|token|prompt)["']?\s*[:=]""")


def _sanitize_external_reason(value:object)->str:
    if not isinstance(value, str):return ""
    text=" ".join(value.replace("\x00","").split())
    boundaries=[match.start() for pattern in (_REQUEST_ID,_URL,_CREDENTIAL)
        if (match:=pattern.search(text))]
    if boundaries:text=text[:min(boundaries)]
    text=re.sub(r"(?i)(prompt\s*[:=]\s*)\S.*",r"\1<redacted>",text)
    text=text.rstrip(" ;,.:-")
    encoded=text.encode()[:500]
    return encoded.decode(errors="ignore").rstrip(" ;,.:-")


def external_error_detail(provider_code:object,provider_reason:object)->str:
    """Create the only diagnostic envelope eligible for public projection."""
    code=str(provider_code or "").strip()
    if not _PROVIDER_CODE.fullmatch(code):code="unreported"
    reason=_sanitize_external_reason(provider_reason)
    return json.dumps({"schema":_EXTERNAL_ERROR_SCHEMA,"provider_code":code,
        "reason":reason},ensure_ascii=False,sort_keys=True,separators=(",",":"))


def public_error_reason(detail:object)->str:
    try:value=json.loads(str(detail or ""))
    except (TypeError,ValueError):return ""
    if (not isinstance(value,dict) or value.get("schema")!=_EXTERNAL_ERROR_SCHEMA
            or not _PROVIDER_CODE.fullmatch(str(value.get("provider_code") or ""))):
        return ""
    reason=value.get("reason")
    if not isinstance(reason,str) or reason!=_sanitize_external_reason(reason):return ""
    return reason


def _strip_diagnostics(value):
    if isinstance(value, dict):
        return {k:_strip_diagnostics(v) for k,v in value.items()
                if str(k).lower() not in _INTERNAL_ERROR_FIELDS}
    if isinstance(value, (list, tuple)):
        return [_strip_diagnostics(item) for item in value]
    return value


def public_job_result(value: dict | None, *, identity: str, origin: str) -> dict:
    source = dict(value or {})
    safe = _strip_diagnostics(source)
    code = str(source.get("error_code") or "")
    if not code:
        return safe
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,79}", code):
        source = {"error_code":"worker_internal_error"}
        code = source["error_code"]
    for key, allowed in (("failed_phase", ERROR_PHASES), ("side_effect_state", SIDE_EFFECT_STATES)):
        if str(source.get(key)) not in allowed:
            source.pop(key, None)
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", str(source.get("retry_class"))):
        source.pop("retry_class", None)
    normalized = normalize_job_error(source)
    safe.update({key: normalized[key] for key in (
        "error_code", "error_message", "error_guidance", "failed_phase",
        "retryable", "retry_class", "side_effect_state",
    )})
    reason=public_error_reason(source.get("error_detail"))
    if reason:safe["error_reason"]=reason
    safe["troubleshooting_id"] = error_reference("job-worker" if origin == "job" else origin, identity, code)
    return safe


_SITE_BUNDLE_ERRORS = frozenset({
    "invalid_site_path", "invalid_site_slug", "site_archive_duplicate_path",
    "site_archive_invalid", "site_archive_member_overflow", "site_archive_size_invalid",
    "site_archive_special_file", "site_archive_truncated", "site_bundle_identity_mismatch",
    "site_bundle_manifest_mismatch", "site_file_count_invalid", "site_file_identity_mismatch",
    "site_file_size_invalid", "site_index_invalid", "site_index_missing",
    "site_job_contract_invalid", "site_job_generation_required", "site_source_empty",
    "site_source_not_directory", "site_source_special_file", "site_source_symlink",
    "site_staged_files_mismatch", "site_total_size_invalid",
})


def site_bundle_error_code(value: str) -> str:
    return value if value in _SITE_BUNDLE_ERRORS else "site_archive_invalid"


def public_site_error_code(value: str) -> str:
    if not value or value in {"site_draft_missing", "site_staging_unwritable", "site_dependency_unavailable"}:
        return value or ""
    return site_bundle_error_code(value)


def public_media_failure(row):
    """Project the same receipt for details, graph and direct continuation."""
    if not row or not row.error_code:
        return {}
    error = public_job_result({"error_code":row.error_code, "error_detail":row.error_detail},
        identity=row.id, origin="media-worker")
    if row.provider_job_id and error["side_effect_state"] in {"none","possible"}:
        error["side_effect_state"] = "accepted"
    return error


def public_turn_failure(*, code: str, detail: str, turn_id: str) -> dict:
    if not code:
        return {"error_code": "", "error_message": "", "error_action": "",
            "troubleshooting_id": ""}
    public_code, message = public_failure(code, "")
    action = ({
        "sandbox_workspace_restore_unavailable": (
            "请稍后重新发送本轮消息；系统会从上一个已保存的工作区继续。"),
        "sandbox_allocation_timeout": "系统会在后台处理待确认的沙箱资源。",
        "runtime_transport_interrupted": "请先刷新查看执行记录和已保存的成果，避免重复提交。",
        "interaction_unanswered": "请在当前会话中直接回复你的选择，或请助手重新提问。",
        "sandbox_allocation_reconciliation_timeout": (
            "系统仍在核对原沙箱创建结果。请新建会话继续，当前会话需等待资源核对完成后再重试。"),
        "sandbox_cleanup_pending": "你可以新建会话立即继续，或等待环境释放后在当前会话重试。",
        "checkpoint_restore_failed": "请提供查询编号联系管理员，不要删除已有工作区数据。",
        "checkpoint_version_rolled_back": "系统已回退到上一验证版本，请发送“继续”重试。",
        "attachment_transfer_failed": "请在当前会话重新发送消息并附上原文件；本轮未启动 Agent，不会重复 Provider 操作。",
    }.get(public_code) or "请按提示处理；若问题持续，请提供查询编号联系管理员。")
    return {
        "error_code": public_code,
        "error_message": message,
        "error_action": action,
        "troubleshooting_id": error_reference("broker", turn_id, public_code),
    }
