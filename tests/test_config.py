from sandbox_harness.common.configuration.config import (
    Settings,sandbox_duration,validate_service_settings)
import pytest
from sandbox_harness.common.models.model_routes import (ModelRoutes)


def test_opensandbox_environment_contract(monkeypatch):
    monkeypatch.setenv("SANDBOX_HARNESS_OPENSANDBOX_URL", "http://opensandbox:8080")
    monkeypatch.setenv("SANDBOX_HARNESS_OPENSANDBOX_API_KEY", "secret-key")

    settings = Settings(_env_file=None)

    assert settings.opensandbox_url == "http://opensandbox:8080"
    assert settings.opensandbox_api_key == "secret-key"


def test_internal_task_clients_require_secrets_and_https_webhooks():
    valid = Settings(_env_file=None, backend="fake", internal_task_clients={"billing.worker": {
        "appkey": "a" * 32, "network_access": "public"}}, internal_task_webhooks={
        "billing.worker":{"webhook_url":"https://business.test/task-events",
                          "webhook_secret":"b" * 32}})
    validate_service_settings(valid)
    for clients in ({"bad/id": {"appkey": "a" * 32}},
            {"app": {"appkey": "short"}},
            {"app": {"appkey": "a" * 32, "network_access": "all"}}):
        with pytest.raises(ValueError, match="internal_task_client_invalid"):
            validate_service_settings(Settings(_env_file=None, backend="fake", internal_task_clients=clients))
    for webhooks in ({"bad/id":{"webhook_url":"https://business.test/events",
                                 "webhook_secret":"b"*32}},
            {"app":{"webhook_url":"http://business.test/events","webhook_secret":"b"*32}},
            {"app":{"webhook_url":"https://business.test/events","webhook_secret":"short"}}):
        with pytest.raises(ValueError,match="internal_task_webhook_invalid"):
            validate_service_settings(Settings(_env_file=None,backend="fake",
                internal_task_webhooks=webhooks))


def test_aliyun_sandbox_environment_contract(monkeypatch):
    monkeypatch.setenv("SANDBOX_HARNESS_BACKEND", "aliyun")
    monkeypatch.setenv("SANDBOX_HARNESS_ALIYUN_SANDBOX_API_KEY", "e2b_test")
    monkeypatch.setenv("SANDBOX_HARNESS_ALIYUN_SANDBOX_API_URL", "https://api.sandbox.test")
    monkeypatch.setenv("SANDBOX_HARNESS_ALIYUN_SANDBOX_DOMAIN", "sandbox.test")

    settings=Settings(_env_file=None)

    assert settings.backend=="aliyun"
    assert settings.aliyun_sandbox_api_key=="e2b_test"
    assert settings.aliyun_sandbox_api_url=="https://api.sandbox.test"
    assert settings.aliyun_sandbox_domain=="sandbox.test"
    assert settings.aliyun_sandbox_data_domain==""


def test_aliyun_private_data_domain_is_explicit_and_bounded():
    value=Settings(_env_file=None,aliyun_sandbox_data_domain=
        "cn-shanghai-vpc.sandbox.aliyuncs.com")
    assert value.aliyun_sandbox_data_domain.endswith("-vpc.sandbox.aliyuncs.com")
    for domain in ("https://private.example", "evil.example", "cn-shanghai-vpc.sandbox.aliyuncs.com/path"):
        with pytest.raises(ValueError):
            Settings(_env_file=None,aliyun_sandbox_data_domain=domain)


