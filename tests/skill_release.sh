#!/usr/bin/env bash
# Run from checkout root. The live gate spends model tokens in isolated guest Threads.
set -euo pipefail
case "${1:-}" in ""|--live) ;; *) echo "usage: bash tests/skill_release.sh [--live]" >&2; exit 2;; esac
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD:$PWD/src:$PWD/tests"
export TMPDIR
TMPDIR=$(mktemp -d "$PWD/.data/skill-release.XXXXXXXX")
.venv/bin/python runtime/skill_bundle.py verify
.venv/bin/python -m pytest -q --basetemp="$TMPDIR/pytest" tests/test_{skill_adaptation,runtime_skills,primary_skill_catalog,runtime_bundle,profile_resolver,user_skills,job_artifacts}.py
if [[ ${1:-} == --live ]];then
    .venv/bin/python -u tests/run_real_skill_release.py
fi
