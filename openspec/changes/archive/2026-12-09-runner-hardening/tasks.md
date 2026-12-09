# Tasks

Each fix: a test seen failing first, the smallest change that passes, and a named mutant the test kills.
Fixes only: anything new goes to steering or `notes.md` "Proposed follow-ups".

## 1. Runners and containment

- [x] 1.1 An unprobed CLI is refused at every level without `--allow-unprobed`; gemini gets `--skip-trust` only with it.
- [x] 1.2 The verifier's note states the gate's command and exit code; the gate artifact labels the output as untrusted data.
- [x] 1.3 The worktree registry lives in the state directory, under a lock; cleanup touches only paths under `.worktrees/`.
- [x] 1.4 The scope lint scans every word of a test command.
- [x] 1.5 A `.cmd` or `.bat` shim is refused a working directory containing `&`, `%`, `^` or `!`; a verifier handoff test with a Python test command runs on Windows too.

## 2. Processes

- [x] 2.1 Child output is capped while the child runs.
- [x] 2.2 Windows: start suspended, assign the job object, resume; any failure kills the child. (Tested against fakes; not executed on Windows.)
- [x] 2.3 POSIX: the group is signalled only while its leader is unreaped, or on timeout and cancel.
- [x] 2.4 Orphan kill through a pinned handle or pidfd; Windows checks the image name.
- [x] 2.5 `metrics.json` is read capped and redacted.

## 3. Console token and deploy

- [x] 3.1 The token file is created 0600 from the start.
- [x] 3.2 Every process that can read the token file redacts the token.
- [x] 3.3 `MONITOR_TOKEN` needs at least 24 characters.
- [x] 3.4 The token is never printed.
- [x] 3.5 A non-loopback bind needs `MONITOR_TOKEN`; Fly and Docker keep `0.0.0.0` because the platform needs it.

## 4. Redaction and notifications

- [x] 4.1 Runner exception text and git stderr pass through `redact` (moved to `core/redaction.py`).
- [x] 4.2 Notifications redact agent text, need https, and advance the cursor only after a send succeeds.

## 5. Limits and the gate

- [x] 5.1 Sends and artifacts per action are capped.
- [x] 5.2 The hop limit is checked before the apply.
- [x] 5.3 Parallel jobs of one run share its GPU-hours remainder.
- [x] 5.4 A verdict with no test gate is recorded as `inconclusive`, in `run_records` and the run's result text.

## 6. Leftovers and verification

- [x] 6.1 Proposal-review leftovers: the terminal-runners proposal's "Runtime and auth", `Store.close()`.
- [x] 6.2 Docs: AGENTS.md rules, `features/`, README, the verify-graph skill.
- [ ] 6.3 `check-all` green, log in `evidence/`; `openspec validate --all --strict`; archive.
