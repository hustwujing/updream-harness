#!/usr/bin/env bash
# No model calls unless a live stage was explicitly selected.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD:$PWD/src:$PWD/tests"
export TMPDIR
TMPDIR=$(mktemp -d "$PWD/.data/prompt-gate.XXXXXXXX")
echo "Prompt report directory $TMPDIR"
compare=()
if [[ -n "${PROMPT_PREVIOUS:-}" ]]; then compare=(--previous "$PROMPT_PREVIOUS"); fi
.venv/bin/python tools/prompt_budget.py "${compare[@]}" > "$TMPDIR/bytes.json"
.venv/bin/python -m pytest -q --basetemp="$TMPDIR/tests" tests/test_{deepseek_runner,prompt_release,engineering_standards,agent_efficiency,gateway_input_estimate,tool_receipts,job_catalog,runtime_bundle,media_service}.py
case "${1:-}" in
  "") ;;
  --baseline) .venv/bin/python tests/run_real_prompt_budget.py --save-baseline "${2:?new baseline path required}" ;;
  --behavior)
    for harness in codex claude deepseek; do
      .venv/bin/python tests/run_real_prompt_behavior.py "$harness"
    done ;;
  --candidate)
    .venv/bin/python tests/run_real_prompt_budget.py --baseline "${2:?existing baseline required}" | tee "$TMPDIR/samples.log"
    .venv/bin/python tests/run_efficiency_release.py --review ;;
  *) exit 2 ;;
esac
