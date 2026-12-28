"""Public failure projections that never contain internal diagnostic text."""
from __future__ import annotations

import json
import re

from .errors import TURN_FAILURES, ERROR_PHASES, SIDE_EFFECT_STATES, error_reference, public_failure
from .job_errors import JOB_ERROR_CONTRACTS, normalize_job_error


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


_USER_JOB_ACTIONS = {
    "provider_rate_limited": "请等待原任务更新，不要重复提交。",
    "provider_service_unavailable": "请保留原任务，稍后刷新查看状态，不要重复提交。",
    "provider_poll_deferred": "请稍后刷新查看原任务的处理进度，无需重新提交。",
    "provider_authentication_failed": "请联系管理员检查服务接入配置，无需修改素材或重复提交。",
    "provider_permission_denied": "请改用已开通的服务，或联系管理员开通所需能力。",
    "provider_endpoint_unavailable": "请联系管理员恢复服务。保留原任务，不要反复提交。",
    "provider_input_invalid": "请检查素材格式、参数范围和引用关系，核对尺寸和时长，仅修正失败项。需要重新生成时请先确认费用。",
    "provider_processing_failed": "请先核对原任务的状态和已有成果。需要再次生成时，只选择失败项并重新确认费用。",
    "provider_result_invalid": "请保留原任务并提供排查编号，先核对返回的文件格式和数量，不要重复生成。",
    "provider_balance_insufficient": "请联系管理员核对服务余额。额度恢复后，先核对原任务状态再决定是否重新提交。",
    "provider_submission_outcome_unknown": "请求可能已经生效，请先查看原任务状态，不要重复提交。",
    "provider_result_unresolved": "请保留原任务，稍后刷新查看结果，不要重复提交。",
    "provider_output_unavailable": "已完成生成，请稍后从原任务获取文件，无需重新生成。",
    "provider_cancel_outcome_unknown": "取消结果仍未确认，请先查看原任务状态，不要再次创建任务。",
}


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
    if "retryable" in source and type(source["retryable"]) is not bool:
        source["retryable"]=False
    normalized = normalize_job_error(source)
    safe.update({key: normalized[key] for key in (
        "error_code", "error_message", "error_guidance", "failed_phase",
        "retryable", "retry_class", "side_effect_state",
    )})
    if code in _USER_JOB_ACTIONS:
        safe["error_guidance"] = _USER_JOB_ACTIONS[code]
    if safe["side_effect_state"] == "unknown" and code not in {
            "provider_submission_outcome_unknown", "provider_result_unresolved", "provider_cancel_outcome_unknown"}:
        safe["error_guidance"] = "无法确认操作是否已经生效。请先核对原任务状态，不要重复提交。"
    if (code=="artifact_collection_cardinality_invalid"
            and source.get("prior_tool_error")=="native_access_denied"):
        safe["error_guidance"]+=" 排查线索：此前有工具访问被拒绝，尚未确认与本次失败有关。请核对素材权限或直接上传。"
    # Retry describes the same execution, never permission to create paid work.
    contract=JOB_ERROR_CONTRACTS.get(code)
    if (not contract or not contract.retryable or not safe["retryable"]
            or safe["retry_class"] in {"none","manual"}):
        safe.update(retryable=False,retry_class="none")
    elif safe["side_effect_state"]=="unknown" or contract.retry_class=="reconcile_only":
        safe["retry_class"]="reconcile_only"
    elif safe["side_effect_state"]=="completed":
        safe["retry_class"]="collect_same_execution"
    elif safe["side_effect_state"] in {"accepted","possible"} and code.startswith("provider_"):
        safe["retry_class"]="reconcile_only"
    else:
        safe["retry_class"]=contract.retry_class
    reason=public_error_reason(source.get("error_detail"))
    if reason:safe["error_reason"]=reason
    safe["troubleshooting_id"] = error_reference("job-worker" if origin == "job" else origin, identity, code)
    return safe


