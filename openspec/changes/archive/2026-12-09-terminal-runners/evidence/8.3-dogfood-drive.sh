#!/usr/bin/env bash
# usage: dogfood_drive.sh <clone-dir> <graph-spec> <db-dir> <timeout-s>
# Clones this repo, serves the graph through `graph serve`, starts the docs run with `graph start`,
# polls `graph status --json`, stops the server with SIGTERM. Never answers a human question.
set -u
CLONE=$1; SPEC=$2; DB=$3/mailbox.db; LIMIT=$4
cd "$(git rev-parse --show-toplevel)/graph"
git clone -q "$(git rev-parse --show-toplevel)" "$CLONE" || exit 3
mkdir -p "$3"
export DOGFOOD_WORKDIR=$CLONE
G=(uv run graph --db "$DB")
GOAL=$(uv run python -m agentgraph.examples.dogfood_graph goal)
echo "\$ graph --db $DB serve --graph $SPEC --allow-same-vendor --max-calls 12 --port 0"
"${G[@]}" serve --graph "$SPEC" --allow-same-vendor --max-calls 12 --port 0 > "$3/serve.log" 2>&1 &
SERVE=$!
sleep 4
echo "\$ graph --db $DB start --graph $SPEC --allow-same-vendor --entry coordinator --goal <GOAL>"
RUN=$("${G[@]}" start --graph "$SPEC" --allow-same-vendor --entry coordinator --goal "$GOAL" 2>&1 | tee -a "$3/start.log" | grep -oE '[0-9a-f]{12}' | head -1)
echo "run=$RUN"
t0=$(date +%s)
while :; do
  "${G[@]}" status "$RUN" --json > "$3/status.json" 2>/dev/null
  st=$(python3 -c "import json;d=json.load(open('$3/status.json'));print(d.get('status') or d.get('run',{}).get('status'))" 2>/dev/null)
  asks=$(python3 -c "import json;d=json.load(open('$3/status.json'));print(len(d.get('asks') or d.get('questions') or []))" 2>/dev/null)
  echo "$(date -u +%T) status=$st asks=$asks"
  [ "$st" != running ] && [ "$st" != paused ] && break
  [ $(( $(date +%s) - t0 )) -ge "$LIMIT" ] && { echo "timeout after ${LIMIT}s"; break; }
  sleep 10
done
echo "\$ graph --db $DB status $RUN --json"; cat "$3/status.json"
kill -TERM $SERVE; wait $SERVE; echo "serve exit=$?"; tail -3 "$3/serve.log"
echo "RUN=$RUN"
