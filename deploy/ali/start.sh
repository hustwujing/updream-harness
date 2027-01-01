#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
# Existing service descriptors use the legacy alias. Require the same checkout.
if [[ "$root" -ef /data/wujing02/sandbox-harness-platform-parallel-ali ]]; then
  root=/data/wujing02/sandbox-harness-platform-parallel-ali
fi
[[ "$root" == /data/wujing02/sandbox-harness-platform-parallel-ali ]] || {
  echo "unexpected_project_root:$root" >&2; exit 1; }
[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
env_file="$root/.data/config/platform.env"
[[ -f "$env_file" ]] || { echo "Ali environment is not configured" >&2; exit 1; }
set -a
source "$env_file"
set +a

writable_service_paths=(
  "$root/.data/logs" "$root/.data/service-logs" "$root/.data/diagnostics"
  "$root/.data/tmp" "$root/.data/tmp/job-artifacts"
  "$root/.data/tmp/child-job-artifacts"
  "$root/.data/tmp/operation-job-artifacts" "$root/.data/tmp/provider-job-artifacts"
  "$root/.data/tmp/provider-outputs" "$root/.data/tmp/runtime-downloads"
  "$root/.data/tmp/site-stages"
  "$root/.data/cache" "$root/.data/pip-cache"
  "$root/.data/uv-cache" "$root/.data/npm-cache" "$root/.data/playwright-browsers"
  "$root/.data/objects" "$root/.data/preview-cache" "$root/.data/image-decompose"
)
for path in "${writable_service_paths[@]}"; do
  install -d -o sandbox-harness -g sandbox-harness -m 0700 "$path"
done
controlled_service_paths=(
  "$root/.data/controlled-operations" "$root/.data/controlled-gpu-probes"
  "$root/.data/tmp/controlled-job-artifacts"
)
for path in "${controlled_service_paths[@]}"; do
  install -d -o root -g root -m 0700 "$path"
done

release_tools="$root/.data/release-tools"
install -d -o root -g root -m 0755 "$release_tools"
for tool in service_release image_inference_release build_module module_manifest module_boundaries; do
  install -o root -g root -m 0444 "$root/tools/$tool.py" "$release_tools/$tool.py"
done

wait_port() {
  local host=$1 port=$2
  for _ in $(seq 1 60); do
    if timeout 1 bash -c "</dev/tcp/$host/$port" 2>/dev/null; then return 0; fi
    sleep 1
  done
  echo "port did not become ready: $host:$port" >&2; return 1
}

start_transient() {
  local unit=$1 user=$2
  local load_state stop_timeout=30
  shift 2
  if systemctl is-active --quiet "$unit.service"; then return 0; fi
  load_state=$(systemctl show -p LoadState --value "$unit.service" 2>/dev/null || true)
  if [[ -n "$load_state" && "$load_state" != not-found ]]; then
    systemctl restart "$unit.service"
    return 0
  fi
  case "$unit" in
    *-postgresql) stop_timeout=60 ;;
    *-sandbox-gateway-*) stop_timeout=15 ;;
  esac
  local reference_config
  local -a reference_args=()
  reference_config=$("$root/.venv/bin/python" -B "$root/deploy/ali/reference_config.py" "${unit#sandbox-harness-parallel-ali-}")
  if [[ -n "$reference_config" ]]; then mapfile -t reference_args <<<"$reference_config"; fi
  systemd-run --unit="$unit" --collect --uid="$user" "${reference_args[@]}" \
    --property=WorkingDirectory="$root" --property=Restart=on-failure \
    --property=RestartSec=3 --property=KillMode=control-group \
    --property=TimeoutStopSec="$stop_timeout" "$@"
}

start_transient sandbox-harness-parallel-ali-postgresql sandbox-harness-db \
  "$root/deploy/ali/postgresql-start.sh"
