from __future__ import annotations

import json

from sandbox_harness.common.contracts.media_errors import (MEDIA_ERROR_CODES, MEDIA_ERROR_GUIDANCE, media_error_guidance)
from sandbox_harness.common.contracts.public_errors import external_error_detail


def provider_error_detail(code,reason):
    if isinstance(reason,str) and len(reason)<=4000:
        try:wrapped=json.loads(reason)
        except (ValueError,TypeError):wrapped=None
        if isinstance(wrapped,dict) and isinstance(wrapped.get('message'),str):
            reason=wrapped['message']
    return external_error_detail(code,reason)


def classify_provider_error(http_status: int, provider_code: object,
                            default: str = "provider_processing_failed", *, numeric_codes: bool = True) -> str:
    value = str(provider_code or "").strip()
    if not numeric_codes and value.isdecimal():
        value = ""
    lowered = value.lower()
    if value=="IPInfringementSuspect":return "provider_content_policy_rejected"
    if any(marker in lowered for marker in (
            "sensitive", "policyviolation", "policy_violation", "content_filter",
            "moderation", "safety", "risk_control")):
        return "provider_content_policy_rejected"
    # Explicit rejection reasons take precedence over generic HTTP wrappers.
    # Numeric codes here are MiniMax's. Other adapters use scoped classifiers.
    if value in {"2038", "PermissionDenied", "NoPermission", "Forbidden.AccessDenied"}:
        return "provider_permission_denied"
    if value in {"1004", "Unauthorized", "AccessDenied", "InvalidApiKey"}:
        return "provider_authentication_failed"
    if value in {"InsufficientBalance", "AccountOverdue", "Arrearage"}:
        return "provider_balance_insufficient"
    if value == "InvalidEndpoint.ClosedEndpoint":
        return "provider_endpoint_unavailable"
    if value in {"1042", "1043", "2013", "InvalidParameter", "InvalidArgument", "MissingParameter"} or value.startswith(("InvalidParameter.", "MissingParameter.")):
        return "provider_input_invalid"
    if http_status in {401, 403}:
        return "provider_authentication_failed"
    if http_status == 429 or value in {"1002", "1039", "RateLimitExceeded", "TooManyRequests"}:
        return "provider_rate_limited"
    if http_status in {400, 404, 409, 415, 422}:
        return "provider_input_invalid"
    if http_status >= 500 or value in {"1000", "1001", "1013", "InternalError", "ServiceUnavailable"}:
        return "provider_service_unavailable"
    return default
