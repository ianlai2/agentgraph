---
name: verify-graph
description: Run an agentgraph graph once, end to end, and capture evidence (git SHA, CLI versions, run trace, run records, test summary) as JSON. Use to prove a change to graph/ works in a real run, before claiming a task done, or when asked to "verify the graph", "run the graph and show evidence" or "smoke-test agentgraph".
---

# verify-graph

Proves that agentgraph works by running a graph once and keeping the evidence.
Everything runs from `graph/`. The script is `graph/scripts/verify_graph.py`.

## Rules

- **Never answer the graph's questions to the human yourself.** When the run
  stops as `needs_human`, report the question to the person (or the steering
  session) and wait. Only a human answers, with `graph ping`.
- Run **one** graph run per verification, with a hard `--timeout`.
- Live runs use the person's signed-in terminal agents (subscriptions, no API
  keys). Never put an API key or session token in the environment for them.
- Live runs edit files: point `--workdir` at a **copy** of the project in a
  temporary directory, never at the real checkout.

## 1. Doctor

```bash
cd graph && uv sync --locked
uv run graph --dry-run start --goal "smoke" --entry planner --json
```

The dry run validates the graph and prints each agent's runner, permission and
exact command line without writing anything. For a live graph add
`--mode live`: it fails fast, naming the agent, if a CLI is missing, and warns
if a CLI's version differs from its pin. The evidence JSON records the same
facts under `clis`.

## 2. Launch

Scripted (no agents, seconds):

```bash
uv run python scripts/verify_graph.py --out ../openspec/changes/<id>/evidence/scripted.json
```

Live (real CLIs; copy the project first):

```bash
cp -r agentgraph/examples/toy_ml /tmp/toy && git -C /tmp/toy init -q
uv run python scripts/verify_graph.py --mode live --workdir /tmp/toy \
  --goal "<goal>" --entry planner --timeout 900 --allow-same-vendor \
  --out ../openspec/changes/<id>/evidence/live.json
```

`--allow-same-vendor` is only recorded now: no vendor gate refuses a graph, and a
run's verdict is the proof checkers' (`docs/proof-verification-spec.md`). A verifier
given no checkers gives `failed`, so such a run never ends `done`; say so in the
evidence write-up.

## 3. Drive

The script starts the workers and a fresh mailbox in a temporary directory,
starts the run, and waits until the run ends, a question reaches the human, or
the timeout passes. Outcomes: `done`, `failed`, `stalled`, `cancelled`,
`needs_human` (questions recorded under `run.asks`, unanswered) or `timeout`.

## 4. Evidence

The JSON holds `git_sha`, `git_dirty`, `python`, `platform`, `clis` (path,
version, pin, match), `agents`, and `run` (`outcome`, `hops`, `calls`,
`tokens`, `seconds`, `trace` of events, `records` with one row per runner
invocation, `asks`). Add `--tests "uv run pytest -q"` to append a test summary.
`checks` lists pass/fail facts (run done, one record per call, nobody answered
for the human, tests pass); the exit status is 0 only when all are ok.

Attach the file to the change's `evidence/` folder and quote the one-line
summary the script prints in the PR.

## 5. Cleanup

The script stops the workers (killing every runner's process tree) and deletes
the temporary mailbox; pass `--keep` to keep it for inspection, then delete it.
Delete any `--workdir` copy you made. Check nothing is left running:

```bash
pgrep -fa "claude -p|codex exec|gemini -p|opencode run" || echo "no agent processes left"
```
