#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
# Existing service descriptors use the legacy alias. Require the same checkout.
if [[ "$root" -ef /data/wujing02/sandbox-harness-platform-parallel-ali ]]; then
  root=/data/wujing02/sandbox-harness-platform-parallel-ali
fi
if [[ "$root" != /data/wujing02/sandbox-harness-platform-parallel-ali ]]; then
  echo "unexpected_project_root:$root" >&2
  exit 1
fi
component=${1:-}
instance_index=${2:-0}
service_component=$component
case "$component" in api-[01]) service_component=api;instance_index=${component#api-} ;;
  platform-worker-1|task-projector-1|job-worker-1|media-worker-1|site-worker-1|allocation-worker-1|gpu-scheduler-1|controlled-worker-1|image-inference-1|sandbox-gateway-aliyun-1|sandbox-gateway-opensandbox-1)
    service_component=${component%-1};instance_index=1 ;;
  task-client-[01]) service_component=task-client;instance_index=${component#task-client-} ;;
esac
case "$service_component" in
  gpu-scheduler|controlled-worker|image-inference)
    if [[ "${2:-}" != active ]];then
      exec /usr/bin/python3 -IB "$root/deploy/ali/standby.py" "$component"
    fi ;;
esac
trap 'status=$?; echo "service launcher failed component=$component line=$LINENO status=$status" >&2' ERR
env_file="$root/.data/config/platform.env"
[[ -f "$env_file" ]] || { echo "missing $env_file" >&2; exit 1; }
set -a
source "$env_file"
set +a
log_root=$(readlink -m "${SANDBOX_HARNESS_SERVICE_LOG_DIR:-$root/.data/service-logs}")
physical_data=$(readlink -e "$root/.data")
case "$log_root" in "$physical_data"|"$physical_data/"*) ;; *) echo "service_log_directory_outside_data_root" >&2; exit 1 ;; esac
log_template=${SANDBOX_HARNESS_SERVICE_LOG_FILE_TEMPLATE:-\{component\}.log}
[[ "$log_template" =~ ^[A-Za-z0-9_.{}-]+$ && "$log_template" != *".."* && "$log_template" != */* ]] || {
  echo "invalid_service_log_filename_template" >&2; exit 1; }
log_file=${log_template//\{component\}/$component}
[[ "$log_file" =~ ^[A-Za-z0-9_.-]+\.log$ ]] || { echo "invalid_service_log_filename" >&2; exit 1; }
mkdir -p "$log_root" "$root/.data/tmp"

restrict_database_credentials() {
  unset SANDBOX_HARNESS_ADMIN_DATABASE_URL SANDBOX_HARNESS_DATABASE_URL
  unset SANDBOX_HARNESS_INTERNAL_TASK_WEBHOOKS
  if [[ "$service_component" != gpu-scheduler ]]; then
    unset SANDBOX_HARNESS_GPU_DATABASE_URL
  fi
  if [[ "$service_component" != allocation-worker ]]; then
    unset SANDBOX_HARNESS_ALIYUN_OPENAPI_ACCESS_KEY_ID
    unset SANDBOX_HARNESS_ALIYUN_OPENAPI_ACCESS_KEY_SECRET
    unset SANDBOX_HARNESS_ALIYUN_OPENAPI_SECURITY_TOKEN
  fi
  if [[ "$service_component" != api ]]; then
    unset SANDBOX_HARNESS_INTERNAL_TASK_CLIENTS
  fi
  if [[ "$service_component" != task-client ]]; then
    unset SANDBOX_HARNESS_TASK_CLIENT_APPID SANDBOX_HARNESS_TASK_CLIENT_APPKEY
    unset SANDBOX_HARNESS_TASK_CLIENT_ALI_BASE_URL SANDBOX_HARNESS_TASK_CLIENT_DEFAULT_EXTERN_USER_ID
  fi
  if [[ "$service_component" != media-worker ]]; then
    unset SANDBOX_HARNESS_PIXVERSE_API_KEY
  fi
  case "$service_component" in
    api|platform-worker) ;;
    task-projector)
      unset SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL
      ;;
    task-client)
      unset SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL
      unset SANDBOX_HARNESS_CORE_DATABASE_URL
      unset SANDBOX_HARNESS_MEDIA_DATABASE_URL
      unset SANDBOX_HARNESS_SITES_DATABASE_URL
      ;;
    sandbox-gateway-opensandbox|sandbox-gateway-aliyun)
      unset SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL
      ;;
    job-worker)
      unset SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL
      unset SANDBOX_HARNESS_SITES_DATABASE_URL
      ;;
    allocation-worker|controlled-worker)
      unset SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL
      unset SANDBOX_HARNESS_MEDIA_DATABASE_URL
      unset SANDBOX_HARNESS_SITES_DATABASE_URL
      ;;
    media-worker)
      unset SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL
      unset SANDBOX_HARNESS_CORE_DATABASE_URL
      unset SANDBOX_HARNESS_SITES_DATABASE_URL
      ;;
    site-worker)
      unset SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL
      unset SANDBOX_HARNESS_CORE_DATABASE_URL
      unset SANDBOX_HARNESS_MEDIA_DATABASE_URL
      ;;
    image-inference)
      unset SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL
      unset SANDBOX_HARNESS_CORE_DATABASE_URL
      unset SANDBOX_HARNESS_MEDIA_DATABASE_URL
      unset SANDBOX_HARNESS_SITES_DATABASE_URL
      ;;
    gpu-scheduler)
      unset SANDBOX_HARNESS_ACCOUNTS_DATABASE_URL
      unset SANDBOX_HARNESS_CORE_DATABASE_URL
      unset SANDBOX_HARNESS_MEDIA_DATABASE_URL
      unset SANDBOX_HARNESS_SITES_DATABASE_URL
      for variable in $(compgen -v); do
        case "$variable" in
          AWS_*|SANDBOX_HARNESS_UPSTREAM_*|SANDBOX_HARNESS_ARK_*|SANDBOX_HARNESS_TRIPO_*|SANDBOX_HARNESS_DASHSCOPE_*|SANDBOX_HARNESS_OPENSANDBOX_*|SANDBOX_HARNESS_ALIYUN_SANDBOX_*|SANDBOX_HARNESS_GATEWAY_SIGNING_KEY|SANDBOX_HARNESS_GATEWAY_CONTROL_KEY|SANDBOX_HARNESS_SESSION_SIGNING_KEY)
            unset "$variable" ;;
        esac
      done
      ;;
  esac
}
restrict_database_credentials

case "${SANDBOX_HARNESS_BACKEND:-}" in
  opensandbox) provider_gateway_host="172.31.0.1" ;;
  aliyun) provider_gateway_host="10.194.49.8" ;;
  *) echo "unsupported sandbox backend: ${SANDBOX_HARNESS_BACKEND:-unset}" >&2; exit 1 ;;
esac
export SANDBOX_HARNESS_GATEWAY_URL="http://${provider_gateway_host}:${SANDBOX_HARNESS_GATEWAY_BIND_PORT}"
export TMPDIR="$root/.data/tmp"
export XDG_CACHE_HOME="$root/.data/cache"
export PIP_CACHE_DIR="$root/.data/pip-cache"
export UV_CACHE_DIR="$root/.data/uv-cache"
export npm_config_cache="$root/.data/npm-cache"
export PLAYWRIGHT_BROWSERS_PATH="$root/.data/playwright-browsers"
export PYTHONDONTWRITEBYTECODE=1
export CUDA_CACHE_PATH="$root/.data/cache/cuda"
export HF_HOME="$root/.data/cache/huggingface"
export TORCH_HOME="$root/.data/cache/torch"
export TORCHINDUCTOR_CACHE_DIR="$root/.data/cache/torchinductor"
export TRITON_CACHE_DIR="$root/.data/cache/triton"

case "$service_component" in
  sandbox-gateway-opensandbox|sandbox-gateway-aliyun) service=sandbox-gateway ;;
  api|platform-worker|task-projector|task-client|job-worker|allocation-worker|controlled-worker|media-worker|site-worker|gpu-scheduler) service="$service_component" ;;
  image-inference) service="" ;;
  *) echo "unknown Ali service: $component" >&2; exit 2 ;;
esac
if [[ -n "$service" ]]; then
  mapfile -t release < <(/data/wujing03/miniforge3/bin/python \
    "$root/.data/release-tools/service_release.py" resolve --data-root "$root/.data" --service "$service")
  [[ ${#release[@]} -eq 4 && -x "${release[0]}" && -d "${release[1]}" && -d "${release[2]}" ]] || {
    echo "invalid selected service release: $service" >&2; exit 1; }
  release_python=${release[0]}
  export PYTHONPATH=${release[1]}
  export SANDBOX_HARNESS_RESOURCE_ROOT=${release[2]}
  export SANDBOX_HARNESS_RELEASE_DIGEST=${release[3]}
  export SANDBOX_HARNESS_RELEASE=${release[3]}
fi

if [[ "$service_component" == api || "$service_component" == task-client || "$service_component" == task-projector || "$service_component" == sandbox-gateway-* ]]; then
  export SANDBOX_HARNESS_SERVICE_INSTANCE_COUNT=2
  export SANDBOX_HARNESS_SERVICE_INSTANCE_INDEX=$instance_index
fi
if [[ "$service_component" == api ]]; then
  export SANDBOX_HARNESS_API_BIND_PORT=$((24767 + instance_index * 2))
elif [[ "$service_component" == task-client ]]; then
  export SANDBOX_HARNESS_TASK_CLIENT_BIND_PORT=$((24768 + instance_index * 2))
  export SANDBOX_HARNESS_TASK_CLIENT_ALI_BASE_URL="http://127.0.0.1:$((24767 + instance_index * 2))"
  export SANDBOX_HARNESS_TASK_CLIENT_ALI_BASE_URLS='["http://127.0.0.1:24767","http://127.0.0.1:24769"]'
fi

case "$service_component" in
  api) command=("$release_python" -m sandbox_harness.services.api.main) ;;
  platform-worker) command=("$release_python" -m sandbox_harness.services.platform_worker.platform_service) ;;
  task-projector) command=("$release_python" -m sandbox_harness.services.task_projector.task_projector_service) ;;
  task-client) command=("$release_python" -m updream_task_client.main) ;;
  sandbox-gateway-opensandbox)
    export SANDBOX_HARNESS_GATEWAY_BIND_HOST="172.31.0.1"
    export SANDBOX_HARNESS_GATEWAY_URL="http://172.31.0.1:${SANDBOX_HARNESS_GATEWAY_BIND_PORT}"
    command=("$release_python" -m sandbox_harness.services.sandbox_gateway.gateway)
    ;;
  sandbox-gateway-aliyun)
    export SANDBOX_HARNESS_GATEWAY_BIND_HOST="10.194.49.8"
    export SANDBOX_HARNESS_GATEWAY_URL="http://10.194.49.8:${SANDBOX_HARNESS_GATEWAY_BIND_PORT}"
    command=("$release_python" -m sandbox_harness.services.sandbox_gateway.gateway)
    ;;
  image-inference)
    mapfile -t image_release < <(/data/wujing03/miniforge3/bin/python \
      "$root/.data/release-tools/image_inference_release.py" resolve --data-root "$root/.data")
    [[ ${#image_release[@]} -eq 3 && -x "${image_release[0]}" && -d "${image_release[1]}" ]] || {
      echo "invalid selected image-inference release" >&2; exit 1; }
    image_python=${image_release[0]};service_root=${image_release[1]}
    export SANDBOX_HARNESS_RELEASE=${image_release[2]}
    [[ -f "$service_root/service/app.py" ]] || { echo "image decompose service is not materialized" >&2; exit 1; }
    "$root/.venv/bin/python" "$root/deploy/ali/isolate-image-service.py"
    export PYTHONPATH="$service_root/python-packages:$service_root"
    command=("$image_python" -m uvicorn
      service.app:app --host 127.0.0.1 --port 8912 --no-access-log)
    ;;
  job-worker)
    export SANDBOX_HARNESS_JOB_RECOVERY_CONCURRENCY="${SANDBOX_HARNESS_JOB_RECOVERY_CONCURRENCY:-2}"
    command=("$release_python" -m sandbox_harness.services.job_worker.job_service) ;;
  allocation-worker) command=("$release_python" -m sandbox_harness.services.allocation_worker.allocation_service) ;;
  controlled-worker)
    # Resolve the checkout alias before the worker compares the runtime with its physical data root.
    runtime_path=$(realpath -e -- "$SANDBOX_HARNESS_CONTROLLED_RUNTIME_ROOT")
    [[ "$runtime_path" == "$physical_data/controlled-runtime/$SANDBOX_HARNESS_CONTROLLED_RUNTIME_DIGEST" ]] || {
      echo "controlled_runtime_identity_mismatch" >&2; exit 1; }
    [[ $(realpath -e -- "$SANDBOX_HARNESS_DATA_ROOT") == "$physical_data" ]] || exit 1
    export SANDBOX_HARNESS_DATA_ROOT="$physical_data"
    export SANDBOX_HARNESS_CONTROLLED_RUNTIME_ROOT="$runtime_path"
    command=("$release_python" -m sandbox_harness.services.controlled_worker.controlled_service) ;;
  gpu-scheduler) command=("$release_python" -m sandbox_harness.services.gpu_scheduler.gpu_service) ;;
  media-worker) command=("$release_python" -m sandbox_harness.services.media_worker.media_service) ;;
  site-worker) command=("$release_python" -m sandbox_harness.services.site_worker.site_service) ;;
esac
exec "${command[@]}" >>"$log_root/$log_file" 2>&1