def test_sandbox_lifetimes_can_be_overridden_per_provider(monkeypatch):
    monkeypatch.setenv("SANDBOX_HARNESS_ALIYUN_SANDBOX_TIMEOUT_SECONDS","7200")
    settings=Settings(_env_file=None,aliyun_session_keepalive_seconds=0,
        aliyun_sandbox_control_ttl_seconds=1800,
        aliyun_sandbox_port_grant_ttl_seconds=600,
        opensandbox_sandbox_timeout_seconds=1800,
        opensandbox_session_keepalive_seconds=300,
        opensandbox_sandbox_control_ttl_seconds=900,
        opensandbox_sandbox_port_grant_ttl_seconds=120)
    expected={
        "aliyun":(7200,0,1800,600),
        "opensandbox":(1800,300,900,120),
        "fake":(3600,900,3000,3000),
    }
    fields=("sandbox_timeout_seconds","session_keepalive_seconds",
        "sandbox_control_ttl_seconds","sandbox_port_grant_ttl_seconds")
    for provider,values in expected.items():
        assert tuple(sandbox_duration(settings,provider,field) for field in fields)==values
    with pytest.raises(ValueError,match="sandbox_duration_field_invalid"):
        sandbox_duration(settings,"aliyun","turn_lease_seconds")
    for field,value in (("aliyun_sandbox_timeout_seconds",59),
            ("opensandbox_session_keepalive_seconds",3601),
            ("aliyun_sandbox_control_ttl_seconds",299),
            ("opensandbox_sandbox_port_grant_ttl_seconds",86401)):
        with pytest.raises(ValueError):Settings(_env_file=None,**{field:value})


def test_sandbox_renewal_timing_is_provider_specific_and_validated():
    settings=Settings(_env_file=None,backend="fake",aliyun_sandbox_timeout_seconds=1800,
        aliyun_sandbox_renew_interval_seconds=120,
        aliyun_sandbox_renew_before_expiry_seconds=600,
        aliyun_sandbox_expiry_safety_seconds=180,
        aliyun_session_keepalive_seconds=120,
        aliyun_sandbox_control_ttl_seconds=1500,
        aliyun_sandbox_port_grant_ttl_seconds=1200)
    assert (sandbox_duration(settings,"aliyun","sandbox_renew_interval_seconds"),
        sandbox_duration(settings,"aliyun","sandbox_renew_before_expiry_seconds"))==(120,600)
    assert (sandbox_duration(settings,"opensandbox","sandbox_renew_interval_seconds"),
        sandbox_duration(settings,"opensandbox","sandbox_renew_before_expiry_seconds"))==(300,1800)
    validate_service_settings(settings)
    for values in (
        {"sandbox_renew_interval_seconds":1800},
        {"aliyun_sandbox_renew_interval_seconds":900},
        {"aliyun_sandbox_renew_before_expiry_seconds":1800},
    ):
        with pytest.raises(ValueError,match="sandbox_renew_timing_invalid"):
            validate_service_settings(Settings(_env_file=None,backend="fake",
                aliyun_sandbox_timeout_seconds=1800,**values))


def test_sandbox_lifetimes_require_provider_cleanup_safety_windows():
    settings=Settings(_env_file=None,backend='fake')
    assert settings.sandbox_expiry_safety_seconds==300
    assert sandbox_duration(settings,'aliyun','sandbox_expiry_safety_seconds')==300
    validate_service_settings(settings)
    valid=Settings(_env_file=None,backend='fake',aliyun_sandbox_timeout_seconds=1800,
        aliyun_sandbox_renew_interval_seconds=120,
        aliyun_sandbox_renew_before_expiry_seconds=600,
        aliyun_sandbox_expiry_safety_seconds=180,
        aliyun_session_keepalive_seconds=120,
        aliyun_sandbox_control_ttl_seconds=1500,
        aliyun_sandbox_port_grant_ttl_seconds=1200)
    validate_service_settings(valid)
    for values,code in (
        ({'aliyun_sandbox_expiry_safety_seconds':119},'sandbox_expiry_safety_invalid'),
        ({'aliyun_sandbox_expiry_safety_seconds':600},'sandbox_expiry_safety_invalid'),
        ({'aliyun_session_keepalive_seconds':1621},'sandbox_keepalive_timing_invalid'),
        ({'aliyun_sandbox_control_ttl_seconds':1621},'sandbox_control_timing_invalid'),
        ({'aliyun_sandbox_port_grant_ttl_seconds':1501},'sandbox_port_grant_timing_invalid'),
    ):
        with pytest.raises(ValueError,match=code):
            validate_service_settings(valid.model_copy(update=values))
    with pytest.raises(ValueError,match='sandbox_terminal_ticket_timing_invalid'):
        validate_service_settings(Settings(_env_file=None,backend='fake',
            sandbox_control_ttl_seconds=300,sandbox_port_grant_ttl_seconds=299,
            sandbox_terminal_ticket_seconds=300))


