#!/usr/bin/env bash
# Everything CI's graph and openspec jobs run: graph/'s own checks, then the repo-level tests (rules table,
# features map, skills). Run this, not check.sh alone, before a push (C31).
set -euo pipefail
cd "$(dirname "$0")/.."
(cd graph && bash scripts/check.sh)
# The openspec job's exact command, strict as CI runs it (C68: a warning read locally was a failure in CI).
npx -y @fission-ai/openspec@2.3.0 validate --all --strict --no-interactive
uv run --project graph --with pyyaml==6.0.2 pytest -q -p no:cacheprovider tests/repo
echo "check-all passed"
