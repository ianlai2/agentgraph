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
    runners/    base.py, headless.py, cli_specs.py, procs.py, env.py, job.py, scripted.py, worktree.py
    console/    server.py, page.html
    notify.py   cli.py   serve.py   examples/demo_graph.py
  tests/        core/, runners/, cli/, fixtures/cli/
  scripts/      prove_tests.py, verify_graph.py
  deploy/       Dockerfile, fly.toml, start-windows.bat, agentgraph.env.example
features/  openspec/  AGENTS.md  tests/repo/  .github/workflows/ci.yml   (repo-level, not vendored)
```

- import-linter contract: `agentgraph.core` imports nothing from `runners`,
  `console`, `cli`, `notify` or `serve`. Runners may import
  `agentgraph.core.types` only.
- ruff `TID251` (banned-api) bans `anthropic`, `openai`, `google.genai` and
  `google.generativeai`, with the message *"agentgraph never calls LLM APIs;
  add a runner in agentgraph/runners/ that drives the vendor's CLI"*.
- The lint, type, layering and test configuration lives in
  `graph/pyproject.toml`, so the checks travel with the vendored directory.
- Tests that assert on repo-level files (AGENTS.md, `features/`, skills)
  live in the repo-level `tests/repo/`, not in `graph/tests`. A CI job copies
  `graph/` alone into an empty directory and runs its suite there, which
  proves the vendoring claim.
- **Rejected:** a top-level `agentgraph/` package with root-level tests. A
  vendor would have to pick files from several places. Also rejected: a
  single module with comments, because nothing enforces it.

### D2. One runner contract

`Runner.run(inp: AgentInput, ctx: RunContext) -> RunResult`, where
`RunResult = (action, meta)`:
- `meta` holds vendor, model, tokens in and out, GPU-hours, session id and
  wall time.
- Errors are typed: `InvalidAction`, `RunnerError`, `RunnerAuthError`,
  `RunnerRateLimited`, `RunnerTimeout`, `BudgetExceeded`. The core maps them
  to the outcome classes in the run record. Auth and rate-limit errors are
  classified from recorded CLI error output, so later routing can act on them.
- `RunContext` carries the run id, attempt, working directory, remaining
  GPU-hours, a `cancelled()` check that turns true on cancel, lost lease or
  shutdown, and the child environment.
- Runners are synchronous. The core calls them in a thread
  (`asyncio.to_thread`), so a slow CLI never blocks other workers.
- **Rejected:** keeping the async SDK-style `Provider.act`. Subprocess-based
  runners are naturally blocking, and threads keep each runner simple.

### D3. CLI specs: pinned versions and flags (from `--help`, 2026-12-09)

The prompt never goes in the argv (steering review, item 1). It goes on stdin,
or, for opencode, in a temp file attached with `-f` next to a fixed message.
This avoids Windows command-line limits, `.cmd` shim re-parsing through
`cmd.exe`, and goal text that starts with `--` turning into a flag.

| Runner | Pin | Non-interactive command (prompt on stdin unless noted) | Containment | Output used | Resume |
|---|---|---|---|---|---|
| `claude-cli` | 2.1.340 | `claude -p --output-format json --settings <scratch>/claude-settings.json --permission-mode <mode> [--model M] [--resume <uuid>]` | `--setting-sources project --strict-mcp-config` | JSON object: `result` (or `structured_output` with `--json-schema`), `session_id`, `usage`, `is_error` | `--resume <uuid>` |
| `codex-cli` | 0.175.0 | `codex exec --json --skip-git-repo-check -o <file> --output-schema <file> -C <dir> [-m M] -` | `--ignore-user-config --ignore-rules` | final message from the `-o` file; JSONL events for usage and thread id | `codex exec resume ... -c sandbox_mode=<mode> <uuid> -` (`resume` has no `-s` or `-C`) |
| `gemini-cli` | 0.73.0 | `gemini -p "Follow the instructions on stdin." -o json [-m M]` (stdin is prepended to `-p`) | `-e none --allowed-mcp-server-names none --skip-trust` (without it, an untrusted folder silently resets the approval mode to `default`) | JSON object `response`, `stats` | none: `-r` takes only `latest` or an index, so each call is fresh |
| `opencode-cli` | 1.19.6 | `opencode run --format json --dir <dir> [-m p/m] -f <prompt-file> -- "Follow the instructions in the attached file."` (without `--`, `-f` swallows the message as a second file) | `--pure` | JSON events; last text part | `-s <id>` |

Permissions (each level maps to distinct flags):

| Runner | read-only | edit | full (needs `--allow-full`) |
|---|---|---|---|
| `claude-cli` | `--permission-mode dontAsk`, settings allow `Read,Grep,Glob` | `--permission-mode acceptEdits`, settings also allow `Edit,Write,MultiEdit,Bash(git:*),Bash(<test command>:*)` | `--permission-mode bypassPermissions` |
| `codex-cli` | `-s read-only` | `-s workspace-write` | `--dangerously-bypass-approvals-and-sandbox` |
| `gemini-cli` | `--approval-mode plan` | `--approval-mode auto_edit` | `--approval-mode yolo` |
| `opencode-cli` | `--agent plan` | `--agent build` | `--agent build --auto` |

- opencode ignored SIGTERM in the unauthenticated probe and needed SIGKILL, so
  the tree kill always escalates to SIGKILL after a 2-second grace period.

- `claude --bare` is rejected for containment: it reads only
  `ANTHROPIC_API_KEY` and never OAuth, so it would break login auth and move
  runs onto paid API billing. `--restricted` is rejected for `edit`, because
  it removes `Bash` unless listed and limits git-file writes.
- An `edit` agent runs its tests and commits through the allowed `Bash`
  patterns (claude) or the workspace-write sandbox (codex), inside its
  worktree only. The test command comes from the node.
- Session ids are validated before use: a UUID for claude, codex and gemini,
  and `ses_[A-Za-z0-9]+` for opencode. An invalid id starts a fresh session.
- Only the claude flags are confirmed live, by the real run in task 8.2,
  which also confirms that OAuth login still works with the containment
  flags. The other three CLIs' containment and permission flags are taken
  from `--help` and stay marked "documented, not live verified".
- Allowed tools for claude go in a generated settings file passed with
  `--settings`, not on the argv: node-supplied text with spaces, parentheses
  and `*` would reintroduce the `cmd.exe` shim hazard. The real probe
  confirmed `--settings` parses and OAuth login still works with a clean
  environment and the containment flags.
- The structured reply is requested in the prompt, and also passed natively
  where it can go in a file: codex `--output-schema <file>`. claude's
  `--json-schema` takes the schema on the argv, so it is not used. The
  runner reads the CLI's structured field first, and falls back to the first
  JSON object in the final text only when there is none.
- A version mismatch at load time is a warning that marks the agent
  unpinned. It is not an error, because CLIs update themselves. A Windows 11 machine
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
- If the heartbeat finds its lease gone, the worker sets `cancelled()` on the
  runner context, which kills the runner's process tree (D10).
- Time comes from an injectable clock (`Limits.clock`), so lease tests don't
  wait on the wall clock.
- **Rejected:** a very long fixed lease. It would delay recovery after a
  crash by hours. Also rejected: heartbeat without fencing, where a slow
  worker could double-write after its lease was reclaimed.

### D5. Run records

- They go in a separate runs database (`--runs-db`, default `runs.db` next
  to the mailbox database), not in the disposable mailbox. Only the
  orchestrator process writes it, so it adds no second writer per file.
- Columns: run, agent, attempt, timestamp, runner, vendor, model, CLI
  version, session id, git SHA, tokens in and out, GPU-hours, wall time,
  outcome class (including `lease_lost`), same-vendor override, plus nullable `gate_result`, `verdict`
  and `correction_class` for Phase 2's lifecycle graph and loops.
- **Rejected:** one table in the mailbox database (the earlier choice). The
  mailbox is reset and deleted freely; the records are the long-lived data
  for self-improvement loop 1.

### D6. Job runner

- A `JobRunner` takes a `JobBackend`. Phase 1 ships `LocalBackend`: a
  subprocess in the agent's working directory, waited on in a thread, which
  reads `metrics.json` when present.
- GPU-hours = wall hours × `gpus` declared on the node. That is a declared
  estimate until a backend reports the real figure.
- The job runner polls while the job runs. It kills the tree when the
  timeout passes, when `cancelled()` turns true, or when elapsed GPU-hours
  reach the run's remaining GPU-hours (`BudgetExceeded`).
- Orphans: the backend writes `.agentgraph-job.json` (pid, process group,
  start time, run, attempt) in the working directory. A retry first kills
  that process group if it is still alive and its start time matches, then
  starts fresh.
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

### D10. Process trees, containment and secrets

- POSIX: `start_new_session=True`, then `os.killpg` on the group. Windows:
  each child is assigned to a job object created with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` (via `ctypes`), and closing the job
  kills the tree; `taskkill /T /F` is the fallback. Only trees the runner
  started are ever killed.