def test_worker_lease_and_recovery_timings_are_ordered():
    validate_service_settings(Settings(_env_file=None,backend='fake'))
    for values,code in (
        ({'turn_heartbeat_seconds':30,'turn_lease_seconds':30},'turn_lease_timing_invalid'),
        ({'job_node_heartbeat_seconds':60,'job_lease_seconds':60},'job_lease_timing_invalid'),
        ({'allocation_lease_seconds':90,'allocation_recovery_seconds':90},
            'allocation_recovery_timing_invalid'),
        ({'allocation_recovery_seconds':300,'allocation_provision_ttl_seconds':300},
            'allocation_recovery_timing_invalid'),
    ):
        with pytest.raises(ValueError,match=code):
            validate_service_settings(Settings(_env_file=None,backend='fake',**values))


def test_checkpoint_download_concurrency_is_bounded():
    assert Settings(_env_file=None).runtime_checkpoint_download_concurrency==4
    assert Settings(_env_file=None).runtime_checkpoint_download_timeout_seconds==900
    assert Settings(_env_file=None,runtime_checkpoint_download_concurrency=1
        ).runtime_checkpoint_download_concurrency==1
    for value in (0,17):
        with pytest.raises(ValueError):
            Settings(_env_file=None,runtime_checkpoint_download_concurrency=value)
    for value in (59,7201):
        with pytest.raises(ValueError):
            Settings(_env_file=None,runtime_checkpoint_download_timeout_seconds=value)


def test_job_claim_fallback_poll_is_configurable_and_defaults_to_fifteen_seconds():
    settings=Settings(_env_file=None)
    assert settings.job_claim_poll_seconds==15
    assert settings.job_status_poll_seconds==1
    assert settings.job_allocation_poll_seconds==1
    assert Settings(_env_file=None,job_claim_poll_seconds=30).job_claim_poll_seconds==30


def test_sandbox_cleanup_retry_interval_is_configurable_and_bounded():
    assert Settings(_env_file=None).sandbox_cleanup_retry_seconds==1
    assert Settings(_env_file=None,sandbox_cleanup_retry_seconds=.25
        ).sandbox_cleanup_retry_seconds==.25
    for value in (.01,61):
        with pytest.raises(ValueError):Settings(_env_file=None,
            sandbox_cleanup_retry_seconds=value)
    for field,values in (("job_claim_poll_seconds",(0,301)),
            ("job_status_poll_seconds",(0,61)),("job_allocation_poll_seconds",(0,61))):
        for value in values:
            with pytest.raises(ValueError):Settings(_env_file=None,**{field:value})


def test_public_proxy_policy_lists_load_from_json_environment(monkeypatch):
    monkeypatch.setenv("SANDBOX_HARNESS_PUBLIC_PROXY_ALLOWLIST", '["example.com","*.example.net"]')
    monkeypatch.setenv("SANDBOX_HARNESS_PUBLIC_PROXY_DENYLIST", '["blocked.example.com","203.0.113.0/24"]')
    settings = Settings(_env_file=None)
    assert settings.public_proxy_allowlist == ["example.com", "*.example.net"]
    assert settings.public_proxy_denylist == ["blocked.example.com", "203.0.113.0/24"]


