#!/usr/bin/env bash
# Every check CI runs, in the same order. Run from anywhere: graph/scripts/check.sh
set -euo pipefail
cd "$(dirname "$0")/.."
run() { echo "::group::$*"; "$@"; echo "::endgroup::"; }
run uv run ruff check .
run uv run ruff format --check .
run uv run pyright --pythonplatform Linux
run uv run pyright --pythonplatform Windows  # C50: each OS's type errors are caught on the other too
run uv run lint-imports
run uv run pytest -rs --strict-skips
if [ -f scripts/prove_tests.py ]; then
  # Windows proves the mutants for its own code paths; Linux proves every other one. All 225 on Windows
  # ran past the job's 20-minute limit (C54).
  case "$(uname -s)" in
    MINGW* | MSYS* | CYGWIN*) run uv run python scripts/prove_tests.py --platform-only ;;
    *) run uv run python scripts/prove_tests.py ;;
  esac
fi
echo "all checks passed"
