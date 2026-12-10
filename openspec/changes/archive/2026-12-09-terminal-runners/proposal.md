# Proposal

## Why

agentgraph calls LLM provider SDKs directly. The user wants its agents to be
the terminal coding agents they already pay for (Claude Code, Codex, Gemini
CLI, opencode), driven headlessly, so the graph can later run ML experiment
work in git worktrees. The core also has no tests to guard its retry, lease
and budget behaviour before agentic-starter vendors it in Phase 2.

## What Changes

- **BREAKING:** remove the SDK providers and SDK-based live mode. Lint bans
  those imports.
- One runner contract, with these runners:
  - **headless:** `claude -p`, `codex exec`, `gemini -p` and `opencode run`.
    Prompts go on stdin. Each runner owns its process tree, is contained
    from the machine's user settings and MCP servers, and gets an
    allowlisted environment.
  - **job:** non-LLM training and eval jobs on a local backend, with live
    GPU-hour enforcement.
  - **scripted:** kept for tests.
- Leases get a heartbeat with fencing. Budgets add tokens and GPU-hours.
- A vendor gate keeps verifiers on a different vendor, unless
  `--allow-same-vendor` is set.
- Handoff between agents is by branch and SHA, in `.worktrees/<change-id>`.
- Every invocation appends a record to a separate `runs.db`. This is the data
  side of self-improvement loop 1.
- A `graph` CLI: `serve`, `start`, `ping`, `status --json`, `pause`,
  `resume`, `cancel`, `--dry-run`.
- A self-contained `graph/` directory, with pytest, ruff, pyright,
  import-linter, CI on Linux and Windows, named mutants, a `verify-graph`
  skill and a `features/` map.

## Capabilities

### New Capabilities
- `orchestration-core`: mailbox, leases, retries, budgets, stall detection,
  idempotency, edges, the human gate, cancellation, the vendor gate, run
  records.
- `agent-runners`: the contract, the runners, containment and handoff.
- `graph-cli`: the command-line control surface.

### Modified Capabilities
None. No specs exist yet.

## Runtime and auth

- Task 8.2 runs one graph (coordinator, implementer, verifier, so about three
  `claude -p` calls) in this cloud container on the owner's subscription login. If nested
  auth fails, that is reported, not worked around.
- Runners are meant to run on a Windows 11 machine. Only `claude` 2.1.303 is
  installed there. The pin here is 2.1.340, so the PC runs with an
  "unpinned" warning. `codex`, `gemini`, `opencode` and `openspec` are not on
  the PC.
- Pins (from `--help`, 2026-12-09): Claude Code 2.1.340, codex-cli 0.175.0,
  Gemini CLI 0.73.0, opencode 1.19.6. Only `claude` is authenticated
  anywhere, so the other three are tested against recorded output shapes and
  marked untested live.
- Fly.io with CLI runners is deferred.

## Out of scope

The Phase 2 lifecycle graph, `ACPRunner`, self-improvement loops 2–4, Fly
live mode, and remote job backends.

## Impact

- Code moves into `graph/`, which Phase 2 vendors by copying.
- Runtime dependencies: the standard library only.
- `AGENTGRAPH_MODELS` specs change from `claude:<model>` to
  `claude-cli:<model>`.
