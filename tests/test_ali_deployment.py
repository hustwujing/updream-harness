import importlib.util
import pwd
import stat
import sys
from pathlib import Path
import json

import pytest


ROOT=Path(__file__).resolve().parents[1]
ALI_ROOT=Path("/data/wujing02/sandbox-harness-platform-parallel-ali")


def load(name: str, path: Path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ali_identity_matrix_is_disjoint_from_parallel():
    identity=load("ali_identity",ROOT/"deploy/ali/identity.py")
    assert identity.ROOT==ALI_ROOT
    assert identity.BRANCH=="sandbox-harness-platform-parallel-ali"
    assert identity.DATA_ROOT==ALI_ROOT/".data"
    assert identity.PORTS=={"api":24767,"api_1":24769,"task_client":24768,"task_client_1":24770,
        "postgres":28433,"gateway":29882,"proxy":29883,"gpu_scheduler":8913}
    assert identity.POSTGRES_IDENTITY=="sandbox_harness_parallel_ali"
    assert identity.NAMESPACE=="sandbox-harness-platform-parallel-ali-wujing02"
    assert identity.REDIS_PREFIX=="sandbox-harness-platform-parallel-ali-wujing02:"
    assert identity.OBJECT_PREFIX=="sandbox-harness-platform-parallel-ali-wujing02/"
    assert identity.MEDIA_REFERENCE_PREFIX=="aniforge/wujing02"
    assert identity.REGISTRY_PREFIX=="127.0.0.1:25001/sandbox-harness-platform-parallel-ali-wujing02"
    assert not {24767,24768,28433,29882,29883}&{24766,28432,29880,29881}


def test_ali_environment_regenerates_service_secrets_and_isolates_paths():
    configure=load("ali_configure",ROOT/"deploy/ali/configure.py")
    source={
        "SANDBOX_HARNESS_UPSTREAM_CODEX":"https://provider.example/v1",
        "SANDBOX_HARNESS_UPSTREAM_CODEX_KEY":"shared-provider-key",
        "SANDBOX_HARNESS_MODEL_ROUTES_JSON":'[{"model":"test"}]',
        "SANDBOX_HARNESS_OPENSANDBOX_API_KEY":"shared-opensandbox-key",
        "SANDBOX_HARNESS_ALIYUN_SANDBOX_API_KEY":"shared-aliyun-key",
        "SANDBOX_HARNESS_ALIYUN_SANDBOX_API_URL":"https://api.cn-shanghai.sandbox.aliyuncs.com",
        "SANDBOX_HARNESS_ALIYUN_SANDBOX_DOMAIN":"cn-shanghai.sandbox.aliyuncs.com",
        "SANDBOX_HARNESS_ALIYUN_SANDBOX_DATA_DOMAIN":"cn-shanghai-vpc.sandbox.aliyuncs.com",
        "SANDBOX_HARNESS_SESSION_SIGNING_KEY":"source-session-secret",
        "SANDBOX_HARNESS_GATEWAY_SIGNING_KEY":"source-gateway-secret",
        "SANDBOX_HARNESS_DATABASE_URL":"postgresql+asyncpg://source:secret@127.0.0.1:28432/source",
        "SANDBOX_HARNESS_DATA_ROOT":"/data2/wujing03/sandbox-harness-platform-parallel/.data",
    }
    tokens=iter(("db-secret","gateway-secret","control-secret","session-secret","gpu-secret","task-client-secret"))
    source["SANDBOX_HARNESS_MAX_ATTACHMENT_COUNT"]="18"
    values=configure.build_environment(source,token=lambda:next(tokens))
    assert values["SANDBOX_HARNESS_MAX_ATTACHMENT_COUNT"]=="18"
    assert values["SANDBOX_HARNESS_BACKEND"]=="opensandbox"
    assert values["SANDBOX_HARNESS_DATA_ROOT"]==str(ALI_ROOT/".data")
    assert values["SANDBOX_HARNESS_NAMESPACE"]=="sandbox-harness-platform-parallel-ali-wujing02"
    assert values["SANDBOX_HARNESS_REDIS_PREFIX"]=="sandbox-harness-platform-parallel-ali-wujing02:"
    assert values["SANDBOX_HARNESS_OBJECT_PREFIX"]=="sandbox-harness-platform-parallel-ali-wujing02/"
    assert values["SANDBOX_HARNESS_MEDIA_REFERENCE_PREFIX"]=="aniforge/wujing02"
    assert values["SANDBOX_HARNESS_MODEL_CATALOG_SNAPSHOT_PATH"]==str(
        ALI_ROOT/".data/catalogs/model-catalog.json")
    assert values["SANDBOX_HARNESS_LOG_DIR"]==str(ALI_ROOT/".data/logs")
    assert values["SANDBOX_HARNESS_SERVICE_LOG_DIR"]==str(ALI_ROOT/".data/service-logs")
    assert values["SANDBOX_HARNESS_DIAGNOSTIC_DIR"]==str(ALI_ROOT/".data/diagnostics")
    assert "SANDBOX_HARNESS_DATABASE_URL" not in values
    assert "@127.0.0.1:28433/postgres" in values["SANDBOX_HARNESS_ADMIN_DATABASE_URL"]
    assert values["SANDBOX_HARNESS_SESSION_SIGNING_KEY"]=="session-secret"
    assert values["SANDBOX_HARNESS_GATEWAY_SIGNING_KEY"]=="gateway-secret"
    assert values["SANDBOX_HARNESS_GPU_SCHEDULER_TOKEN"]=="gpu-secret"
    assert values["SANDBOX_HARNESS_GPU_SCHEDULER_ENABLED"]=="true"
    assert values["SANDBOX_HARNESS_TASK_PROJECTION_ENABLED"]=="true"
    assert values["SANDBOX_HARNESS_TASK_CLIENT_APPKEY"]=="task-client-secret"
    assert "task-client-secret" in values["SANDBOX_HARNESS_INTERNAL_TASK_CLIENTS"]
    assert values["SANDBOX_HARNESS_UPSTREAM_CODEX_KEY"]=="shared-provider-key"
    assert values["SANDBOX_HARNESS_OPENSANDBOX_API_KEY"]=="shared-opensandbox-key"
    assert values["SANDBOX_HARNESS_ALIYUN_SANDBOX_API_KEY"]=="shared-aliyun-key"
    assert values["SANDBOX_HARNESS_ALIYUN_SANDBOX_API_URL"].startswith("https://api.cn-shanghai")
    assert values["SANDBOX_HARNESS_ALIYUN_SANDBOX_DATA_DOMAIN"]=="cn-shanghai-vpc.sandbox.aliyuncs.com"
    assert values["SANDBOX_HARNESS_ALIYUN_SANDBOX_GATEWAY_URL"]=="http://10.194.49.8:29882"
    assert values["SANDBOX_HARNESS_ALIYUN_SANDBOX_PROXY_URL"]=="http://10.194.49.8:29883"
    assert "sandbox-harness-platform-parallel/.data" not in "\n".join(values.values())


def test_ali_configurator_has_fail_closed_preflights():
    source=(ROOT/"deploy/ali/configure.py").read_text()
    for contract in ("unexpected_checkout","unexpected_branch","port_in_use",
                     "path_outside_deployment_root","digest_mismatch","--check-only","--force"):
        assert contract in source
    assert "SHARED_KEYS" in source
    assert "source.items()" not in source
    assert 'DATA_ROOT/"logs"' in source
    assert 'DATA_ROOT/"diagnostics"' in source
    assert 'DATA_ROOT/"image-decompose"' in source


def test_ali_configurator_provisions_private_preview_cache(tmp_path,monkeypatch):
    configure=load("ali_configure_preview",ROOT/"deploy/ali/configure.py")
    source_env=tmp_path/"source.env";source_env.write_text("")
    monkeypatch.setattr(configure,"DATA_ROOT",tmp_path/"data")
    monkeypatch.setattr(configure,"ensure_checkout",lambda:None)
    monkeypatch.setattr(sys,"argv",["configure.py","--source-env",str(source_env),"--allow-running"])
    configure.main()
    preview=configure.DATA_ROOT/"preview-cache";metadata=preview.stat()
    assert preview.is_dir()
    assert metadata.st_uid==pwd.getpwnam("sandbox-harness").pw_uid
    assert stat.S_IMODE(metadata.st_mode)==0o700


def test_ali_configurator_keeps_root_controlled_staging_private(tmp_path,monkeypatch):
    configure=load("ali_configure_controlled",ROOT/"deploy/ali/configure.py")
    source_env=tmp_path/"source.env";source_env.write_text("")
    monkeypatch.setattr(configure,"DATA_ROOT",tmp_path/"data")
    monkeypatch.setattr(configure,"ensure_checkout",lambda:None)
    monkeypatch.setattr(sys,"argv",["configure.py","--source-env",str(source_env),"--allow-running"])
    configure.main()
    for path in (configure.DATA_ROOT/"controlled-operations",
                 configure.DATA_ROOT/"controlled-gpu-probes",
                 configure.DATA_ROOT/"tmp/controlled-job-artifacts"):
        metadata=path.stat()
        assert metadata.st_uid==0 and metadata.st_gid==0
        assert stat.S_IMODE(metadata.st_mode)==0o700


def test_ali_postgresql_scripts_use_dedicated_cluster_under_data2():
    initializer=(ROOT/"deploy/ali/init-postgresql.sh").read_text()
    starter=(ROOT/"deploy/ali/postgresql-start.sh").read_text()
    combined=initializer+starter
    assert "127.0.0.1:28433" in initializer
    assert "sandbox_harness_parallel_ali" in initializer
    assert ".data/postgresql" in combined
    assert ".data/postgresql/run" in combined
    assert ".data/postgresql/postgresql.log" in starter
    assert "/usr/lib/postgresql/16/bin/initdb" in initializer
    assert "/usr/lib/postgresql/16/bin/postgres" in starter
    for forbidden in ("28432","sandbox_harness_parallel ","/var/lib/postgresql","/var/log","mktemp /tmp"):
        assert forbidden not in combined


def test_ali_postgresql_initializer_validates_exact_environment_identity():
    source=(ROOT/"deploy/ali/init-postgresql.sh").read_text()
    assert "SANDBOX_HARNESS_ADMIN_DATABASE_URL" in source
    assert "database-admin.env" in source
    assert "@127.0.0.1:28433/postgres" in source
    assert "createdb" not in source
    assert "unexpected_project_root" in source
    assert "run as root" in source


def test_ali_runtime_database_roles_have_no_ddl_authority():
    source=(ROOT/"deploy/ali/harden-database-roles.py").read_text()
    for contract in ("REASSIGN OWNED BY","ALTER SCHEMA public OWNER TO",
                     "REVOKE CREATE ON SCHEMA public","GRANT USAGE ON SCHEMA public",
                     "GRANT SELECT,INSERT,UPDATE,DELETE","database-migration.env"):
        assert contract in source
    configurator=(ROOT/"deploy/ali/configure.py").read_text()
    assert 'values.pop("SANDBOX_HARNESS_ADMIN_DATABASE_URL")' in configurator
    assert 'database-admin.env' in configurator


def test_aliyun_provider_release_overlay_is_complete_and_immutable():
    value=json.loads((ROOT/"deploy/ali/provider-releases.json").read_text())
    assert value["schema_version"]==1 and value["provider"]=="aliyun"
    assert set(value["profiles"])=={
        "primary-full-cpu","general-cpu","office","web-browser","data-analysis","media-cpu"}
    for releases in value["profiles"].values():
        assert set(releases)=={"codex","claude","deepseek"}
        for release in releases.values():
            assert len(release["ref"])==20
            assert release["revision"].startswith("sha256:") and len(release["revision"])==71
            assert len(release["artifact_digest"])==64


def test_aliyun_runtime_template_publisher_requires_storage_clients():
    top=load("provider_release_publisher",
        ROOT/"runtime/publish_provider_releases.py")
    assert top.load_publisher("aliyun").provider=="aliyun"
    top_source=(ROOT/"runtime/publish_provider_releases.py").read_text()
    assert "install_storage_clients" not in top_source
    assert "ACR_INSTANCE_ID" not in top_source and "VPC_ID" not in top_source
    publisher=load("ali_template_publisher",
        ROOT/"deploy/ali/publish-runtime-templates.py")
    from alibabacloud_sandbox20260820 import models
    request=publisher.build_request(models,"primary-full-cpu","codex",
        "e4ecdaec5df7-r2","e4ecdaec5df7")
    assert request.body.build_config.install_storage_clients is True
    assert request.body.runtime_config.sandbox_config.generation==2
    assert request.body.runtime_config.sandbox_config.registry_type=="acree"
    assert request.body.runtime_config.sandbox_config.image.endswith(
        ":primary-full-cpu-codex-e4ecdaec5df7")
    assert callable(publisher.publisher().verify)


def test_ali_network_rule_is_disjoint_from_parallel_gateway():
    source=(ROOT/"deploy/ali/network-rule.sh").read_text()
    assert "29882:29883" in source
    assert "sandbox-harness-parallel-ali-gateway" in source
    assert "sandbox-harness-parallel-gateway" not in source
    assert "29880:29881" not in source
    assert "sandbox-agent-net" in source


def test_ali_transient_service_graph_is_complete_and_root_partition_free():
    start=(ROOT/"deploy/ali/start.sh").read_text()
    stop=(ROOT/"deploy/ali/stop.sh").read_text()
    status=(ROOT/"deploy/ali/status.sh").read_text()
    runner=(ROOT/"deploy/ali/run-service.sh").read_text()
    combined=start+stop+status+runner
    for service in ("postgresql","network","sandbox-gateway-opensandbox","sandbox-gateway-aliyun",
                    "gpu-scheduler","image-inference","job-worker","controlled-worker",
                    "media-worker","site-worker","platform-worker","task-projector",
                    "task-client","api"):
        assert f"sandbox-harness-parallel-ali-{service}" in combined
    assert "systemd-run" in start and "--collect" in start
    assert 'load_state=$(systemctl show -p LoadState --value "$unit.service"' in start
    assert '[[ -n "$load_state" && "$load_state" != not-found ]]' in start
    assert '--property=TimeoutStopSec="$stop_timeout"' in start
    assert 'systemctl restart "$unit.service"' in start
    gateway_positions=(start.index("ali-sandbox-gateway-opensandbox"),start.index("ali-sandbox-gateway-aliyun"))
    assert start.index("ali-postgresql")<start.index("ali-network")<min(gateway_positions)
    assert max(gateway_positions)<start.index("ali-job-worker")<start.index("ali-api")
    assert max(gateway_positions)<start.index("ali-gpu-scheduler")<start.index("ali-image-inference")
    assert "/etc/systemd" not in combined
    assert "systemctl enable" not in combined
    assert "/data/wujing02/sandbox-harness-platform-parallel-ali" in combined
    assert "stop_units" in stop and "network-rule.sh" in stop and " remove" in stop


def test_ali_image_decompose_service_is_materialized_under_data2():
    source=(ROOT/"deploy/ali/materialize-image-decompose.sh").read_text()
    assert 'target="$root/.data/services/image-layered"' in source
    assert "/data/wujing02/sandbox-harness-platform-parallel-ali" in source
    assert "source_root=/data/wujing03/image-layered" in source
    assert 'model_source="$source_root/models"' in source
    assert "image-inference-overlay-requirements.txt" in source
    assert '"$target/python-packages"' in source
    assert "ln -s" in source and "models" in source
    assert 'media_core_source=/data/wujing03/media-foundation-core/media_core' in source
    assert '"$media_core_source" "$target/"' in source
    assert "runtime" in source and "sandbox-harness" in source
    assert "unexpected_project_root" in source


def test_image_inference_launch_requires_selected_external_release():
    runner=(ROOT/"deploy/ali/run-service.sh").read_text()
    start=(ROOT/"deploy/ali/start.sh").read_text()
    assert '.data/release-tools/image_inference_release.py' in runner
    assert 'image_inference_release.py" resolve' in runner
    assert 'command=("$image_python" -m uvicorn' in runner
    assert "image_inference_release" in start
    assert 'PYTHONPATH="$service_root/python-packages:$service_root"' in runner


def test_ali_service_runner_uses_only_ali_environment_and_logs():
    source=(ROOT/"deploy/ali/run-service.sh").read_text()
    assert ".data/config/platform.env" in source
    assert ".data/service-logs" in source
    assert "SANDBOX_HARNESS_SERVICE_LOG_DIR" in source
    assert "SANDBOX_HARNESS_SERVICE_LOG_FILE_TEMPLATE" in source
    assert "service_log_directory_outside_data_root" in source
    assert "invalid_service_log_filename_template" in source
    assert 'log_file=${log_template//\\{component\\}/$component}' in source
    assert "sandbox-harness-platform-parallel/.data" not in source
    assert "/data/wujing03/media-foundation-core" not in source
    assert 'export PYTHONPATH="$service_root/python-packages:$service_root"' in source
    assert "unexpected_project_root" in source
    assert '.data/release-tools/service_release.py' in source
    assert 'sandbox-gateway-opensandbox)' in source and 'SANDBOX_HARNESS_GATEWAY_BIND_HOST="172.31.0.1"' in source
    assert 'sandbox-gateway-aliyun)' in source and 'SANDBOX_HARNESS_GATEWAY_BIND_HOST="10.194.49.8"' in source
    assert 'opensandbox) provider_gateway_host="172.31.0.1"' in source
    assert 'aliyun) provider_gateway_host="10.194.49.8"' in source
    assert 'SANDBOX_HARNESS_GATEWAY_URL="http://${provider_gateway_host}:${SANDBOX_HARNESS_GATEWAY_BIND_PORT}"' in source
    assert "tools/service_release.py" in source and "service-current" not in source
    assert "SANDBOX_HARNESS_RELEASE_DIGEST" in source
    assert 'SANDBOX_HARNESS_RELEASE=${release[3]}' in source
    assert 'export PYTHONPATH=${release[1]}' in source
    assert 'SANDBOX_HARNESS_JOB_CATALOG_PATH="$SANDBOX_HARNESS_RESOURCE_ROOT' not in source
    assert 'SANDBOX_HARNESS_PROFILE_CATALOG_PATH="$SANDBOX_HARNESS_RESOURCE_ROOT' not in source
    assert '"$root/.venv/bin/sandbox-harness' not in source
    assert "0.0.0.0" not in source


def test_ali_service_runner_limits_database_credentials_per_component():
    source=(ROOT/"deploy/ali/run-service.sh").read_text()
    assert "restrict_database_credentials" in source
    assert "unset SANDBOX_HARNESS_ADMIN_DATABASE_URL SANDBOX_HARNESS_DATABASE_URL" in source
    for value in ("SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL",
                  "SANDBOX_HARNESS_CORE_DATABASE_URL",
                  "SANDBOX_HARNESS_MEDIA_DATABASE_URL",
                  "SANDBOX_HARNESS_SITES_DATABASE_URL"):
        assert source.count("unset "+value)>=1
    for component in ("api)","sandbox-gateway-opensandbox|sandbox-gateway-aliyun)",
                      "job-worker)","allocation-worker|controlled-worker)",
                      "media-worker)","site-worker)","image-inference)","gpu-scheduler)"):
        assert component in source
    assert "SANDBOX_HARNESS_GPU_DATABASE_URL" in source
    assert 'if [[ "$service_component" != api ]]; then' in source
    assert "unset SANDBOX_HARNESS_INTERNAL_TASK_CLIENTS" in source
    configure=(ROOT/"deploy/ali/configure.py").read_text()
    assert '"SANDBOX_HARNESS_INTERNAL_TASK_CLIENTS"' in configure
    assert "SANDBOX_HARNESS_INTERNAL_TASK_WEBHOOKS" not in configure


def test_ali_image_builder_uses_only_ali_checkout_and_namespaces():
    source=(ROOT/"runtime/build-images.sh").read_text()
    assert "[[ \"$root\" == /data/wujing02/sandbox-harness-platform-parallel-ali ]]" in source
    assert "127.0.0.1:25001/sandbox-harness-platform-parallel-ali" in source
    assert "SANDBOX_HARNESS_LOCAL_IMAGE_PREFIX:-sandbox-harness-parallel-ali" in source
    assert 'output_root="$root/.data/image-build/$tag"' in source


def test_ali_transient_runner_passes_service_argument_separately():
    source=(ROOT/"deploy/ali/start.sh").read_text()
    assert '"$root/deploy/ali/run-service.sh" sandbox-gateway-opensandbox' in source
    assert '"$root/deploy/ali/run-service.sh" sandbox-gateway-aliyun' in source
    assert '"$root/deploy/ali/run-service.sh" job-worker' in source
    assert '"$root/deploy/ali/run-service.sh gateway"' not in source


def test_ali_gateway_lifecycle_uses_two_exact_provider_hosts():
    start=(ROOT/"deploy/ali/start.sh").read_text()
    stop=(ROOT/"deploy/ali/stop.sh").read_text()
    status=(ROOT/"deploy/ali/status.sh").read_text()
    for provider,host in (("opensandbox","172.31.0.1"),("aliyun","10.194.49.8")):
        unit=f"sandbox-harness-parallel-ali-sandbox-gateway-{provider}"
        assert unit in start and unit in stop and unit in status
        assert f"wait_port {host} 29882" in start
        assert f"wait_port {host} 29883" in start
        assert host in status
    assert "sandbox-harness-parallel-ali-gateway" not in start+stop+status
    assert 'case "${SANDBOX_HARNESS_BACKEND:-}" in' in start
    assert "provider switch requires deploy/ali/stop.sh first" in start
    assert "Aliyun sandbox routes are not explicitly configured" in start
    assert "selected sandbox backend" in status
    assert "0.0.0.0" not in start+stop+status


def test_http_roll_waits_for_proxy_reentry_after_continuous_direct_health(monkeypatch):
    roll = load("ali_roll", ROOT/"deploy/ali/roll-replicas.py")
    config = (ROOT/"deploy/nginx-upstreams-ali.conf").read_text()
    assert roll.quarantine_seconds(config,24767)==roll.quarantine_seconds(config,24768)==6
    with pytest.raises(RuntimeError):
        roll.quarantine_seconds(config.replace("24769","29999"),24767)
    clock = [0]
    probes = []
    monkeypatch.setattr(roll.time,"monotonic",lambda:clock[0])
    monkeypatch.setattr(roll.time,"sleep",lambda seconds:clock.__setitem__(0,clock[0]+seconds))
    monkeypatch.setattr(roll,"pid",lambda _:123)
    def health(port,path):
        if port==80:
            probes.append(clock[0])
            return 0 if len(probes)>1 else 1
        return None if clock[0]==3 else 0
    monkeypatch.setattr(roll,"health",health)
    roll.wait_ready("api",0,None,6)
    assert probes==[10,11]


def test_http_roll_stops_before_second_kill_when_proxy_not_ready(monkeypatch,tmp_path):
    roll = load("ali_roll", ROOT/"deploy/ali/roll-replicas.py")
    monkeypatch.setattr(roll,"ROOT",tmp_path)
    config=ROOT/"deploy/nginx-upstreams-ali.conf"
    (tmp_path/"deploy").mkdir()
    (tmp_path/"deploy/nginx-upstreams-ali.conf").write_bytes(config.read_bytes())
    monkeypatch.setattr(roll,"Path",lambda _: config)
    current=tmp_path/".data/service-current"
    current.mkdir(parents=True)
    (current/"api.json").write_text('{"digest":"selected"}')
    waits=[];kills=[]
    def wait(service,index,digest,grace,old_pid=None):
        waits.append((index,digest,grace,old_pid))
        if index==0:raise RuntimeError("nginx not ready")
    monkeypatch.setattr(roll,"wait_ready",wait)
    monkeypatch.setattr(roll,"health",lambda port,path:1)
    monkeypatch.setattr(roll,"pid",lambda _:123)
    monkeypatch.setattr(roll.subprocess,"run",lambda argv,check:kills.append(argv[-1]))
    with pytest.raises(RuntimeError,match="nginx not ready"):roll.roll("api")
    assert waits==[(1,None,6,None),(0,"selected",6,123)]
    assert kills==["sandbox-harness-parallel-ali-api-0.service"]
