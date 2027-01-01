from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.configuration.databases import DatabaseSettings
from sandbox_harness.common.configuration.reference import model_configuration
from updream_task_client.app import ClientSettings
from sandbox_harness.services.reference_service.main import ServiceSettings as ReferenceSettings


def test_every_loaded_configuration_has_a_renderable_purpose():
    for model in (Settings,DatabaseSettings,ClientSettings,ReferenceSettings):
        rows=model_configuration(model)
        assert len(rows)==len(model.model_fields)
        assert all(row["environment"].startswith("SANDBOX_HARNESS_") for row in rows)
        assert all(row["purpose"].strip() and row["default"] is not ... for row in rows)


def test_hardening_configuration_has_explicit_human_descriptions():
    names={"service_instance_count","database_pool_size","api_read_global_concurrency",
        "api_task_create_global_concurrency","api_upload_global_concurrency",
        "internal_task_queue_global_limit","internal_task_queue_owner_limit",
        "task_projection_redis_url","internal_task_nonce_redis_url",
        "task_retention_scan_seconds","task_poll_hidden_max_milliseconds"}
    assert all(Settings.model_fields[name].description for name in names)