- stdout and stderr go to temp files, are decoded as UTF-8 with
  `errors="replace"`, and are capped (1 MiB per stream by default), keeping
  the first and last halves.
- The child environment is an allowlist: `PATH`, `HOME`, `USER`, `LOGNAME`,
  `LANG`, `LC_*`, `TERM`, `TMPDIR`/`TEMP`/`TMP`, `TZ`, the proxy and CA
  variables (`HTTP(S)_PROXY`, `NO_PROXY`, `SSL_CERT_FILE`,
  `NODE_EXTRA_CA_CERTS`), each CLI's config-home variable (`CLAUDE_CONFIG_DIR`,
  `CODEX_HOME`, `XDG_*`), and on Windows `SYSTEMROOT`, `COMSPEC`, `PATHEXT`,
  `APPDATA`, `LOCALAPPDATA`, `USERPROFILE`. `AGENTGRAPH_CHILD_ENV_ALLOW` adds
  names (needed in the cloud, where `claude` authenticates through session
  variables). A deny list always wins: `ANTHROPIC_API_KEY`,
  `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `MONITOR_TOKEN`,
  `NTFY_TOKEN`, `CLAUDECODE`.
- Redaction: text that reaches events (and so the console and ntfy) is cut
  to 500 characters, and token-shaped strings (`sk-…`, `Bearer …`,
  `ghp_…`, long hex or base64 runs) and the values of the deny-listed
  variables are replaced with `[redacted]`.

### D11. Handoff by branch and SHA

- `agentgraph.runners.worktree` creates `.worktrees/<change-id>` on branch
  `<change-id>` with `git worktree add`, when absent.
- An implementer's result carries `(branch, sha)`. The verifier gets a fresh
  `git worktree add --detach <tmp> <sha>`, with files made read-only.
- Every created path is recorded in `.worktrees/.agentgraph-created.json`.
  Cleanup removes only paths listed there, with `git worktree remove` and
  `git worktree prune`. It never deletes branches it did not create.
- **Config-diff gate (steering, after review):** with project settings
  loaded, an `edit` agent could change `.claude/settings*.json`, `.agents/`
  or hook files in its worktree and widen what later turns may do. A gate
  check flags any handed-off diff touching `.claude/`, `.agents/`,
  `.gemini/`, `.codex/`, `.opencode/` or hook files, and routes the run to
  the human gate. It lands with the other gates when `_validate` grows
  (Phase 2 lifecycle graph), with a test. Phase 1 records it here only.

### D12. Smaller choices (from the steering review's suggestions)

- `Store.close()` closes every connection, so Windows can delete temp
  databases while WAL handles would otherwise be open.
- The permission level is a node field (`permission="edit"`), not part of
  the runner spec. The old `@` suffix meant reasoning effort.
- A token budget (`Limits.max_tokens`) sits next to the call budget. It only
  counts tokens that runners report.
- The graph definition is a Python callable `module:function` returning the
  nodes. A declarative format waits for Phase 2.
- Skills ship as real files, not symlinks (the PC has `core.symlinks=false`).

## Riskiest assumption

> The JSON output shape of each CLI is stable enough to extract a final
> message reliably.

Test: contract tests against output recorded from the real `claude` run, and
against output shapes from the codex, gemini and opencode documentation
(fixtures in `tests/fixtures/cli/`). The real `claude` run in task 8.2
refreshes its fixture. The other three stay marked "documented shape, not live
verified" until they run on a Windows 11 machine.

## Risks / Trade-offs

- [Nested `claude` inside a cloud Claude Code session may refuse, or share the
  session] → It runs with `CLAUDECODE` unset (deny list), in a temp toy repo,
  with a hard timeout, and any refusal is reported as is.
- [Gemini can't resume by id] → Fresh sessions plus artifact context. This is
  documented in the runner.
- [Full permissions are dangerous] → `full` needs an explicit opt-in. Agents
  run in `.worktrees/<change-id>`, never in the main checkout. A worktree is
  a working directory, not a sandbox: containment comes from the CLI flags,
  the environment allowlist and the permission mapping (D3, D10).
- [Containment flags for codex, gemini and opencode are unverified live] →
  marked so in the fixtures' provenance files and in the PR.
- [Deleting the SDK providers is breaking] → Live mode switches to CLI
  runners. The scripted mode is unchanged for demos.

## Migration Plan

- `AGENTGRAPH_MODELS=planner=claude:claude-opus-5-5` becomes
  `planner=claude-cli:opus`. Old specs fail with a message naming the new form.
- Rollback: revert the branch. There is no data migration; new tables are
  additive.
