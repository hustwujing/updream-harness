#!/usr/bin/env bash
# Run from checkout root. Real model calls require the explicit --live flag.
set -euo pipefail
export NODE_PATH="$PWD/web/node_modules"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.data/playwright-browsers"
export PYTHONPATH="$PWD:$PWD/src:$PWD/tests"
export PYTHONDONTWRITEBYTECODE=1
export TEST_BASE_URL=http://127.0.0.1/sandbox-harness-platform-parallel-ali/
export TEST_EVIDENCE_ROOT
TEST_EVIDENCE_ROOT=$(mktemp -d "$PWD/.data/efficiency-release.XXXXXXXX")
export TMPDIR="$TEST_EVIDENCE_ROOT"
.venv/bin/python -m pytest -q --basetemp="$TMPDIR/pytest" tests/test_{efficiency_watch,adapters,codex_runner,scheduler,job_errors,job_cancellation,cancel_boundaries,tool_receipts,error_envelope,agent_efficiency}.py
for suite in navigation_latency thread_navigation tool_failure execution_graph; do
    node "tests/browser_${suite}.cjs"
done
if [[ ${1:-} == --live ]]; then
    .venv/bin/python -u tests/run_efficiency_release.py
fi
