"""Bounded model error facts. Never retain arbitrary messages, values or field names."""
from dataclasses import dataclass
import re


CODES = {
    "context_length_exceeded": "model_context_exceeded",
    "context_window_exceeded": "model_context_exceeded",
    "prompt_too_long": "model_context_exceeded",
    "input_too_long": "model_context_exceeded",
    "content_filter": "model_content_rejected",
    "content_policy_violation": "model_content_rejected",
    "rate_limit_exceeded": "model_rate_limited",
    "rate_limit_error": "model_rate_limited",
    "overloaded_error": "model_service_overloaded",
    "model_not_found": "model_route_unavailable",
    "invalid_tool_result": "model_tool_result_invalid",
    "invalid_tool_use_id": "model_tool_result_invalid",
    "invalid_tool_call_id": "model_tool_result_invalid",
    "invalid_tool_schema": "model_tool_schema_invalid",
    "invalid_function_parameters": "model_tool_schema_invalid",
    "invalid_tool_choice": "model_tool_schema_invalid",
    "invalid_image_url": "model_image_invalid",
    "invalid_base64_image": "model_image_invalid",
    "invalid_image_size": "model_image_invalid",
    "invalid_message_content": "model_messages_invalid",
    "invalid_thinking_signature": "model_reasoning_invalid",
    "invalid_image": "model_image_invalid",
    "invalid_image_format": "model_image_invalid",
    "image_parse_error": "model_image_invalid",
    "image_too_large": "model_image_too_large",
    "unsupported_image_media_type": "model_image_invalid",
    "invalid_messages": "model_messages_invalid",
    "request_too_large": "model_upstream_too_large",
    "unsupported_parameter": "model_parameter_unsupported",
    "unsupported_value": "model_parameter_unsupported",
}
GENERIC=frozenset({"invalid_request_error","invalid_request","invalid_argument","INVALID_ARGUMENT",
    "invalid_value","invalid_type","missing_required_parameter","invalid_parameter","validation_error",
    "bad_request","BadRequest","invalid_input","invalid_payload","api_error","error"})
ALLOWED=frozenset(CODES)|GENERIC
FIELDS=frozenset("""
messages message input content role type tool_use tool_use_id tool_result tool_call_id tool_calls
tools tool_choice name function arguments parameters input_schema schema properties required
image image_url source data url media_type file file_id document text thinking signature
reasoning reasoning_effort effort budget_tokens max_tokens max_completion_tokens max_output_tokens
temperature top_p top_k stream stream_options output_config response_format model system stop
stop_sequences metadata parallel_tool_calls cache_control body
""".split())


def safe_marker(value):
    return value if isinstance(value,str) and value in ALLOWED else ""


# Diagnostic labels only. A free-text hint must never decide the public cause,
# request validity, retry policy, or whether a previously accepted job runs again.
_TEMPLATES={
    "prompt_limit": re.compile(r"prompt is too long: [0-9]{1,10} tokens > [0-9]{1,10} maximum\.?"),
    "thinking_signature": re.compile(r"Invalid `signature` in `thinking` block\.?"),
    "tool_result_pairing": re.compile(
        r"(?:unexpected `tool_use_id` found in `tool_result` blocks|"
        r"`tool_use` ids were found without `tool_result` blocks immediately after): "
        r"[a-zA-Z0-9_-]{1,128}(?:, [a-zA-Z0-9_-]{1,128}){0,15}"
        r"(?:\. Each `tool_(?:use|result)` block must have a corresponding `tool_(?:use|result)` "
        r"block in the (?:next|previous) message\.)?"),
}
HINTS=frozenset(_TEMPLATES)


def diagnostic_hint(error):
    if error.get("type")!="invalid_request_error":return ""
    value=error.get("message")
    if not isinstance(value,str) or len(value)>1024:return ""
    prefix,sep,rest=value.partition(": ")
    if sep and prefix.startswith(("messages.","messages[")) and field_path(prefix):
        value=rest
    return next((label for label,pattern in _TEMPLATES.items() if pattern.fullmatch(value)),"")


def request_reference(value):
    if not isinstance(value,str):return ""
    if re.fullmatch(r'(?:req[_-][A-Za-z0-9]{16,64}|[a-fA-F0-9]{16,64}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})',value):
        return value
    return ""


def field_path(value):
    if isinstance(value,str) and 0<len(value)<=160:
        if not re.fullmatch(r'[a-z_]+(?:\.[a-z_]+|\.[0-9]{1,5}|\[[0-9]{1,5}\])*',value):return ""
        tokens=value.replace('[','.').replace(']','').split('.')
    elif isinstance(value,list) and 0<len(value)<=12:
        tokens=[str(v) if type(v) is int and 0<=v<=99999 else v for v in value]
    else:return ""
    if len(tokens)>12 or not isinstance(tokens[0],str) or tokens[0] not in FIELDS:return ""
    if any(not isinstance(t,str) or (t not in FIELDS and not re.fullmatch('[0-9]{1,5}',t)) for t in tokens):
        return ""
    return '.'.join(tokens)


@dataclass(frozen=True)
class Rejection:
    code:str=""
    kind:str=""
    field:str=""
    hint:str=""

    @property
    def marker(self):
        return next((v for v in (self.code,self.kind) if v in CODES),"")

    def input_failure(self):
        fields=set(self.field.split("."))
        if fields & {"tool_use_id","tool_result","tool_call_id","tool_use","tool_calls"}:
            return "model_tool_result_invalid"
        if fields & {"thinking","signature","reasoning","budget_tokens","reasoning_effort"}:
            return "model_reasoning_invalid"
        if fields & {"image","image_url"}:return "model_image_invalid"
        if fields & {"tools","input_schema","tool_choice"}:return "model_tool_schema_invalid"
        if fields & {"messages","message"}:return "model_messages_invalid"
        if fields & {"max_tokens","max_completion_tokens","max_output_tokens"}:
            return "model_output_setting_invalid"
        if fields & {"temperature","top_p","top_k","response_format","output_config","stream_options"}:
            return "model_parameter_invalid"
        if (self.kind in GENERIC or self.code in GENERIC) and not self.field:
            if {self.kind,self.code}-{"","api_error","error"}:
                return "model_input_rejected"
        return ""


def rejection(error):
    if not isinstance(error,dict):return Rejection()
    kind=safe_marker(error.get("type")) or safe_marker(error.get("status"))
    code=safe_marker(error.get("code"))
    path=field_path(error.get("param")) or field_path(error.get("field")) or field_path(error.get("loc"))
    # Some providers wrap the actual machine-readable code in an inner error.
    for name in ("innererror","inner_error","error"):
        inner=error.get(name)
        if not isinstance(inner,dict):continue
        marker=safe_marker(inner.get("code"))
        if code not in CODES and marker in CODES:code=marker
        path=path or field_path(inner.get("param")) or field_path(inner.get("field"))
    details=error.get("details")
    for detail in details[:4] if isinstance(details,list) else ():
        if not isinstance(detail,dict):continue
        violations=detail.get("fieldViolations")
        if isinstance(violations,list) and violations and isinstance(violations[0],dict):
            path=path or field_path(violations[0].get("field"))
    return Rejection(code,kind,path,diagnostic_hint(error))
