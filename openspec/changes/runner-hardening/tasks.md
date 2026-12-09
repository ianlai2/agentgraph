# Tasks

Each fix: a test seen failing first, the smallest change that passes, and a named mutant the test kills.
Fixes only: anything new goes to steering or `notes.md` "Proposed follow-ups".

## 1. Runners and containment

- [ ] 1.1 An unprobed CLI is refused at every level without `--allow-unprobed`; gemini gets `--skip-trust` only with it.
- [ ] 1.2 The verifier's note states the gate's command and exit code; the gate artifact labels the output as untrusted data.
- [ ] 1.3 The worktree registry lives in the state directory, under a lock; cleanup touches only paths under `.worktrees/`.
- [ ] 1.4 The scope lint scans every word of a test command.
- [ ] 1.5 A `.cmd` or `.bat` shim is refused a working directory containing `&`, `%`, `^` or `!`; a verifier handoff test with a Python test command runs on Windows too.

## 2. Processes

- [ ] 2.1 Child output is capped while the child runs.
- [ ] 2.2 Windows: start suspended, assign the job object, resume; any failure kills the child.
- [ ] 2.3 POSIX: the group is signalled only while its leader is unreaped, or on timeout and cancel.
- [ ] 2.4 Orphan kill through a pinned handle or pidfd; Windows checks the image name.
- [ ] 2.5 `metrics.json` is read capped and redacted.

## 3. Console token and deploy

- [ ] 3.1 The token file is created 0600 from the start.
- [ ] 3.2 Every process that can read the token file redacts the token.
- [ ] 3.3 `MONITOR_TOKEN` needs at least 24 characters.
- [ ] 3.4 The token is never printed.
- [ ] 3.5 A non-loopback bind needs `MONITOR_TOKEN`; Fly and Docker keep `0.0.0.0` because the platform needs it.

## 4. Redaction and notifications

- [ ] 4.1 Runner exception text and git stderr pass through `redact` (moved to `core/redaction.py`).
- [ ] 4.2 Notifications redact agent text, need https, and advance the cursor only after a send succeeds.

## 5. Limits and the gate

- [ ] 5.1 Sends and artifacts per action are capped.
- [ ] 5.2 The hop limit is checked before the apply.
- [ ] 5.3 Parallel jobs of one run share its GPU-hours remainder.
- [ ] 5.4 A verdict with no test gate is recorded as `inconclusive`, in `run_records` and the run's result text.

## 6. Leftovers and verification

- [ ] 6.1 Proposal-review leftovers: the terminal-runners proposal's "Runtime and auth", `Store.close()`.
- [ ] 6.2 Docs: AGENTS.md rules, `features/`, README, the verify-graph skill.
- [ ] 6.3 `check-all` green, log in `evidence/`; `openspec validate --all --strict`; archive.
