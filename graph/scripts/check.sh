#!/usr/bin/env bash
# Every check CI runs, in the same order. Run from anywhere: graph/scripts/check.sh
set -euo pipefail
cd "$(dirname "$0")/.."
run() { echo "::group::$*"; "$@"; echo "::endgroup::"; }
# GRAPH_SHARD (speed item 3): `all` (the default) runs every check; on the Windows leg, `fast` runs every check
# but the test files listed in scripts/slow_tests.txt, and `slow` runs only those, in a job of its own. The one
# list serves both, so together they run every test.
shard="${GRAPH_SHARD:-all}"
slow=()
while IFS= read -r f; do
  case "$f" in '' | '#'*) ;; *) slow+=("$f") ;; esac
done < scripts/slow_tests.txt
case "$shard" in
  all) select=() ;;
  fast) select=(); for f in "${slow[@]}"; do select+=("--ignore=$f"); done ;;
  slow) select=("${slow[@]}") ;;
  *) echo "GRAPH_SHARD must be all, fast or slow, not $shard" >&2; exit 2 ;;
esac
# GRAPH_LIST_TESTS (codex round 11, row 5): list the test ids this shard runs, through the very pytest line
# below, and run nothing; the CI-cost rule unions them per system against the whole suite.
listing="${GRAPH_LIST_TESTS:+1}"
if [ "$shard" != slow ] && [ -z "$listing" ]; then
  run uv run ruff check .
  run uv run ruff format --check .
  run uv run pyright --pythonplatform Linux
  run uv run pyright --pythonplatform Windows  # C50: each OS's type errors are caught on the other too
  run uv run lint-imports
fi
# The slowest tests go to the job's summary as well as the log: the owner wants speed measured.
log="$(mktemp)"
echo "::group::uv run pytest -rs --strict-skips --durations=15"
uv run pytest ${listing:+--collect-only} -rs --strict-skips --durations=15 ${select[@]+"${select[@]}"} 2>&1 | tee "$log"
echo "::endgroup::"
if [ -n "$listing" ]; then rm -f "$log"; exit 0; fi
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  {
    echo "### Slowest tests on $(uname -s)"
    echo '```'
    sed -n '/slowest 15 durations/,/^$/p' "$log"
    tail -n 1 "$log"
    echo '```'
  } >> "$GITHUB_STEP_SUMMARY"
fi
rm -f "$log"
cache=()  # speed items 1 and 2: CI keeps the mutants' times and Hypothesis examples between runs
if [ -n "${PROVE_CACHE:-}" ]; then cache=(--cache "$PROVE_CACHE"); fi
evidence=()  # F72: each mutant not killed leaves its target's whole output and exit status there; CI keeps it
if [ -n "${PROVE_EVIDENCE:-}" ]; then evidence=(--evidence "$PROVE_EVIDENCE"); fi
if [ "$shard" != slow ] && [ -f scripts/prove_tests.py ]; then
  # Windows proves the mutants for its own code paths; Linux proves every other one. All 225 on Windows
  # ran past the job's 20-minute limit (C54).
  case "$(uname -s)" in
    MINGW* | MSYS* | CYGWIN*) run uv run python scripts/prove_tests.py --platform-only ${cache[@]+"${cache[@]}"} ${evidence[@]+"${evidence[@]}"} ;;
    *) run uv run python scripts/prove_tests.py ${cache[@]+"${cache[@]}"} ${evidence[@]+"${evidence[@]}"} ;;
  esac
fi
echo "all checks passed"
