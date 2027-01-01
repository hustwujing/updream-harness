#!/usr/bin/env bash
# Invoked by the Ali service manager with only the role's EnvironmentFiles.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd -P)
[[ "$root" -ef /data/wujing02/sandbox-harness-platform-parallel-ali ]] || exit 2
data=/data/wujing02/sandbox-harness-platform-parallel-ali/.data
export PYTHONDONTWRITEBYTECODE=1
export TMPDIR="$root/.data/tmp"
[[ -d "$TMPDIR" && ! -L "$TMPDIR" && -O "$TMPDIR" && -w "$TMPDIR" ]] || exit 2
mapfile -t release < <(/data/wujing03/miniforge3/bin/python -B \
    "$data/release-tools/service_release.py" resolve --data-root "$data" --service reference-service)
[[ ${#release[@]} -eq 4 && -x "${release[0]}" && -d "${release[1]}" ]] || exit 2
export PYTHONPATH=${release[1]}
export SANDBOX_HARNESS_RESOURCE_ROOT=${release[2]}
export SANDBOX_HARNESS_RELEASE_DIGEST=${release[3]}
case "$1" in
  serve) exec "${release[0]}" -B -m sandbox_harness.services.reference_service.main ;;
  receive) exec "${release[0]}" -B -m sandbox_harness.services.reference_service.sync receive "$root/.data/reference-inbox" ;;
  *) exit 2 ;;
esac
