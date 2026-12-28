#!/usr/bin/env bash
# Run at the checkout root. Isolated API, fake sandbox, no model calls.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD:$PWD/src:$PWD/tests"
export TMPDIR
TMPDIR=$(mktemp -d "$PWD/.data/operations-check.XXXXXXXX")
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.data/playwright-browsers" NODE_PATH="$PWD/web/node_modules"
export PERFORMANCE_GATE=1 BROWSER_VIRTUAL_HOURS="${BROWSER_VIRTUAL_HOURS:-2}"
.venv/bin/python -m pytest -q --basetemp="$TMPDIR/tests" tests/test_{operations_ten,runtime_client,store,execution_stage,execution_graph,object_gc}.py
(cd web && node_modules/.bin/vitest run && node_modules/.bin/vite build)
.venv/bin/python tests/run_browser_approval_race.py --switch-stress
