import pytest

from sandbox_harness.services.media_worker.media_errors import (classify_provider_error, media_error_guidance)


@pytest.mark.parametrize(("status", "provider_code", "expected"), [
    (400, "InvalidParameter", "provider_input_invalid"),
    (400, "InputVideoSensitiveContentDetected.PolicyViolation", "provider_content_policy_rejected"),
    (200, "IPInfringementSuspect", "provider_content_policy_rejected"),
    (401, "", "provider_authentication_failed"),
    (200, 2038, "provider_permission_denied"),
    (429, "", "provider_rate_limited"),
    (200, 1039, "provider_rate_limited"),
    (503, "", "provider_service_unavailable"),
    (200, 1013, "provider_service_unavailable"),
    (200, "OtherProviderFailure", "provider_processing_failed"),
])
def test_provider_error_classification(status, provider_code, expected):
    assert classify_provider_error(status, provider_code) == expected
    assert media_error_guidance(expected)


def test_policy_detection_precedes_generic_http_auth_classification():
    assert classify_provider_error(403, "Content_Filter_PolicyViolation") == (
        "provider_content_policy_rejected")


def test_wrapped_provider_reason_uses_public_redacted_envelope():
    import json
    from sandbox_harness.services.media_worker.media_errors import provider_error_detail
    from sandbox_harness.common.contracts.public_errors import public_error_reason
    detail=provider_error_detail('IPInfringementSuspect',json.dumps({
        'message':'Input rejected. https://internal.test/file?secret=hidden',
        'internal_name':'private-implementation'}))
    assert public_error_reason(detail)=='Input rejected'
    assert 'hidden' not in detail and 'private-implementation' not in detail


def test_native_rejections_win_over_generic_http_status():
    from sandbox_harness.services.media_worker.minimax_voice import MiniMaxVoiceClones
    from sandbox_harness.services.media_worker.pixverse_video import PixVerseV7Provider
    body={"base_resp":{"status_code":2038,"status_msg":"failure"}}
    assert MiniMaxVoiceClones._failure_code(400,body)=="provider_permission_denied"
    assert PixVerseV7Provider._error(403,500090)=="provider_balance_insufficient"
    assert classify_provider_error(403,"AccountOverdue")=="provider_balance_insufficient"
    assert classify_provider_error(400,"MissingParameter.size")=="provider_input_invalid"
    assert classify_provider_error(403,"PermissionDenied")=="provider_permission_denied"


def test_numeric_codes_do_not_cross_provider_namespaces():
    assert classify_provider_error(200,1002,numeric_codes=False)=="provider_processing_failed"
    assert classify_provider_error(200,1002)=="provider_rate_limited"
