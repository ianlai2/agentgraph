# Design

## Context

The code today is one file, `agentgraph.py`: the orchestrator, the store,
`Control`, and the provider SDK adapters. Around it sit `console.py`,
`notify.py`, `serve.py` and `demo.py`. There are no tests. See proposal.md
(Why) for the motivation.

## Goals / Non-Goals

**Goals:**
- Runners replace SDK providers without changing core behaviour.
- The core is covered by tests that are proven to catch regressions.
- Layering is enforced mechanically.

**Non-goals:**
- Changing the mailbox storage. It stays on SQLite.
- Replacing polling with OS-level notifications. In-process wake-ups stay; the
  poll remains as a cross-process fallback.

## Decisions

### D1. Self-contained `graph/` directory, with enforced layers

Phase 2 vendors this code into agentic-starter as `graph/`, so everything
runnable lives under one self-contained directory. It has its own
`pyproject.toml`, tests and README. Copying the directory is the whole
vendoring step.

```
graph/
  pyproject.toml   README.md
  agentgraph/
    core/       store.py, orchestrator.py, control.py, prompt.py, types.py  (stdlib only)
    runners/    base.py, headless.py, cli_specs.py, job.py, scripted.py
    console/    server.py, page.html
    notify.py   cli.py   serve.py   examples/demo_graph.py
  tests/        core/, runners/, cli/, fixtures/cli/
  scripts/      prove_tests.py, verify_graph.py
  deploy/       Dockerfile, fly.toml, start-windows.bat, agentgraph.env.example
features/  openspec/  AGENTS.md  .github/workflows/ci.yml   (repo-level, not vendored)
```

- import-linter contract: `agentgraph.core` imports nothing from `runners`,
  `console`, `cli`, `notify` or `serve`. Runners may import
  `agentgraph.core.types` only.
- ruff `TID251` (banned-api) bans `anthropic`, `openai`, `google.genai` and
  `google.generativeai`, with the message *"agentgraph never calls LLM APIs;
  add a runner in agentgraph/runners/ that drives the vendor's CLI"*.
- The lint, type, layering and test configuration lives in
  `graph/pyproject.toml`, so the checks travel with the vendored directory.
- **Rejected:** a top-level `agentgraph/` package with root-level tests. A
  vendor would have to pick files from several places. Also rejected: a
  single module with comments, because nothing enforces it.

### D2. One runner contract

`Runner.run(inp: AgentInput, ctx: RunContext) -> RunResult`, where
`RunResult = (action, meta)`:
- `meta` holds vendor, model, tokens in and out, GPU-hours, session id and
  wall time.
- Errors are typed: `InvalidAction`, `RunnerError`, `RunnerTimeout`. The core
  maps them to the outcome classes in the run record.
- Runners are synchronous. The core calls them in a thread
  (`asyncio.to_thread`), so a slow CLI never blocks other workers.
- **Rejected:** keeping the async SDK-style `Provider.act`. Subprocess-based
  runners are naturally blocking, and threads keep each runner simple.

### D3. CLI specs: pinned versions and flags (from `--help`, 2026-12-09)

| Runner | Pin | Non-interactive command | Output used | Resume | Permissions read-only / edit / full |
|---|---|---|---|---|---|
| `claude-cli` | 2.1.340 | `claude -p <prompt> --output-format json [--model M] [--session-id <uuid> \| --resume <id>]` | single JSON object: `result`, `session_id`, `usage` (to confirm on the real run) | `--resume <session-id>` | `--permission-mode dontAsk --allowedTools Read,Grep,Glob` / `--permission-mode acceptEdits` / `--permission-mode bypassPermissions` |
| `codex-cli` | 0.175.0 | `codex exec --json -C <dir> [-m M] -o <file> <prompt>` | final message from the `-o` file; JSONL events for usage and thread id | `codex exec resume <SESSION_ID> <prompt>` | `-s read-only` / `-s workspace-write` / `--dangerously-bypass-approvals-and-sandbox` |
| `gemini-cli` | 0.73.0 | `gemini -p <prompt> -o json [-m M] [--session-id <uuid>]` | JSON output (shape to confirm) | `-r` takes only `latest` or an index, not an id, so a fresh session each time (prompt carries context) | `--approval-mode plan` / `auto_edit` / `yolo` |
| `opencode-cli` | 1.19.6 | `opencode run --format json --dir <dir> [-m provider/model] [-s <session>] <message>` | JSON events; last text part | `-s <session>` | default / default / `--auto` |

