from sandbox_harness.common.contracts.public_errors import (
    external_error_detail,
    public_error_reason,
    public_job_result,
    public_turn_failure,
)
from sandbox_harness.common.contracts.domain import MediaJobView, SiteDeployJobView, TurnView
from sandbox_harness.common.contracts.errors import public_exception_code
from sandbox_harness.common.contracts.job_contracts import JobView
from sandbox_harness.services.api.app import public_job_view


def test_public_projection_removes_nested_diagnostics_and_keeps_one_job_identity():
    for suffix in ("Bearer fixture", "token=fixture", "/workspace/tmp/fixture",
                   'extra "access_token": "fixture"', "https://fixture.test", "api_key=fixture"):
        source = {"error_code":"provider_input_invalid",
            "error_detail":external_error_detail("invalid", "Unsupported size " + suffix),
            "outputs":[{"role":"output", "error_detail":"fixture", "raw_error":"fixture"}]}
        api = public_job_result(source, identity="a"*32, origin="job-worker")
        assert "fixture" not in str(api)
        assert api["outputs"] == [{"role":"output"}]
        assert api == public_job_result(source, identity="a"*32, origin="job")


def test_public_job_result_removes_internal_diagnostics_and_has_stable_reference():
    internal = {
        "error_code": "provider_service_unavailable",
        "error_detail": "ReadError: https://private.invalid credential=secret",
        "exception_type": "ReadError",
        "raw_error": {"private": "body"},
        "provider_job_id": "provider-job",
    }

    first = public_job_result(internal, identity="a" * 32, origin="media-worker")
    second = public_job_result(internal, identity="a" * 32, origin="media-worker")

    assert first == second
    assert first["error_code"] == "provider_service_unavailable"
    assert first["error_message"] == "外部服务暂时不可用"
    assert first["error_guidance"]
    assert len(first["troubleshooting_id"]) == 32
    assert first["provider_job_id"] == "provider-job"
    encoded = str(first)
    assert "ReadError" not in encoded
    assert "private.invalid" not in encoded
    assert "credential" not in encoded
    assert "raw_error" not in first


def test_public_job_result_exposes_only_structured_sanitized_external_reason():
    detail=external_error_detail("InvalidParameter",
        "The parameter `size` must be WIDTHxHEIGHT; request id: abc123; "
        "see https://private.invalid/path?token=secret")
    value=public_job_result({"error_code":"provider_input_invalid",
        "error_detail":detail},identity="f"*32,origin="media-worker")
    assert value["error_reason"]=="The parameter `size` must be WIDTHxHEIGHT"
    assert public_error_reason(detail)==value["error_reason"]
    assert "abc123" not in str(value) and "private.invalid" not in str(value)
    assert "token" not in str(value)
    untrusted=public_job_result({"error_code":"provider_input_invalid",
        "error_detail":"The parameter `size` includes secret material"},
        identity="e"*32,origin="media-worker")
    assert "error_reason" not in untrusted


def test_public_turn_failure_does_not_depend_on_raw_detail():
    first = public_turn_failure(
        code="harness_exit",
        detail="native stderr secret-one",
        turn_id="b" * 32,
    )
    second = public_turn_failure(
        code="harness_exit",
        detail="different private error",
        turn_id="b" * 32,
    )

    assert first == second
    assert first["error_code"] == "harness_exit"
    assert first["error_message"] == "执行进程异常退出，请检查已保存的文件后继续。"
    assert first["error_action"]
    assert len(first["troubleshooting_id"]) == 32
    assert "secret-one" not in str(first)


def test_unanswered_interaction_explains_how_to_continue():
    value = public_turn_failure(code="interaction_unanswered", detail="private", turn_id="b"*32)
    assert value["error_code"] == "interaction_unanswered"
    assert "答复" in value["error_message"]
    assert "重新提问" in value["error_action"]
    assert "private" not in str(value)


def test_public_turn_failure_explains_workspace_restore_unavailability():
    value=public_turn_failure(code='sandbox_workspace_restore_unavailable',
        detail='ReadError: https://private.runtime',turn_id='e'*32)
    assert value['error_code']=='sandbox_workspace_restore_unavailable'
    assert '恢复工作区' in value['error_message'] and '连接' in value['error_message']
    assert '稍后重新发送' in value['error_action']
    assert len(value['troubleshooting_id'])==32
    assert 'private.runtime' not in str(value) and 'ReadError' not in str(value)


def test_public_turn_failure_distinguishes_unknown_sandbox_create():
    value=public_turn_failure(code='sandbox_allocation_reconciliation_timeout',
        detail='private provider response',turn_id='a'*32)
    assert value['error_code']=='sandbox_allocation_reconciliation_timeout'
    assert '新建会话' in value['error_message']
    assert '当前会话需等待' in value['error_action']
    assert 'private provider response' not in str(value)


def test_public_turn_failure_explains_pre_execution_attachment_retry():
    value=public_turn_failure(code='attachment_transfer_failed',detail='private',turn_id='d'*32)
    assert value['error_code']=='attachment_transfer_failed'
    assert '尚未启动 Agent' in value['error_message']
    assert '重新发送' in value['error_action'] and '不会重复 Provider' in value['error_action']


