# Proposal

## Why

The Phase 1 and follow-up reviews left findings that nobody has revisited. Each one is a gap between
what the specs promise and what the runners and the console actually do:

- unprobed CLIs run read-only, unscoped;
- the verifier sees the test gate's output as if it were trusted;
- the worktree registry lives where an agent can write it;
- the scope lint checks only the second word of a test command;
- the console token is printed and readable in more places than it is redacted;
- child processes can fill the disk and can be killed after their group is gone;
- exception text and git stderr reach logs unredacted;
- an action can send or write any number of things, and parallel jobs share one GPU-hours remainder;
- Windows has no test of the verifier handoff, and its `.cmd` shims can be steered by the working directory.

This change fixes those, and nothing else (steering's resume message, Change B).

## What Changes

1. **Unprobed CLIs at every level.** An unprobed CLI (codex, gemini, opencode, or a claude version the probe did not
   cover) is refused at every permission level without `--allow-unprobed`, not only above `read-only`. Gemini gets
   `--skip-trust` only with that opt-in.
2. **Gate output is untrusted.** The verifier's note from the orchestrator states the gate's command and exit code;
   the gate artifact labels the output tail as untrusted data written by the code under test.
3. **Worktree registry in the state directory.** The list of created worktrees moves out of the repo (where an agent can
   write it) to agentgraph's state directory, under a lock. Cleanup removes only paths under the repo's `.worktrees/`.
4. **Scope lint scans every word.** `python -u -c`, `uv run python -c` and `npx node -e` are refused, as is any
   word that names a shell or other no-scope program.
5. **Console token.**
   - Every agentgraph process that can read the token file redacts the token.
   - The file is created with mode 0600 from the start.
   - `MONITOR_TOKEN` needs at least 24 characters.
   - The token is never printed; the console prints where to find it.
   - The server refuses a non-loopback address without a `MONITOR_TOKEN`, so a deploy binds all interfaces only
     once a strong token is set.
6. **Processes.**
   - Child output is capped while the child runs: past the limit the tree is killed and the result says so.
   - On Windows the child starts suspended, joins its job object, then resumes; a failure kills it.
   - The process group is signalled only while its leader is unreaped (POSIX), or on timeout and cancel.
   - An orphaned job is killed only through a handle (Windows) or pidfd (Linux) that pins the process it checked,
     and on Windows only if its image name matches the record.
   - `metrics.json` is read capped and redacted.
7. **Redaction.** Runner exception text, git stderr and notification text pass through `redact`. Notifications
   need an https server, and the cursor advances only past items that were sent. A run that ended
   without a test gate is not announced with a pass mark.
8. **Limits.** An action may send at most `max_sends_per_action` messages and write at most
   `max_artifacts_per_action` artifacts. The hop limit is checked before an action is applied. Parallel jobs
   of one run share the run's GPU-hours remainder instead of each seeing all of it.
9. **Windows.** A verifier handoff test with a Python test command runs on Windows too. A CLI launched through a `.cmd`
   or `.bat` shim is refused a working directory containing `&`, `%`, `^` or `!`.
10. **Proposal-review leftovers**, where still true.
11. **A gate that did not run is inconclusive.** A verdict with no test gate is recorded as `inconclusive` in
    `run_records` and in the run's result text, so nothing reads it as a pass. Whether such a run may finish
    stays the user's call (D-away-19); it still may.

## Capabilities

### Modified Capabilities

- `agent-runners`: probe evidence, scope lint, gate output, worktree registry, process trees, orphan kill,
  output caps, redaction, `.cmd` shims.
- `orchestration-core`: action limits, hop check before apply, GPU-hours across parallel jobs, inconclusive gate.
- `graph-cli`: console token handling and bind address.

## Impact

- Runtime: `runners/*`, `core/orchestrator.py`, `core/types.py`, a new `core/redaction.py` (moved from
  `runners/env.py`, re-exported there), `console/server.py`, `cli.py`, `notify.py`, `deploy/*`.
- Graphs with a codex, gemini or opencode agent at any level now need `--allow-unprobed`. Every real verifier is
  one of those, because the vendor gate keeps the verifier off claude.
- No real CLI runs. The Windows code paths are tested against a fake kernel on Linux, but they were not executed on
  Windows: GitHub Actions is blocked by billing.