- The structured reply is requested in the prompt, and also passed natively
  where supported: claude `--json-schema` and codex `--output-schema`. The
  runner extracts the first JSON object from the final message and validates
  it against the Action schema.
- A version mismatch at load time is a warning that marks the agent
  unpinned. It is not an error, because CLIs update themselves. The user's PC
  has `claude` 2.1.303, which runs with this warning.
- **Rejected:** ACP first. The plan calls for headless first, and ACP waits
  for parity tests. Also rejected: scraping the interactive TUI. It breaks
  too easily.

### D4. Heartbeat

- While a runner thread is alive, the worker extends the lease every
  `lease/3` seconds.
- A crash stops the heartbeat, so the lease expires and the messages are
  retried.
- **Fencing:** the claim stores the batch's `attempts` value as a fencing
  token. The heartbeat and completion both update only rows that are still
  `status='leased' AND attempts=<token>`. If no rows match, the lease was
  reclaimed, so the worker discards its action and writes nothing. This is
  what makes "invoked exactly once" testable.
- **Rejected:** a very long fixed lease. It would delay recovery after a
  crash by hours. Also rejected: heartbeat without fencing, where a slow
  worker could double-write after its lease was reclaimed.

### D5. Run records

- They go in a new `run_records` table in the same database, with outcome
  classes as in the spec.
- In Phase 2 this table becomes `graph/runs.db`'s source. Keeping one
  database avoids a second writer.

### D6. Job runner

- A `JobRunner` takes a `JobBackend`. Phase 1 ships `LocalBackend`: a
  subprocess in the agent's working directory, waited on in a thread, which
  reads `metrics.json` when present.
- GPU-hours = wall hours × `gpus` declared on the node. That is a declared
  estimate until a backend reports the real figure.
- **Rejected:** SLURM or cloud backends now. Out of scope.

### D7. Proving tests catch regressions

- `scripts/prove_tests.py` applies named mutants: small source patches such
  as "skip heartbeat", "no backoff", "ignore budget" or "don't discard after
  cancel". For each one, it asserts that the named test fails, then restores
  the source.
- It runs in CI, so a test that no longer catches its mutant fails the build.
- **Rejected:** a general mutation-testing tool. It is slow and noisy, and
  named mutants map one-to-one onto the spec scenarios.

### D9. Vendor gate

- Nodes get an optional `role` (`implementer` or `verifier`). Graph load
  rejects a verifier sharing a vendor with any implementer, unless
  `Limits.allow_same_vendor` is set.
- The override is the `--allow-same-vendor` flag, or the
  `AGENTGRAPH_ALLOW_SAME_VENDOR=1` environment variable, and every run record
  shows it.
- The full lifecycle graph is Phase 2. Phase 1 adds only the gate, so the
  override can be tested.

### D8. CLI

- The CLI is built on stdlib `argparse`.
- `--dry-run` resolves runners and prints their command lines through the
  same code path the worker uses. That prevents drift between what dry-run
  shows and what actually runs.

## Riskiest assumption

> The JSON output shape of each CLI is stable enough to extract a final
> message reliably.

Test: contract tests against output recorded from the real `claude` run, and
against output shapes from the codex, gemini and opencode documentation
(fixtures in `tests/fixtures/cli/`). The real `claude` run in task 8.2
refreshes its fixture. The other three stay marked "documented shape, not live
verified" until they run on the user's PC.

## Risks / Trade-offs

- [Nested `claude` inside a cloud Claude Code session may refuse, or share the
  session] → It runs with `CLAUDECODE` unset, and any refusal is reported as
  is.
- [Gemini can't resume by id] → Fresh sessions plus artifact context. This is
  documented in the runner.
- [Full permissions are dangerous] → `full` needs an explicit opt-in. Agents
  run in `.worktrees/<change-id>`, never in the main checkout.
- [Deleting the SDK providers is breaking] → Live mode switches to CLI
  runners. The scripted mode is unchanged for demos.

## Migration Plan

- `AGENTGRAPH_MODELS=planner=claude:claude-opus-5-5` becomes
  `planner=claude-cli:opus`. Old specs fail with a message naming the new form.
- Rollback: revert the branch. There is no data migration; new tables are
  additive.
