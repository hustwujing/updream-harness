#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
# Existing service descriptors use the legacy alias. Require the same checkout.
if [[ "$root" -ef /data/wujing02/sandbox-harness-platform-parallel-ali ]]; then
  root=/data/wujing02/sandbox-harness-platform-parallel-ali
fi
[[ "$root" == /data/wujing02/sandbox-harness-platform-parallel-ali ]] || {
  echo "unexpected_project_root:$root" >&2; exit 1; }
systemctl stop sandbox-harness-parallel-ali-reference-sync.timer 2>/dev/null || true
stop_units=(
  sandbox-harness-parallel-ali-reference-sync
  sandbox-harness-parallel-ali-api
  sandbox-harness-parallel-ali-task-client
  sandbox-harness-parallel-ali-api-0
  sandbox-harness-parallel-ali-api-1
  sandbox-harness-parallel-ali-task-client-0
  sandbox-harness-parallel-ali-task-client-1
  sandbox-harness-parallel-ali-task-projector-1
  sandbox-harness-parallel-ali-task-projector
  sandbox-harness-parallel-ali-platform-worker-1
  sandbox-harness-parallel-ali-platform-worker
  sandbox-harness-parallel-ali-site-worker-1
  sandbox-harness-parallel-ali-site-worker
  sandbox-harness-parallel-ali-media-worker-1
  sandbox-harness-parallel-ali-media-worker
  sandbox-harness-parallel-ali-controlled-worker-1
  sandbox-harness-parallel-ali-controlled-worker
  sandbox-harness-parallel-ali-job-worker-1
  sandbox-harness-parallel-ali-job-worker
  sandbox-harness-parallel-ali-allocation-worker-1
  sandbox-harness-parallel-ali-allocation-worker
  sandbox-harness-parallel-ali-image-inference-1
  sandbox-harness-parallel-ali-image-inference
  sandbox-harness-parallel-ali-gpu-scheduler-1
  sandbox-harness-parallel-ali-gpu-scheduler
  sandbox-harness-parallel-ali-sandbox-gateway-aliyun-1
  sandbox-harness-parallel-ali-sandbox-gateway-aliyun
  sandbox-harness-parallel-ali-sandbox-gateway-opensandbox-1
  sandbox-harness-parallel-ali-sandbox-gateway-opensandbox
  sandbox-harness-parallel-ali-reference-service
  sandbox-harness-parallel-ali-network
  sandbox-harness-parallel-ali-postgresql
)
for unit in "${stop_units[@]}"; do
  systemctl stop "$unit.service" 2>/dev/null || true
done
"$root/deploy/ali/network-rule.sh" remove
