# Proposal

## Why

agentgraph calls LLM provider SDKs directly. The user wants providers to be the
terminal coding agents they already pay for (Claude Code, Codex, Gemini CLI,
opencode), driven headlessly, so the graph can later run real ML experiment
work in git worktrees. The core also has no automated tests, so nothing guards
its retry, lease and budget behaviour before agentic-starter vendors it in
Phase 2.

## What Changes

- **BREAKING:** remove the API providers (Claude, OpenAI and Gemini SDK
  adapters) and SDK-based live mode. CI bans those imports.
- Add one runner contract, with these runners:
  - **headless:** drives `claude -p`, `codex exec`, `gemini -p` or
    `opencode run`, parses its JSON output into an Action, and resumes
    sessions.
  - **job:** a non-LLM runner for training and eval jobs, with a local
    subprocess backend that reports completion as an event.
  - **scripted:** kept for tests.
- Leases get a heartbeat for long runs, with fencing so a reclaimed lease
  can't double-write. Budgets add GPU-hours.
- Add a vendor gate: a verifier must use a different vendor from the
  implementer, unless a documented `--allow-same-vendor` override is set.
- Each runner invocation appends a run record (runner, vendor, model, tokens,
  wall time, outcome class). This is the data side of self-improvement loop 1.
- Add a `graph` CLI: `serve`, `start`, `ping`, `status --json`, `pause`,
  `resume`, `cancel`, and a global `--dry-run`.
- Tooling and process:
  - Restructure into a self-contained `graph/` directory, with layers
    enforced by import-linter.
  - Add pytest, ruff, pyright and CI. A mutant check proves each core test
    fails on a broken variant.
  - Add a `verify-graph` skill (Launch, Doctor, Drive, Evidence, Cleanup), a
    `features/` map, and an AGENTS.md table mapping each rule to its
    enforcement.

## Capabilities

### New Capabilities
- `orchestration-core`: the mailbox, leases with heartbeat and fencing, the
  vendor gate, retries,
  dead-lettering, budgets, stall detection, idempotency, edges, the human gate,
  cancellation, and run records.
- `agent-runners`: the runner contract plus the headless, job and scripted runners.
- `graph-cli`: the command-line control surface.

### Modified Capabilities
None. No specs exist yet.

## Runtime and auth (asked for by steering)

- **Nested auth:**
  - Phase 1's single real run (task 8.2) runs `claude -p` in this cloud
    container, on the user's existing Claude login (OAuth). It is one cheap
    prompt on a toy repo. If nested auth fails, that is reported, not worked
    around.
  - The intended home for runners is the user's PC, where all four CLIs are
    logged in with the user's own subscriptions.
  - Running them on Fly.io would need CLI tokens stored as secrets. That is
    deferred.
- **Pinned versions, checked with `--help` on 2026-12-09:**
  - Claude Code 2.1.340
  - codex-cli 0.175.0
  - Gemini CLI 0.73.0
  - opencode 1.19.6
  - Flags are in design.md D3. Only `claude` is authenticated here. The other
    three are covered by contract tests against recorded output shapes and
    marked untested live.

## Out of scope

- The ML experiment-lifecycle graph and the `verify-experiment` work. These are Phase 2, in agentic-starter.
- `ACPRunner`. It comes after the headless parity tests pass.
- Self-improvement loops 2–4 (routing, `reflect`, skill evals) and the
  experiment registry. Phase 1 only records runs.
- Fly.io live mode with CLI runners.
- Remote job backends (SLURM, cloud GPUs).

## Impact

- **Code:**
  - Everything runnable moves into one self-contained `graph/` directory: the
    `agentgraph` package (core, runners, console, CLI), its tests, its scripts
    and `deploy/`.
  - Phase 2 vendors it by copying.
  - `openspec/`, `features/`, AGENTS.md and CI stay at the repo root.
- **Dependencies:**
  - Development: pytest, ruff, pyright, import-linter.
  - Runtime: the Python standard library only.
- **Users:** `AGENTGRAPH_MODELS` specs change from `claude:<model>` to runner
  specs such as `claude-cli:<model>`.