def test_model_routes_allow_distinct_upstreams_and_credential_references(monkeypatch):
    monkeypatch.setenv("CODEX_FAST_KEY", "fast-secret")
    settings = Settings(_env_file=None, upstream_codex="http://default.example",
        model_routes_json='{"codex/gpt-6-sol":{"base_url":"http://fast.example/v1","credential_env":"CODEX_FAST_KEY"}}')
    routes = ModelRoutes(settings)
    assert routes.resolve("codex", "gpt-6-sol").base_url == "http://fast.example/v1"
    assert routes.resolve("codex", "gpt-6-sol").credential == "fast-secret"
    assert routes.resolve("codex", "gpt-6-astra").base_url == "http://default.example"
    assert routes.configured_models("codex") == ["gpt-6-sol"]


def test_origin_claude_uses_its_model_specific_credential(monkeypatch):
    monkeypatch.setenv("ORIGIN_CLAUDE_KEY","origin-secret")
    settings=Settings(_env_file=None,upstream_claude="http://default.example/v1",
        model_routes_json='{"claude/origin/claude-opus-5-5":{"base_url":'
            '"http://default.example/v1","credential_env":"ORIGIN_CLAUDE_KEY"}}')
    route=ModelRoutes(settings).resolve("claude","origin/claude-opus-5-5")
    assert route.base_url=="http://default.example/v1" and route.credential=="origin-secret"


@pytest.mark.parametrize("field",["upstream_codex","upstream_claude","upstream_deepseek"])
@pytest.mark.parametrize("value",[
    "not-a-url","ftp://models.example/v1","https:///missing-host",
    "https://user:secret@models.example/v1","https://models.example/v1?query=1",
    "https://models.example/v1#fragment",
])
def test_default_model_routes_reject_malformed_urls(field,value):
    with pytest.raises(ValueError,match="model route base URL"):
        ModelRoutes(Settings(_env_file=None,**{field:value}))


def test_default_model_routes_allow_empty_and_normalize_trailing_path():
    routes=ModelRoutes(Settings(_env_file=None,upstream_codex="https://models.example/api/v1///",
        upstream_claude="",upstream_deepseek=""))
    assert routes.default("codex").base_url=="https://models.example/api/v1"
    assert routes.default("claude").base_url==""


def test_opensandbox_rejects_development_signing_secrets():
    with pytest.raises(ValueError,match="Production sandbox deployment"):
        validate_service_settings(Settings(_env_file=None, backend="opensandbox"))
    validate_service_settings(Settings(_env_file=None, backend="fake"))
def test_public_proxy_connect_timeout_is_bounded():
    from pydantic import ValidationError
    from sandbox_harness.common.configuration.config import (Settings)
    assert Settings(backend='fake').public_proxy_connect_timeout_seconds==10
    for value in (0,61):
        with pytest.raises(ValidationError):
            Settings(backend='fake',public_proxy_connect_timeout_seconds=value)


def test_model_body_budget_is_separately_configurable_and_bounded(monkeypatch):
    monkeypatch.setenv('SANDBOX_HARNESS_GATEWAY_MODEL_REQUEST_MAX_BYTES','33554432')
    settings=Settings(_env_file=None)
    assert settings.gateway_model_request_max_bytes==32*1024*1024
    assert settings.gateway_request_max_bytes==16*1024*1024
    for value in (1023,64*1024*1024+1):
        with pytest.raises(ValueError):Settings(_env_file=None,gateway_model_request_max_bytes=value)


def test_stream_flush_intervals_are_shared_configurable_and_bounded():
    settings=Settings(_env_file=None)
    assert settings.stream_live_publish_seconds==.3
    assert settings.stream_persist_seconds==5
    assert Settings(_env_file=None,stream_live_publish_seconds=.5,
        stream_persist_seconds=9).stream_persist_seconds==9
    for field,value in (('stream_live_publish_seconds',.01),('stream_persist_seconds',.1)):
        with pytest.raises(ValueError):Settings(_env_file=None,**{field:value})


