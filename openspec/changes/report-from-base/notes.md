# report-from-base notes

## Corrections log

| Id | Date | Where | Class | Fix |
|---|---|---|---|---|
| C1 | 2026-12-12 | proposal, design D1 and Risks, spec, report.yml comment, guard docstring | [platform-behaviour-assumed] | The change said GitHub runs `pull_request_target` from the PR's base. Since its change of 2025-11-07 it runs the workflow file and checkout from the default branch, whatever the base; a throwaway PR based on this branch got no run. Every text now says the default branch, a stacked PR is judged by the default branch's scripts and template, GitHub's default block of the event in public repositories (from 2026-12-02, unless an Actions event policy allows it) is named as a limit, and the run test now models a stacked PR (default branch checked out, the PR's base another branch). The test passed at once on the unchanged workflow, so it proves no new rule; with the fetch also checking out the head it fails on the canary. |
| C2 | 2026-12-12 | the live proof's clean-up, reported to the reviewer | [exit-not-checked] | The throwaway branch was reported deleted from a push's exit, but this environment's proxy refuses a branch delete, by git and by the API, and the branch was still listed. Deleting it is the owner's. No script here deletes a branch; the step is by hand, and a delete now counts only once the branch list no longer shows the branch. |
| C3 | 2026-12-13 | reading the pinned template's commit | [rule-broken-by-fallback]: a `git cat-file || git fetch` line ran `git fetch` in the template repository's local checkout, where this work writes nothing; it wrote that checkout's FETCH_HEAD and fetched no commit | the template's files are read through the API at the pinned commit; nothing is run in that checkout |
| C4 | 2026-12-13 | `tests/repo/test_report_from_base.py`, the execution proof; CI run 49059377452 on 86c6bb0: failure, `judges-windows` red on attempt 1 | [platform-path-in-public-text]: the proof's head scripts held the canary's absolute temp path, which on Windows is under the runner's home, so the public-text judge refused them; Linux's temp is not under a home, so the local runs passed | The canary's path now comes from the environment, so nothing system-specific is committed. Red first on Linux with the temp folder under a home (`--basetemp`), then 207 passed that way, and every judge mutant was killed with `TMPDIR` under a home. Prevention: the repo tests and the mutants now run locally with the temp folder under a home before a push, the nearest Linux stand-in for Windows' temp. |

## 2026-12-12
- Done: tasks 1.1 to 2.3. The guard failed first on the workflow as the stack has it: 13 of 21 failed, among them `the trigger must be pull_request_target alone, not {'pull_request': ...}` and `the checkout must keep no credentials`. A workflow whose fetch also ran `git checkout -q FETCH_HEAD` failed the run test: `the head's code ran: check_report.pycheck_pr_body.pycheck_public_text.pycheck_claims.py`.
- Watch out: the workflow does not run on this change's own PR, since GitHub takes a `pull_request_target` workflow from the base and the main branch has none yet.

## 2026-12-12, later
- Done: C1. The live proof waits until this change is on the main branch.
- Next: the live proof on a throwaway PR against main, once merged and once the event is allowed.
- Watch out: an Actions event policy may block `pull_request_target`; that is a repository setting.

## 2026-12-13 — the other vendor's whole read of PR 11, rows 1 to 8, and items 34 and 35
- Each row's test was run before its fix and failed (Linux, in the agent's container): row 2, 6 cases passed over by the reader (`6 failed`); row 1, 12 cases of a CI below a minimum (`12 failed`, no `minimum_problems`); rows 3 and 8, 13 guard mutants passed the guard (`13 failed`); row 4, the old proof passed while `check_pr_body.py` exited 1 in its scratch run; row 5, `d52188d65586 is in this repository but not in this branch's history`; row 6, the planted `++ ` lines read as `[['elsewhere.txt', '1']]` and `[]` claims; row 7, `2 failed`.
- Row 5's fact: d52188d is not an ancestor of this branch; CI found it because a full-depth checkout fetches every branch, and the runner stack's branches hold it. In a clone of this branch alone it was not there.
- Item 35: `scripts/prove_judges.py` counts a mutant only when its target passes unchanged in the mutant's own copy and then fails by an assertion; 14 of 14 killed (Linux, in the agent's container). Its own test found that an edit keeping a file's size and second ran the unchanged copy's bytecode; no bytecode is written now.
- The minimum is this branch's CI: it has no Windows leg. The runner stack raises it to its own jobs, Windows included, once it is on the default branch.
- Next: the merge of this branch into the runner stack, where each row's fix replaces the stack's copy.

## 2026-12-13, later — the other vendor's second read of PR 11 (9 rows), and item 26
- Each row's test was run on the old scripts and failed (Linux, in the agent's container): 63 failed and one module could not load (the body check had no item-34 reading). By row: class A, the variant test (33 failed) and the row-5 test; the minimum's new cases (5 failed); row 1 and row 3 tests and the wiring in main; rows 6 and 7 (3 failed); row 8, public text and claims (2 failed); the skip rule (5 failed with the old conftest); class B, the meta-test on the old tests found 6 unguarded listings in 4 files.
- Class A, by the twice rule: one grammar at the top (`read_workflow`) instead of a third patch to the line reader; the line reader stays as a second layer, tested on its own (`_read_jobs`). The grammar reads all 36 texts of `ci.yml`, `report.yml` and `gate-probe.yml` on every branch as PyYAML does. It refuses plain values YAML would type (`3.10`, `yes`), so a value means what it says.
- Row 5: dropping the exemption broke reading old revisions whose `changes` job had an unnamed run step (5 known contents); those, by digest, stay exempt, and any other `changes` job is required.
- Row 3: the judge cannot weigh free text, so the isolation evidence it accepts is a probe record under `evidence/isolation/` on the default branch (none exists yet): until then no PR is "ready" by the judge alone, and the owner decides.
- Row 1: every stacked PR changes judging inputs (its tests, scripts, workflows), so each names them, and none is "ready" without the owner.
- Item 35: 35 of 35 mutants killed by `scripts/prove_judges.py` (Linux, in the agent's container), in about a minute.
- Watch out: the Windows leg cannot be run here; bash is taken from PATH and `python3` is a shim in the execution proof, for Windows.
- Before the push, a sweep for what the Windows leg would read differently: every text-mode call in the scripts and repo tests now names UTF-8 (git's output, a non-ASCII file name among it, would otherwise be read in the system's code page), and every `write_text` writes `\n` (a CRLF workflow committed in a test's repository is one the grammar refuses).
- The public-text check read a decorator written after a `\n` escape in a test's source (the letter n, an at sign, then a dotted name) as an email address; the cases in `tests/repo/test_no_skips.py` now name the mark first and decorate with the name.
