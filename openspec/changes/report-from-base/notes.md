# report-from-base notes

## Corrections log

| Id | Date | Where | Class | Fix |
|---|---|---|---|---|
| C1 | 2026-12-12 | proposal, design D1 and Risks, spec, report.yml comment, guard docstring | [platform-behaviour-assumed] | The change said GitHub runs `pull_request_target` from the PR's base. Since its change of 2025-11-07 it runs the workflow file and checkout from the default branch, whatever the base; a throwaway PR based on this branch got no run. Every text now says the default branch, a stacked PR is judged by the default branch's scripts and template, GitHub's default block of the event in public repositories (from 2026-12-02, unless an Actions event policy allows it) is named as a limit, and the run test now models a stacked PR (default branch checked out, the PR's base another branch). The test passed at once on the unchanged workflow, so it proves no new rule; with the fetch also checking out the head it fails on the canary. |
| C2 | 2026-12-12 | the live proof's clean-up, reported to the reviewer | [exit-not-checked] | The throwaway branch was reported deleted from a push's exit, but this environment's proxy refuses a branch delete, by git and by the API, and the branch was still listed. Deleting it is the owner's. No script here deletes a branch; the step is by hand, and a delete now counts only once the branch list no longer shows the branch. |
| C3 | 2026-12-13 | reading the pinned template's commit | [rule-broken-by-fallback]: a `git cat-file || git fetch` line ran `git fetch` in the template repository's local checkout, where this work writes nothing; it wrote that checkout's FETCH_HEAD and fetched no commit | the template's files are read through the API at the pinned commit; nothing is run in that checkout |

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