def test_project_file_materialization_concurrency_is_configurable_and_bounded():
    assert Settings(_env_file=None).runtime_project_file_concurrency==2
    assert Settings(_env_file=None,runtime_project_file_concurrency=1).runtime_project_file_concurrency==1
    for value in (0,5):
        with pytest.raises(ValueError):
            Settings(_env_file=None,runtime_project_file_concurrency=value)


def test_lazy_project_file_settings_are_provider_neutral_and_bounded():
    settings=Settings(_env_file=None)
    assert settings.runtime_projectfs_enabled is True
    assert settings.runtime_projectfs_cache_max_bytes==4*1024*1024*1024
    assert settings.runtime_projectfs_fetch_timeout_seconds==300
    assert settings.runtime_projectfs_mount_timeout_seconds==10
    assert settings.runtime_projectfs_eager_fallback_enabled is True
    assert Settings(_env_file=None,runtime_projectfs_enabled=False,
        runtime_projectfs_eager_fallback_enabled=False).runtime_projectfs_enabled is False
    for field,value in (("runtime_projectfs_cache_max_bytes",1024),
            ("runtime_projectfs_fetch_timeout_seconds",1),
            ("runtime_projectfs_mount_timeout_seconds",0)):
        with pytest.raises(ValueError):Settings(_env_file=None,**{field:value})


def test_runtime_stderr_log_budget_allows_disable_and_negative_maximum():
    from pydantic import ValidationError
    assert Settings(_env_file=None).runtime_stderr_log_max_bytes==1024
    assert Settings(_env_file=None,runtime_stderr_log_max_bytes=0).runtime_stderr_log_max_bytes==0
    assert Settings(_env_file=None,runtime_stderr_log_max_bytes=-1).runtime_stderr_log_max_bytes==-1
    with pytest.raises(ValidationError):
        Settings(_env_file=None,runtime_stderr_log_max_bytes=1024*1024+1)


def test_handoff_retry_budget_is_configurable_and_bounded():
    settings = Settings(_env_file=None, handoff_delivery_max_attempts=3,
        handoff_delivery_max_age_seconds=45)
    assert settings.handoff_options == {
        "handoff_max_attempts": 3,
        "handoff_max_age_seconds": 45,
    }
    with pytest.raises(ValueError):
        Settings(_env_file=None, handoff_delivery_max_attempts=0)
    with pytest.raises(ValueError):
        Settings(_env_file=None, handoff_delivery_max_age_seconds=0)


def test_gateway_signing_keyring_requires_distinct_bounded_ids():
    current=Settings(_env_file=None,gateway_signing_key="n"*32,
        gateway_signing_key_id="next",gateway_previous_signing_key="o"*32,
        gateway_previous_signing_key_id="old")
    validate_service_settings(current.model_copy(update={"backend":"fake"}))
    assert current.gateway_previous_signing_keys=={"old":"o"*32}
    with pytest.raises(ValueError,match="distinct"):
        validate_service_settings(current.model_copy(update={
            "gateway_previous_signing_key_id":"next","backend":"fake"}))
    with pytest.raises(ValueError,match="too short"):
        validate_service_settings(current.model_copy(update={
            "gateway_previous_signing_key":"short","backend":"fake"}))


def test_production_real_sandbox_requires_https_gateway(tmp_path):
    value=Settings(_env_file=None,backend="opensandbox",deployment_environment="production",
        gateway_url="http://gateway.internal",gateway_signing_key="g"*32,
        gateway_control_key="c"*32,session_signing_key="s"*32,
        runtime_bundle_digest="a"*64,runtime_code_bundle_digest="b"*64,
        job_catalog_digest="c"*64,profile_catalog_digest="d"*64,
        runtime_bundle_dir=tmp_path,runtime_code_bundle_dir=tmp_path)
    (tmp_path/("a"*64+".tar")).write_bytes(b"runtime")
    (tmp_path/("b"*64+".tar")).write_bytes(b"code")
    with pytest.raises(ValueError,match="HTTPS"):
        validate_service_settings(value)
    validate_service_settings(value.model_copy(update={"gateway_url":"https://gateway.example"}))