wait_port 127.0.0.1 28433
reference_config=$("$root/.venv/bin/python" -B "$root/deploy/ali/reference_config.py" check)
if [[ "$reference_config" == enabled ]]; then
  "$root/.venv/bin/python" -B "$root/deploy/ali/database_capacity.py" --reference
  sync_config=$("$root/.venv/bin/python" -B "$root/deploy/ali/reference_config.py" reference-sync)
  mapfile -t sync_args <<<"$sync_config"
  start_transient sandbox-harness-parallel-ali-reference-service sandbox-harness \
    "$root/deploy/ali/run-reference.sh" serve
  if ! systemctl is-active --quiet sandbox-harness-parallel-ali-reference-sync.timer; then
    systemd-run --unit=sandbox-harness-parallel-ali-reference-sync --uid=sandbox-harness \
      --on-active=30s --on-unit-inactive=60s --timer-property=AccuracySec=5s \
      --property=WorkingDirectory="$root" "${sync_args[@]}" "$root/deploy/ali/run-reference.sh" receive
  fi
else
  "$root/.venv/bin/python" "$root/deploy/ali/database_capacity.py"
fi

if ! systemctl is-active --quiet sandbox-harness-parallel-ali-network.service; then
  systemd-run --unit=sandbox-harness-parallel-ali-network --collect \
    --property=Type=oneshot --property=RemainAfterExit=yes \
    "$root/deploy/ali/network-rule.sh" install
fi

case "${SANDBOX_HARNESS_BACKEND:-}" in
  opensandbox)
    if systemctl is-active --quiet sandbox-harness-parallel-ali-sandbox-gateway-aliyun.service || systemctl is-active --quiet sandbox-harness-parallel-ali-sandbox-gateway-aliyun-1.service; then
      echo "provider switch requires deploy/ali/stop.sh first" >&2; exit 1
    fi
    start_transient sandbox-harness-parallel-ali-sandbox-gateway-opensandbox sandbox-harness \
      "$root/deploy/ali/run-service.sh" sandbox-gateway-opensandbox
    start_transient sandbox-harness-parallel-ali-sandbox-gateway-opensandbox-1 sandbox-harness \
      "$root/deploy/ali/run-service.sh" sandbox-gateway-opensandbox-1
    wait_port 172.31.0.1 29882
    wait_port 172.31.0.1 29883
    ;;
  aliyun)
    [[ "${SANDBOX_HARNESS_ALIYUN_SANDBOX_GATEWAY_URL:-}" == "http://10.194.49.8:29882" && \
       "${SANDBOX_HARNESS_ALIYUN_SANDBOX_PROXY_URL:-}" == "http://10.194.49.8:29883" ]] || {
      echo "Aliyun sandbox routes are not explicitly configured" >&2; exit 1; }
    if systemctl is-active --quiet sandbox-harness-parallel-ali-sandbox-gateway-opensandbox.service || systemctl is-active --quiet sandbox-harness-parallel-ali-sandbox-gateway-opensandbox-1.service; then
      echo "provider switch requires deploy/ali/stop.sh first" >&2; exit 1
    fi
    start_transient sandbox-harness-parallel-ali-sandbox-gateway-aliyun sandbox-harness \
      "$root/deploy/ali/run-service.sh" sandbox-gateway-aliyun
    start_transient sandbox-harness-parallel-ali-sandbox-gateway-aliyun-1 sandbox-harness \
      "$root/deploy/ali/run-service.sh" sandbox-gateway-aliyun-1
    wait_port 10.194.49.8 29882
    wait_port 10.194.49.8 29883
    ;;
  *) echo "unsupported sandbox backend: ${SANDBOX_HARNESS_BACKEND:-unset}" >&2; exit 1 ;;
esac
start_transient sandbox-harness-parallel-ali-gpu-scheduler sandbox-harness \
  "$root/deploy/ali/run-service.sh" gpu-scheduler
start_transient sandbox-harness-parallel-ali-gpu-scheduler-1 sandbox-harness \
  "$root/deploy/ali/run-service.sh" gpu-scheduler-1