def test_public_turn_failure_offers_new_thread_for_cleanup_block():
    value=public_turn_failure(code='sandbox_cleanup_pending',detail='private',turn_id='f'*32)
    assert value['error_code']=='sandbox_cleanup_pending'
    assert '新建会话' in value['error_action']


def test_public_view_serialization_excludes_internal_error_detail():
    for view in (
        TurnView.model_construct(error_code="failed",error_detail="turn secret",
            troubleshooting_id="a"*32),
        MediaJobView.model_construct(error_code="failed",error_detail="media secret",
            troubleshooting_id="b"*32),
        SiteDeployJobView.model_construct(error_code="failed",error_detail="site secret",
            troubleshooting_id="c"*32),
    ):
        payload=view.model_dump(mode="json")
        assert "error_detail" not in payload
        assert len(payload["troubleshooting_id"])==32
        assert "secret" not in str(payload)


def test_public_job_api_projection_removes_internal_result_detail():
    view=JobView.model_construct(id="d"*32,result={
        "error_code":"worker_internal_error",
        "error_detail":"RuntimeError: private path",
        "exception_type":"RuntimeError",
    })
    payload=public_job_view(view)
    assert "error_detail" not in payload["result"]
    assert "exception_type" not in payload["result"]
    assert len(payload["result"]["troubleshooting_id"])==32


def test_public_exception_code_only_preserves_stable_business_codes():
    assert public_exception_code(ValueError("turn_terminal"),"request_invalid")=="turn_terminal"
    assert public_exception_code(
        RuntimeError("ReadError https://private.invalid credential=secret"),
        "request_conflict",
    )=="request_conflict"
    assert public_exception_code(KeyError("thread_not_found"),"resource_not_found")=="resource_not_found"


def test_malformed_historical_failure_keeps_projection_available():
    result = public_job_result({"error_code":"ReadError /private/path", "failed_phase":[],
        "side_effect_state":"x", "retry_class":"private path"}, identity="a"*32, origin="job-worker")
    assert result["error_code"] == "worker_internal_error"
    assert result["troubleshooting_id"] and "private" not in str(result)


def test_cleanup_failure_does_not_replace_primary_job_failure():
    from sandbox_harness.services.api.app import public_cleanup
    job_id = "b" * 32
    primary = public_job_result({"error_code":"provider_result_unresolved"},
        identity=job_id, origin="job-worker")
    cleanup = public_cleanup({"state":"pending", "last_error":"private-path"}, job_id)
    assert cleanup["state"] == "pending" and cleanup["error_code"] == "cleanup_failed"
    assert primary["error_code"] == "provider_result_unresolved"
    assert cleanup["troubleshooting_id"] != primary["troubleshooting_id"]
    assert "private-path" not in str(cleanup)


def test_multibyte_limit_revalidates_complete_public_characters_only():
    detail = external_error_detail("invalid","错"*167+" token=private")
    reason = public_error_reason(detail)
    assert reason=="错"*166 and len(reason.encode())<=500
    assert "private" not in detail


def test_public_retry_policy_cannot_widen_a_paid_retry():
    from types import SimpleNamespace
    from sandbox_harness.common.contracts.public_errors import public_media_failure
    for code,state,expected in (
        ("provider_input_invalid","none","none"),
        ("provider_submission_outcome_unknown","unknown","reconcile_only"),
        ("provider_output_unavailable","completed","collect_same_execution"),
        ("provider_rate_limited","accepted","reconcile_only"),
        ("unregistered_failure","unknown","none"),
    ):
        failure=public_job_result(dict(error_code=code,side_effect_state=state,retryable=True,
            retry_class="same_input"),identity="a",origin="job-worker")
        assert failure["retry_class"]==expected and failure["retryable"]==(expected!="none")
    row=SimpleNamespace(id="abc",error_code="provider_rate_limited",error_detail="",
                        status="failed",provider_job_id="upstream")
    failure=public_media_failure(row)
    assert failure["side_effect_state"]=="accepted"
    assert not failure["retryable"] and "不要重复提交" in failure["error_guidance"]


def test_manual_and_malformed_overrides_cannot_reenable_retries():
    for override in ({"retry_class":"manual"},{"retryable":"false"},{"retry_class":"none"}):
        projected=public_job_result({"error_code":"provider_service_unavailable",**override},
                                    identity="x",origin="media-worker")
        assert projected["retryable"] is False and projected["retry_class"]=="none"


def test_legacy_download_marker_refines_guidance_without_rewriting_reference():
    from types import SimpleNamespace
    from sandbox_harness.common.contracts.public_errors import public_media_failure
    row=SimpleNamespace(id="test",provider_job_id="remote",status="failed",
                        error_code="provider_result_invalid",error_detail="download_primary:invalid_provider_result_url")
    failure=public_media_failure(row)
    assert failure["failed_phase"]=="collection" and not failure["retryable"]
    assert "下载地址" in failure["error_message"] and "无需重新生成" in failure["error_guidance"]
    row.error_detail+=" private"
    other=public_media_failure(row)
    assert other["failed_phase"]=="validation" and "private" not in str(other)
    assert other["troubleshooting_id"]==failure["troubleshooting_id"]
