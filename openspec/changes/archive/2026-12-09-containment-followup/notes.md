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

## 2026-12-09 11:20 UTC
- **Done:** 1.1, 2.1, 3.1, 4.1, 4.2, 5.1 and 5.2, each test-first with mutants. `check-all` at `313ef7b`: 322 tests, 84 repo tests, and 157 of 157 mutants killed. Draft PR #4 is stacked on PR #3. The PR #1 and PR #3 morning reports are updated.
- **D-away-20:** steering restored the real `claude` allowance for this change, and I ran one toy-graph run. It used the same limits as Phase 1: replay rehearsal in the suite first, a temp clone, 12 calls, 900 s, and `--allow-same-vendor --allow-full`. This is the first end-to-end run under `--restricted` with a real login. **Result: done in 4 calls, about 29 s, 96.9k tokens.**
  - The verifier saw the handoff SHA (`8be65e2`); gate `pass`, verdict `pass`; one record per call; nobody answered for the human.
  - The implementer's one denial was a Bash heredoc that rewrote `model.py`. `--restricted` allows only the test command, and the agent then used Edit.
  - Evidence: `evidence/6.1-claude-real-run.json` and `evidence/raw-real/` (redacted, checked for key and token patterns).
  - Note: the scratchpad's `raw-real/` directory already held files from Phase 1, so files read mid-run can be stale. The four files here are all from this run (11:21:44 to 11:22:09).
- **Next:** 6.1. Read CI on PR #4, then archive, then send steering the one-liner.
- **Watch out:**
  - the probe's control test command is now `python3 -m platform`, because `git` is refused at build;
  - the toy graph's implementer test command `python -m unittest` passes the new scope check.

## 2026-12-09 11:45 UTC (after the archive; advisor review)
- **Probe in a worktree layout.** An implementer's workdir is a git worktree whose `.git` is a file. A new `--worktree` mode and case show that claude refuses to repoint it, on both versions. Evidence is in `evidence/3.1-probe-summary.md`. The probe's classifier counts a tool error as `ok`, and that caveat is recorded there.
- **Main specs:** two statements this change made false were fixed directly: the gate wording in `orchestration-core`, and the orphan-record location in an `agent-runners` scenario.
- **D-away-21:** steering's item 7 asked for an image-name check on Windows before killing an orphan. It is deferred to `runner-hardening` with the pid-reuse race (risk 11), for time; Windows CI and a Windows orphan test already exist to build on. Meanwhile, the record can no longer be forged from a workdir (5.1).
- **Partial:**
  - Risk 9 is only half covered. Gemini at `edit` and `full` is refused without `--allow-unprobed`, but `read-only` gemini still gets `--skip-trust` and so may load a workdir's `.gemini/` settings.
  - The test-command check reads only the program and the first argument. A prefix such as `python -u`, `uv run` or `npm run` still lets arguments appended at the `:*` supply code. This doesn't block, because a node with a test command already needs `--allow-full`.

## 2026-12-09 12:30 UTC — steering's verification of `67c5697` (on PR #4)
- Fixed, each with a test seen failing first and new mutants (163 of 163 locally):
  - Item 1 (`f74ea80`'s parent `2cfba67`): the host checks the worktree's `.git` pointer by reading files before any git call. On the old code a repointed `.git` made the host's `git add -A` run a planted `filter.x.clean` command; a test shows it.
  - Item 2 (`4238c28`): a runner that declares nothing counts as unprobed and as running agent code; wrappers do the same for their inner runner.
  - Item 3 (`f74ea80`): a claude version outside the probed set {2.1.303, 2.1.340}, or one that cannot be read, is unprobed above read-only. The refusal names the reason.
- D-away-22: `JobRunner` declares `runs_agent_code = False`, unchanged behaviour. It runs the operator's configured command, which may run code an agent edited in that workdir. Left as the user's call rather than forcing `--allow-full` on every job graph.
- Not done (steering's "if time allows"), now known defects:
  - `cli_specs.py` `scope_problems`: reads only the second word, so `Bash(python -u -c x:*)`, `Bash(uv run python -c x:*)` and `Bash(npx node -e x:*)` pass.
  - `handoff.py` (verifier prompt, gate output): implementer-controlled text reaches the verifier unlabelled.
  - `worktree.py` `cleanup`: the gate can rewrite `.worktrees/.agentgraph-created.json`, and cleanup then makes every listed path writable.
- CI: GitHub Actions stopped starting jobs at `f74ea80` (account payments or spending limit). Last CI-verified head: `67c5697`. Everything after it is verified locally only, on Linux: `evidence/check-all-local-f74ea80.log`.
- 12:35 UTC: `AGENTS.override.md` (any case, any depth) is now stripped from a verifier's checkout; the instruction-file test plants it and was seen failing first.
