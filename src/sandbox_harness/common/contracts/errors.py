"""Bounded internal failures and stable public failure projections."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import re
from uuid import uuid4


ERROR_PHASES = frozenset({
    "input_validation", "authorization", "capacity", "submission", "status",
    "execution", "collection", "validation", "review", "cancellation",
    "reconciliation", "cleanup", "internal",
})
SIDE_EFFECT_STATES = frozenset({"none", "possible", "accepted", "completed", "unknown"})
_SAFE_CODE = re.compile(r"[a-z][a-z0-9_]{0,79}")
_REFERENCE_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,79}")
_SAFE_ORIGIN = re.compile(r"[a-z][a-z0-9-]{0,63}")
_SAFE_CLASS = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,119}")
_SAFE_MARKER = re.compile(r"[a-z][a-z0-9_.:-]{0,159}")


@dataclass(frozen=True)
class ErrorEnvelope:
    """Internal diagnostic contract that cannot contain raw external content."""

    code: str
    origin: str
    phase: str
    retryable: bool
    retry_class: str
    side_effect_state: str
    exception_type: str = ""
    internal_ref: str = ""
    safe_detail: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or not _SAFE_CODE.fullmatch(self.code):
            raise ValueError("error_code_invalid")
        if not isinstance(self.origin, str) or not _SAFE_ORIGIN.fullmatch(self.origin):
            raise ValueError("error_origin_invalid")
        if self.phase not in ERROR_PHASES:
            raise ValueError("error_phase_invalid")
        if type(self.retryable) is not bool:
            raise ValueError("error_retryable_invalid")
        if (not isinstance(self.retry_class, str)
                or not _SAFE_MARKER.fullmatch(self.retry_class)):
            raise ValueError("error_retry_class_invalid")
        if self.side_effect_state not in SIDE_EFFECT_STATES:
            raise ValueError("error_side_effect_state_invalid")
        if (self.exception_type and (not isinstance(self.exception_type, str)
                or not _SAFE_CLASS.fullmatch(self.exception_type))):
            raise ValueError("error_exception_type_invalid")
        if (not isinstance(self.internal_ref, str)
                or not re.fullmatch(r"[0-9a-f]{32}", self.internal_ref)):
            raise ValueError("error_internal_ref_invalid")
        if (self.safe_detail and (not isinstance(self.safe_detail, str)
                or not _SAFE_MARKER.fullmatch(self.safe_detail))):
            raise ValueError("error_safe_detail_invalid")

    def model_dump(self) -> dict:
        return asdict(self)

    def model_dump_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class PublicError:
    code: str
    message: str
    action: str
    troubleshooting_id: str

    def model_dump(self) -> dict:
        return asdict(self)

    def model_dump_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":"))


def error_envelope(exc: BaseException | None = None, *, code: str, origin: str,
                   phase: str, retryable: bool = False, retry_class: str = "none",
                   side_effect_state: str = "unknown", safe_detail: str = "",
                   internal_ref: str = "") -> ErrorEnvelope:
    """Create an internal failure without copying an exception message."""
    return ErrorEnvelope(code=code, origin=origin, phase=phase, retryable=retryable,
        retry_class=retry_class, side_effect_state=side_effect_state,
        exception_type=type(exc).__name__ if exc is not None else "",
        internal_ref=internal_ref or uuid4().hex, safe_detail=safe_detail)


# Only verified codes select these messages. No upstream strings enter the templates.
TURN_FAILURES = {
    "sandbox_not_found": ("execution", "找不到本轮使用的执行环境。",
        "请先查看已保存的文件和外部任务进度，再从未完成的步骤继续。"),
    "background_job_failed": ("execution", "后台任务未能完成。",
        "请在工作区查看失败的后台任务和已有输出，修正后只继续未完成的步骤。"),
    "model_token_budget_exhausted": ("capacity", "本轮模型上下文和输出的总预算已用完。",
        "请减少图片预览或长工具输出，分段继续。"),
    "model_token_budget_busy": ("capacity", "本轮的模型预算暂时被其他请求占用。",
        "请等正在执行的请求结束后再继续。"),
    "model_rate_limited": ("capacity", "模型服务暂时限制了请求频率。",
        "请稍后继续，避免连续提交。"),
    "model_service_overloaded": ("submission", "模型服务暂时繁忙。",
        "请稍后继续，或改用当前可用的其他模型。"),
    "model_upstream_unavailable": ("submission", "模型服务暂时无法完成请求。",
        "请先查看已有结果，稍后从未完成的部分继续。"),
    "model_access_denied": ("authorization", "模型服务没有允许这次调用。",
        "请换用可用模型，或提供排查编号联系管理员核对接入权限。"),
    "model_route_unavailable": ("submission", "当前模型的服务地址或模型版本不可用。",
        "请改选可用模型，或提供排查编号联系管理员检查配置。"),
    "model_request_invalid": ("input_validation", "准备模型请求时发现输入格式不符合要求。",
        "请检查附件格式和工具参数。若仍失败，请提供排查编号。"),
    "model_upstream_rejected": ("submission", "模型服务未接受本次请求的输入。",
        "请核对所选模型支持的输入类型和参数，调整后再继续。"),
    "model_tool_result_invalid": ("input_validation", "模型服务未接受本轮工具调用与结果的对应关系。",
        "请先核对已有成果，再从未完成的步骤继续。不要重复提交已执行的生成任务。"),
    "model_tool_schema_invalid": ("input_validation", "本轮工具定义或工具选择参数未通过模型服务校验。",
        "请提供排查编号联系管理员检查工具配置，保留已有成果。"),
    "model_reasoning_invalid": ("input_validation", "模型服务未接受本轮推理配置或历史推理记录。",
        "请检查模型和推理强度设置。若仍失败，可新建会话并引用已有成果继续。"),
    "model_messages_invalid": ("input_validation", "模型服务未接受会话消息的结构。",
        "请保留已有成果并提供排查编号。可在新会话中引用已有文件继续。"),
    "model_image_invalid": ("input_validation", "模型服务未接受输入图片。",
        "请检查图片能否打开，转换为模型支持的格式后重试。"),
    "model_image_too_large": ("input_validation", "输入图片超过模型服务的大小限制。",
        "请压缩图片或降低分辨率后再发送。"),
    "model_parameter_unsupported": ("input_validation", "当前模型不支持本次请求中的某个参数或取值。",
        "请核对模型选项，或提供排查编号联系管理员检查参数兼容性。"),
    "model_parameter_invalid": ("input_validation", "本次模型请求的参数未通过校验。",
        "请核对模型选项，或提供排查编号联系管理员检查请求参数。"),
    "model_output_setting_invalid": ("input_validation", "模型服务未接受本次请求设置的输出长度。",
        "请提供排查编号联系管理员检查模型输出上限。"),
    "model_input_rejected": ("input_validation", "模型服务报告输入格式或参数有误，未明确指出具体字段。",
        "请保留已有成果并提供排查编号，避免重复提交已完成的生成任务。"),
    "model_request_too_large": ("input_validation", "发送给模型的内容超过平台大小上限。",
        "请减少图片预览或长工具输出，分批发送。"),
    "model_upstream_too_large": ("submission", "模型服务拒绝了过大的输入。",
        "请缩小图片或精简上下文，再分批发送。"),
    "model_context_exceeded": ("input_validation", "本次输入超过模型能处理的上下文长度。",
        "请精简材料或拆分任务，必要时新建会话。"),
    "model_request_body_timeout": ("input_validation", "平台未在时限内收齐模型请求。",
        "请缩小本次输入，稍后再试。"),
    "model_start_timeout": ("submission", "等待模型服务开始响应时超时。",
        "请先查看本轮执行记录，再决定是否继续。"),
    "model_response_idle_timeout": ("execution", "等待模型返回下一段内容时超时。",
        "请查看已收到的内容，从中断处继续。"),
    "model_request_total_timeout": ("execution", "模型请求达到单次总时限，回复未完成。",
        "请检查已完成的工作，把剩余内容拆成较短的步骤继续。"),
    "model_response_timeout": ("execution", "模型未能在时限内完成回复。",
        "请先查看已有内容，稍后分段继续。"),
    "model_stream_incomplete": ("execution", "模型连接已结束，但没有收到完整的回复。",
        "请核对已有成果，从中断处继续，避免重复提交已执行的操作。"),
    "model_connection_failed": ("submission", "平台暂时无法连接模型服务。",
        "请稍后继续。若反复出现，请提供排查编号。"),
    "model_response_failed": ("execution", "模型生成过程中发生错误，未收到完整结果。",
        "请先核对已有结果，若持续失败，请提供排查编号。"),
    "model_output_limit_reached": ("execution", "模型单次输出达到上限，回复未完成。",
        "请让模型从中断处分段继续，或分批生成文件。"),
    "model_content_rejected": ("execution", "模型服务因内容限制停止了生成。",
        "请检查请求和素材是否符合所选模型的内容要求，调整后再提交。"),
    "runtime_frame_too_large": ("execution", "执行过程中单条输出超过大小上限。",
        "请让助手将大段输出保存为文件，只返回摘要。"),
    "RuntimeStreamInterrupted": ("execution", "执行环境连接中断，多次重连后仍未收到最终结果。",
        "请先核对工作区和已提交的任务，再继续未完成的步骤，避免重复提交。"),
    "turn_interrupted_during_harness_execution": ("reconciliation", "运行中断，无法确认最后一步是否完成。",
        "系统没有自动重发。请先核对已有成果和外部任务状态。"),
    "required_user_skill_not_used": ("execution", "本轮未能使用指定的个人技能。",
        "请检查所选技能是否可用，再重新发起任务。"),
    "artifact_too_large": ("collection", "保存成果时发现文件超过大小限制。",
        "请压缩或拆分文件后重新交付。"),
    "cleanup_failed": ("cleanup", "保存结果或释放环境时发生异常。",
        "请先查看已保存的文件和任务状态，避免重复执行。"),
}

MODEL_TRANSPORT_CODES = {
    "ConnectError": "model_connection_failed", "ConnectTimeout": "model_connection_failed",
    "ModelUpstreamIdleTimeout": "model_response_idle_timeout",
    "ReadError": "model_stream_incomplete", "RemoteProtocolError": "model_stream_incomplete",
    "stream_incomplete": "model_stream_incomplete",
}
_HTTP_CODES = {
    400:"model_upstream_rejected", 401:"model_access_denied", 403:"model_access_denied",
    404:"model_route_unavailable", 408:"model_response_timeout", 413:"model_upstream_too_large",
    422:"model_upstream_rejected", 429:"model_rate_limited", 503:"model_service_overloaded",
    504:"model_response_timeout",
}


def model_http_failure(status)->str:
    if type(status) is not int:
        return ""
    if status in _HTTP_CODES:
        return _HTTP_CODES[status]
    return "model_upstream_unavailable" if 500<=status<600 else ""


def verified_model_cause(native:str,observed:str)->str:
    """Only a matching gateway receipt can refine a generic execution failure."""
    if native in {"model_request_invalid","model_upstream_rejected"}:
        if observed in TURN_FAILURES and observed.startswith("model_") and (
                TURN_FAILURES[observed][0]=="input_validation" or observed in
                {"model_upstream_too_large","model_content_rejected"}):
            return observed
        return native
    if native=="model_rate_limited":
        return observed if observed in {"model_token_budget_exhausted","model_token_budget_busy"} else native
    if native in {"other","harness_failed"} and observed in TURN_FAILURES and observed.startswith("model_"):
        return observed
    return native


_PUBLIC_ERRORS = {
    **{code: (code, message, action) for code, (_, message, action) in TURN_FAILURES.items()},
    "provider_service_unavailable": (
        "provider_service_unavailable",
        "外部服务暂时不可用，系统将继续处理原任务。",
        "无需重复提交；稍后刷新任务状态。",
    ),
    "provider_rate_limited": (
        "provider_rate_limited", "外部服务当前请求较多。", "无需重复提交；系统会按原任务退避处理。"),
    "provider_submission_outcome_unknown": (
        "provider_submission_pending", "外部服务是否已接受任务尚未确认。", "请等待系统对账，切勿重复提交。"),
    "infrastructure_capacity_wait": (
        "infrastructure_capacity_wait", "执行资源暂时不足。", "无需重复提交；系统会在资源恢复后继续。"),

}


def public_error(value: ErrorEnvelope) -> PublicError:
    code, message, action = _PUBLIC_ERRORS.get(value.code, (
        "execution_failed", "本次执行未能完成。", "请保留查询编号并稍后重试；若问题持续，请联系管理员。"))
    return PublicError(code=code, message=message, action=action,
        troubleshooting_id=value.internal_ref)


def error_reference(origin: str, identity: str, code: str) -> str:
    """Stable troubleshooting identity for one persisted failure."""
    if not _SAFE_ORIGIN.fullmatch(origin) or not identity or not _REFERENCE_CODE.fullmatch(code):
        raise ValueError("error_reference_invalid")
    return hashlib.sha256((origin + "\0" + identity + "\0" + code).encode()).hexdigest()[:32]


def public_exception_code(exc: BaseException, fallback: str) -> str:
    """Expose only an intentional stable code, never arbitrary exception text."""
    if not _SAFE_CODE.fullmatch(fallback):
        raise ValueError("public_error_fallback_invalid")
    value = str(exc)
    return value if _SAFE_CODE.fullmatch(value) else fallback


def public_failure(code: str, detail: str) -> tuple[str, str]:
    if code in TURN_FAILURES:
        _, message, action = TURN_FAILURES[code]
        return code, message + action
    text = detail.lower()
    if code == 'infrastructure_capacity_wait':
        return code, '沙箱容量暂时不足，本轮未能启动执行环境。请稍后继续；这不是模型限流。'
    if code == 'sandbox_workspace_restore_unavailable':
        return code, '恢复工作区时与沙箱的连接暂时中断，工作区快照仍安全保存，本轮尚未开始执行。'
    if code == 'sandbox_allocation_timeout':
        return code, '等待沙箱超时，本轮未开始执行。请稍后重新发送消息。'
    if code in {'ReadError','ReadTimeout','RemoteProtocolError','runtime_transport_interrupted'}:
        return 'runtime_transport_interrupted', '执行期间连接中断，暂时无法确认最后一步的结果。'
    if code == 'sandbox_provider_unavailable':
        return code, '暂时无法连接沙箱服务，请稍后重试。'
    if code == 'sandbox_allocation_reconciliation_timeout':
        return code, '沙箱创建结果仍在核对，本轮未开始执行。可新建会话继续；当前会话需等待资源核对完成。'
    if code == 'sandbox_cleanup_pending':
        return code, '上一执行环境正在安全释放，本轮尚未开始执行。当前会话暂时不能创建新沙箱。'
    if code == 'checkpoint_restore_failed':
        return code, '沙箱可达，但已保存的工作区快照校验或解包失败，本轮尚未开始执行。'
    if code == 'checkpoint_version_rolled_back':
        return code, '最新工作区版本无法安全恢复，系统已回退到上一个验证版本。本轮没有重放，请发送“继续”重试。'
    if code in {'other','harness_failed'} and ('unexpected status 503' in text or 'servers are currently overloaded' in text):
        return 'model_service_overloaded', '模型服务繁忙（503），本轮未能完成。已保存的阶段文件可在工作区查看，稍后可以继续。'
    if code in {'other','harness_failed'} and 'unexpected status 429' in text:
        return 'model_rate_limited', '模型服务限流（429），请稍后继续。'
    if code == 'RuntimeError' and 'stream ended without a result' in text:
        return public_failure('RuntimeStreamInterrupted', '')
    messages = {
        'HTTPStatusError': '沙箱服务返回异常，本轮未能完成。请稍后继续。',
        'CheckpointRestoreError': '会话工作区恢复失败，请稍后重试。',
        'ConnectError': '暂时无法连接沙箱，请稍后重试。',
        'harness_result_missing': '执行进程已退出，但没有确认完成。本轮未计为成功，请检查已保存的文件后继续。',
        'native_session_unavailable': '保存的 Codex 原生会话状态不可用，无法在原会话中继续。已保存的文件仍可查看；请新建会话继续，系统不会自动重放旧消息。',
        'harness_protocol_error': '执行进程返回了无法处理的消息，本轮已停止，请检查已保存的文件后重试。',
        'input_delivery_failed': '消息未能确认送达执行进程，本轮已停止，请重新发送。',
        'interaction_unanswered': '本轮在收到你的答复前已结束，原问题已失效。',
        'harness_exit': '执行进程异常退出，请检查已保存的文件后继续。',
        'harness_idle_timeout': '执行长时间没有新进展，本轮已停止。',
        'background_service_misclassified': '检测到普通后台任务持续监听端口。系统已终止错误声明的任务；预览服务必须通过 sandbox-preview 启动。',
        'checkpoint_too_large': '工作区快照超过保存上限，本轮无法安全收尾。请减少工作区内容后重试。',
        'artifact_count_limit_exceeded': '本轮输出文件数量超过 50000 个，系统未发布不完整清单。请合并或压缩文件后重试。',
        'runtime_artifact_identity_mismatch': '沙箱输出在清单生成后发生变化，系统拒绝发布不一致的成果。',
        'attachment_transfer_failed': '附件传入执行环境时连接中断，本轮尚未启动 Agent。原始附件已保存，可以安全重试。',
    }
    if not _REFERENCE_CODE.fullmatch(code):
        code = 'execution_failed'
    return code, messages.get(code, '本轮执行未完成，暂时无法确认具体原因。')
