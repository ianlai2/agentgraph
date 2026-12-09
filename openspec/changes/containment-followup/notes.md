# containment-followup notes

## 2026-12-09 10:50 UTC
- Started from steering's re-review of `c2d1bbc` (PR #3 comment). Reconciled against `9f814f6`:
  - defect 1 is closed by 7.1, pinned by `test_the_gate_cannot_change_what_the_agent_reviews`;
  - risk 4 is closed by 7.3;
  - risk 12 is closed by 7.2.
- Order: policy, then scope at build, `.git`, verifier inputs, jobs and handoffs.
- **D-away-19:** `gate` `None` is recorded as `none` and allowed (design D5). This is the option steering named that doesn't force `--allow-full` on every verifier graph.

## Corrections

| # | What went wrong | Class | Fix | Higher-layer check |
|---|---|---|---|---|
| C35 | 7.1's test failed on Windows CI at `9f814f6`. Its gate script deleted a file in the read-only checkout; POSIX allows that because the directory is writable, Windows doesn't. Fixed on `runner-containment` (`0065377`). | a test that relies on POSIX file semantics, run first on Linux | `os.chmod` before `os.remove` in the gate script | Windows CI caught it, which is the check. No new layer. |
| C36 | `pytest ... \| tail -1 && git commit` committed 1.1 with `test_features_map` red. `tail`'s exit code hid pytest's, which is the third hidden-failure chain (C34 was the second). Caught before any push, and the commit was amended locally. | a check's failure hidden by a pipe | Checks now write to a log file and print `exit=$?` before anything acts on them | Not mechanical in this repo. `scripts/check-all.sh` runs with `set -e` without pipes, so a push gated on it is safe. The hole is ad-hoc commands, and the rule is: never pipe a check whose exit decides a write. |
| C37 | `test_long_run_keeps_its_lease_and_runs_once` flaked in the vendored job at `0065377`: the run happened twice. The test leased for 0.3 s with a heartbeat every 0.1 s, so one stall of over 0.3 s on a loaded runner let a second worker take the message. No code on that path had changed since the last green run. | a timing test with almost no margin over scheduler jitter | Reran the failed job. The test now uses a 0.6 s lease and 1.5 s of work, and the `no-heartbeat` mutant still dies. | None new. The mutant run checks the test still bites. |
| C38 | `open(p,'w').write(open(p).read() + row)` truncated `features/agent-runners.md` and the spec delta before reading them. | an edit script that opens for write before it reads | Restored both from HEAD and redid the edit, reading first | The features-map test and `openspec validate` both failed on it before the commit, so the existing checks cover this |
