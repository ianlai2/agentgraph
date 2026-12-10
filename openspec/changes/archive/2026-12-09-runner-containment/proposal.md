## Why

Steering's review of Phase 1 at `aa0732e` (PR #1, 09:15 UTC) found six containment defects: what a spawned agent may do once it runs. A local probe of the real `claude` permission engine, in 2.1.340 (the pin) and 2.1.303 (a Windows 11 machine), confirmed defects 1, 2 and 4 on both versions:
- an `edit` agent wrote files outside its worktree;
- `git -c core.fsmonitor=<command>` ran a command;
- a `read-only` agent read `~/.ssh` and the Claude login;
- a hook committed in the checkout's `.claude/settings.json` ran.

Real CLI runs are suspended until this change lands.

## What Changes

- **Claude runners start with `--restricted`** (it exists in both versions): no user, project or local settings files; file tools confined to the working directories; no code-running tools unless named.
  - Allow rules are scoped to the working directory.
  - `edit` gets no git; the implementer handoff already commits for the agent.
  - A test that fails on any file or shell allow rule without a path or subcommand scope guards the class.
- **Running agent-written code needs the explicit opt-in** (`--allow-full`). That covers an `edit` agent allowed a test command, and a verifier with a test gate. The gate also runs with a throwaway home and config directories.
- **Verifier checkouts lose agent-tool configuration** (`.claude`, `.gemini`, `.codex`, `opencode.json`, `.mcp.json`). HEAD stays the handed-off SHA, and what was removed is recorded.
- **Orphan kill fails closed.** A recorded PID is killed only when the process's identity (start time, and the command line where readable) still matches the record.
- **Reserved artifacts.** Only a runner that declares an artifact key (`produces`) may write it, so only the implementer handoff writes `handoff`. The verifier checks that the SHA is the head of the handoff branch.
- Risks from the same review:
  - 7: `final` is blocked without a passing verdict when the graph has a verifier.
  - 8: the vendor gate takes the role from the runner.
  - 9: `ping` respects declared inputs.
  - 10: budgets are checked before a call.
  - 15: the `--version` probe gets the child environment.

## Capabilities

### Modified Capabilities
- `agent-runners`: permissions, the test gate, verifier checkouts, orphan kill, the version probe.
- `orchestration-core`: reserved artifacts, the final gate, the vendor-gate role, ping preconditions, budgets.

## Impact

- `graph/agentgraph/runners/{cli_specs,headless,handoff,job,specs,worktree}.py` and `graph/agentgraph/core/{orchestrator,control}.py`.
- The toy and dogfood graphs now need `--allow-full`, because their implementers run the tests.
- Not verified: Codex, Gemini and OpenCode can't run here, and Windows path forms can't be probed here. Both are listed in the retro and the PR as the user's call.