def public_job_view(value) -> dict:
    result=value.model_dump(mode="json")
    result["result"]=public_job_result(value.result,identity=value.id,origin="job-worker")
    return result


def public_cleanup(value: dict | None, job_id: str) -> dict | None:
    if value is None:return None
    result={key:item for key,item in value.items() if key!="last_error"}
    if value.get("last_error"):
        result["error_code"]="cleanup_failed"
        result["troubleshooting_id"]=error_reference("job-worker",job_id,"cleanup_failed")
    return result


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
    source={"error_code":row.error_code,"error_detail":row.error_detail}
    contract=JOB_ERROR_CONTRACTS.get(row.error_code)
    status=getattr(row,"status","")
    if status=="unknown":
        source["side_effect_state"]="unknown"
    elif row.provider_job_id and (not contract or contract.side_effect_state in {"none","possible"}):
        source["side_effect_state"]="accepted"
    if status in {"failed","cancelled"}:
        source["retryable"]=False
    error=public_job_result(source,identity=row.id,origin="media-worker")
    if status=="failed" and row.error_code in {"provider_service_unavailable","provider_rate_limited",
                                               "provider_poll_deferred","provider_poll_unavailable"}:
        error["error_guidance"]="本次处理已停止。请先核对原任务和已有成果，提供排查编号联系管理员，不要重复提交。"
    # Retain the code and reference on historical receipts. Only exact,
    # platform-generated markers may refine the public description.
    legacy={
        ("provider_result_invalid","download_primary:invalid_provider_result_url"):"provider_output_url_rejected",
        ("media_reference_unavailable","ark_asset_AccountFlowLimitExceeded"):"media_reference_rate_limited",
    }.get((row.error_code,row.error_detail)) if isinstance(row.error_detail,str) else None
    if legacy and status=="failed":
        cause=JOB_ERROR_CONTRACTS[legacy]
        error.update(error_message=cause.message,error_guidance=cause.guidance,failed_phase=cause.phase)
    return error


def public_turn_failure(*, code: str, detail: str, turn_id: str) -> dict:
    if not code:
        return {"error_code": "", "error_message": "", "error_action": "",
            "troubleshooting_id": ""}
    public_code, message = public_failure(code, "")
    if public_code in TURN_FAILURES:
        phase, message, action = TURN_FAILURES[public_code]
        return {"error_code": public_code, "error_message": message, "error_phase": phase,
                "error_action": action, "troubleshooting_id": error_reference("broker", turn_id, public_code)}
    phase = {
        "sandbox_allocation_timeout":"capacity", "sandbox_allocation_reconciliation_timeout":"reconciliation",
        "infrastructure_capacity_wait":"capacity", "sandbox_provider_unavailable":"capacity",
        "sandbox_workspace_restore_unavailable":"execution", "checkpoint_restore_failed":"validation",
        "checkpoint_version_rolled_back":"reconciliation", "attachment_transfer_failed":"submission",
        "sandbox_cleanup_pending":"cleanup", "checkpoint_too_large":"collection",
        "artifact_count_limit_exceeded":"collection", "runtime_artifact_identity_mismatch":"validation",
    }.get(public_code,"execution")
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
    }.get(public_code) or "请先核对已有成果和任务状态。若仍无法继续，请提供排查编号联系管理员。")
    return {
        "error_code": public_code,
        "error_phase": phase,
        "error_message": message,
        "error_action": action,
        "troubleshooting_id": error_reference("broker", turn_id, public_code),
    }

def public_error_event(turn_id: str, code: str) -> dict:
    """Build transcript and replay from the same facts as the Turn view."""
    failure = public_turn_failure(code=code or "execution_failed", detail="", turn_id=turn_id)
    return {"code": failure["error_code"], "detail": failure["error_message"],
            "action": failure["error_action"], "phase": failure.get("error_phase", ""),
            "troubleshooting_id": failure["troubleshooting_id"]}
