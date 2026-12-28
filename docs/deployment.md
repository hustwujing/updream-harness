# Deployment

The Vela checkout is `/data/wujing02/vela`. Existing service units and immutable release descriptors retain the compatible deployment alias
`/data/wujing02/sandbox-harness-platform-parallel-ali`. All mutable state is
under its `.data` directory.

| Resource | Current identity |
| --- | --- |
| API instances | `127.0.0.1:24767`, `127.0.0.1:24769` |
| Example B-side task client instances | `127.0.0.1:24768`, `127.0.0.1:24770` |
| PostgreSQL | `127.0.0.1:28433` |
| Databases | `sandbox_harness_ali_accounts`, `sandbox_harness_ali_core`, `sandbox_harness_ali_media`, `sandbox_harness_ali_sites`, `sandbox_harness_ali_gpu` |
| Namespace | `sandbox-harness-platform-parallel-ali` |
| Gateway / proxy | `29882` / `29883` on the selected provider host |
| Public path | `/vela/` (legacy `/sandbox-harness-platform-parallel-ali/` remains served) |

## Services

`deploy/ali/start.sh` manages twelve service roles (fourteen application
processes because API and TaskClient have two replicas each) plus the
project PostgreSQL and network units:

- API
- PlatformWorker
- TaskProjector
- TaskClient
- sandbox-gateway
- JobWorker
- AllocationWorker
- ControlledWorker
- GPU Scheduler
- MediaWorker
- SiteWorker
- image-inference

Eleven Python services resolve one immutable descriptor each from
`.data/service-current/`. image-inference resolves its external descriptor from
the same directory while referencing model files by verified digest without
copying them. Each service receives only the database credentials declared for
its role in `DatabaseSettings.SERVICE_DOMAINS`.

## Commands

```bash
cd /data/wujing02/sandbox-harness-platform-parallel-ali
deploy/ali/start.sh
deploy/ali/status.sh
deploy/ali/stop.sh
```

Select `SANDBOX_HARNESS_BACKEND=aliyun` or `opensandbox` in
`.data/config/platform.env`. A provider switch requires a full stop so only one
sandbox-gateway owns the provider ports.

`deploy/ali/init-postgresql.sh` initializes the cluster administrator against
the `postgres` maintenance database. `deploy/ali/provision-domain-databases.py`
creates the five non-privileged roles and databases. Application
services never receive the administrator URL.

## Ingress

- `deploy/nginx-ali.conf` is the direct ingress location.
- `deploy/nginx-wj-ali-shared-location.conf` is the PROXY v2/WJ location.

`deploy/nginx-upstreams-ali.conf` defines `least_conn` upstreams for both API
ports and both TaskClient ports. The main path uses the API upstream and the
nested `/task-client/` path uses the TaskClient upstream. Neither exposes a
database, Redis or Gateway port.
`/api/auth/login` remains pinned to API instance 0 so the documented
process-local brute-force bucket is not multiplied by replica count; existing
sessions and all task traffic remain served by either API instance.

## Release

Build a service with `tools/service_release.py`, atomically select its manifest,
then restart only that service. Build image-inference with
`tools/image_inference_release.py`. Do not run application services from the
working tree.

Before release, verify focused tests, the full Python gate, frontend tests and
build, deployed health, the affected real cases and the 241-case catalog gate.
After verification, remove unselected releases, old test data and unreferenced
bundles. Keep current PostgreSQL data, object data, selected descriptors and the
final report.