wait_port 127.0.0.1 8913
if [[ ! -f "$root/.data/services/image-layered/service/app.py" ]]; then
  "$root/deploy/ali/materialize-image-decompose.sh"
fi
start_transient sandbox-harness-parallel-ali-image-inference root \
  "$root/deploy/ali/run-service.sh" image-inference
start_transient sandbox-harness-parallel-ali-image-inference-1 root \
  "$root/deploy/ali/run-service.sh" image-inference-1
wait_port 127.0.0.1 8912
if [[ "${SANDBOX_HARNESS_JOB_ALLOCATION_DISPATCHER_ENABLED:-false}" == "true" ]]; then
  start_transient sandbox-harness-parallel-ali-allocation-worker sandbox-harness \
    "$root/deploy/ali/run-service.sh" allocation-worker
  start_transient sandbox-harness-parallel-ali-allocation-worker-1 sandbox-harness \
    "$root/deploy/ali/run-service.sh" allocation-worker-1
fi
start_transient sandbox-harness-parallel-ali-job-worker sandbox-harness \
  "$root/deploy/ali/run-service.sh" job-worker
start_transient sandbox-harness-parallel-ali-job-worker-1 sandbox-harness \
  "$root/deploy/ali/run-service.sh" job-worker-1
start_transient sandbox-harness-parallel-ali-controlled-worker root \
  "$root/deploy/ali/run-service.sh" controlled-worker
start_transient sandbox-harness-parallel-ali-controlled-worker-1 root \
  "$root/deploy/ali/run-service.sh" controlled-worker-1
start_transient sandbox-harness-parallel-ali-media-worker sandbox-harness \
  "$root/deploy/ali/run-service.sh" media-worker
start_transient sandbox-harness-parallel-ali-media-worker-1 sandbox-harness \
  "$root/deploy/ali/run-service.sh" media-worker-1
start_transient sandbox-harness-parallel-ali-site-worker sandbox-harness \
  "$root/deploy/ali/run-service.sh" site-worker
start_transient sandbox-harness-parallel-ali-site-worker-1 sandbox-harness \
  "$root/deploy/ali/run-service.sh" site-worker-1
start_transient sandbox-harness-parallel-ali-platform-worker sandbox-harness \
  "$root/deploy/ali/run-service.sh" platform-worker
start_transient sandbox-harness-parallel-ali-platform-worker-1 sandbox-harness \
  "$root/deploy/ali/run-service.sh" platform-worker-1
start_transient sandbox-harness-parallel-ali-task-projector sandbox-harness \
  "$root/deploy/ali/run-service.sh" task-projector
start_transient sandbox-harness-parallel-ali-task-projector-1 sandbox-harness \
  "$root/deploy/ali/run-service.sh" task-projector-1
# One-time convergence from the former single-instance unit names. They are not
# restarted; the two indexed units below own the public ports from this release.
systemctl stop sandbox-harness-parallel-ali-api.service 2>/dev/null || true
systemctl stop sandbox-harness-parallel-ali-task-client.service 2>/dev/null || true
start_transient sandbox-harness-parallel-ali-api-0 sandbox-harness \
  "$root/deploy/ali/run-service.sh" api-0
start_transient sandbox-harness-parallel-ali-api-1 sandbox-harness \
  "$root/deploy/ali/run-service.sh" api-1
wait_port 127.0.0.1 24767
wait_port 127.0.0.1 24769
start_transient sandbox-harness-parallel-ali-task-client-0 sandbox-harness \
  "$root/deploy/ali/run-service.sh" task-client-0
start_transient sandbox-harness-parallel-ali-task-client-1 sandbox-harness \
  "$root/deploy/ali/run-service.sh" task-client-1
wait_port 127.0.0.1 24768
wait_port 127.0.0.1 24770
"$root/deploy/ali/status.sh"
