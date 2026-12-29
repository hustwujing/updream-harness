from pathlib import Path


ROOT=Path(__file__).resolve().parents[1]


def test_shared_wj_location_preserves_ali_prefix_and_isolated_upstream():
    source=(ROOT/"deploy/nginx-wj-ali-shared-location.conf").read_text()
    assert source.count("gzip_proxied any;") == 4
    for part, pool in (("", "api"), ("task-client/", "task_client")):
        assert f"location ^~ /sandbox-harness-platform-parallel-ali/{part}assets/" in source
        assert f"proxy_pass http://sandbox_harness_parallel_ali_{pool}/assets/;" in source
    assert "absolute_redirect off" in source
    assert "location ^~ /sandbox-harness-platform-parallel-ali/" in source
    assert "proxy_pass http://sandbox_harness_parallel_ali_api/;" in source
    assert "location ^~ /sandbox-harness-platform-parallel-ali/task-client/" in source
    assert "proxy_pass http://sandbox_harness_parallel_ali_task_client/;" in source
    assert "X-Forwarded-Prefix /sandbox-harness-platform-parallel-ali" in source
    assert "X-Updream-Ingress wj" in source
    assert "X-Real-IP $proxy_protocol_addr" in source
    assert "X-Forwarded-For $proxy_protocol_addr" in source
    assert "proxy_request_buffering off" in source
    assert "proxy_buffering off" in source
    assert "Upgrade $http_upgrade" in source
    assert "client_max_body_size 512m" in source
    for value in ("28433","29882","29883","6379"):
        assert value not in source


def test_direct_ali_nginx_preserves_prefix_and_isolated_upstream():
    source=(ROOT/"deploy/nginx-ali.conf").read_text()
    assert "absolute_redirect off" in source
    assert "location ^~ /sandbox-harness-platform-parallel-ali/" in source
    assert "proxy_pass http://sandbox_harness_parallel_ali_api/;" in source
    assert "location ^~ /sandbox-harness-platform-parallel-ali/task-client/" in source
    assert "proxy_pass http://sandbox_harness_parallel_ali_task_client/;" in source
    assert "X-Forwarded-Prefix /sandbox-harness-platform-parallel-ali" in source
    assert "X-Updream-Ingress direct" in source
    assert "X-Real-IP $remote_addr" in source
    assert "X-Forwarded-For $proxy_add_x_forwarded_for" in source
    assert "proxy_request_buffering off" in source
    assert "proxy_buffering off" in source
    assert "Upgrade $http_upgrade" in source
    assert "client_max_body_size 512m" in source
    for value in ("28433","29882","29883","6379"):
        assert value not in source


def test_ingress_does_not_expose_gateway_or_database_ports():
    source="".join((ROOT/path).read_text() for path in (
        "deploy/nginx-wj-ali-shared-location.conf","deploy/nginx-ali.conf"))
    for value in ("28433","29882","29883","6379"):
        assert value not in source


def test_ali_upstreams_balance_two_independent_instances():
    source=(ROOT/"deploy/nginx-upstreams-ali.conf").read_text()
    assert "least_conn;" in source
    assert source.count("zone sandbox_harness_parallel_ali_")==2
    for port in (24767,24769,24768,24770):assert f"127.0.0.1:{port}" in source


def test_login_uses_shared_replica_pool():
    for name in ("nginx-ali.conf","nginx-wj-ali-shared-location.conf"):
        source=(ROOT/"deploy"/name).read_text()
        assert "location = /sandbox-harness-platform-parallel-ali/api/auth/login" in source
        assert source.count("proxy_pass http://sandbox_harness_parallel_ali_api/api/auth/login;")==2


def test_vela_ingress_mirrors_legacy_security_and_preserves_query():
    for name in ("nginx-ali.conf", "nginx-wj-ali-shared-location.conf"):
        source=(ROOT/"deploy"/name).read_text()
        legacy,vela=source.split("# Vela shares admission, identity and upstream routing with the legacy URL.\n")
        assert legacy.strip().replace("/sandbox-harness-platform-parallel-ali","/vela")==vela.strip()
        assert "return 308 /vela/$is_args$args;" in vela
        assert "location = /vela/api/auth/login" in vela
        assert "location ^~ /vela/task-client/" in vela
