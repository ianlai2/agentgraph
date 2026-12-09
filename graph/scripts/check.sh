#!/usr/bin/env bash
# Every check CI runs, in the same order. Run from anywhere: graph/scripts/check.sh
set -euo pipefail
cd "$(dirname "$0")/.."
run() { echo "::group::$*"; "$@"; echo "::endgroup::"; }
run uv run ruff check .
run uv run ruff format --check .
run uv run pyright
run uv run lint-imports
run uv run pytest -rs --strict-skips
if [ -f scripts/prove_tests.py ]; then run uv run python scripts/prove_tests.py; fi
echo "all checks passed"
