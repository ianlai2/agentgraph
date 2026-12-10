#!/usr/bin/env bash
# Everything CI's graph job runs: graph/'s own checks, then the repo-level tests (rules table,
# features map, skills). Run this, not check.sh alone, before a push (C31).
set -euo pipefail
cd "$(dirname "$0")/.."
(cd graph && bash scripts/check.sh)
uv run --project graph --with pyyaml==6.0.2 pytest -q -p no:cacheprovider tests/repo
echo "check-all passed"
