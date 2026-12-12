# report-from-base notes

## Corrections log

| Id | Date | Where | Class | Fix |
|---|---|---|---|---|
| C1 | 2026-12-12 | proposal, design D1 and Risks, spec, report.yml comment, guard docstring | [platform-behaviour-assumed] | The change said GitHub runs `pull_request_target` from the PR's base. Since its change of 2025-11-07 it runs the workflow file and checkout from the default branch, whatever the base; a throwaway PR based on this branch got no run. Every text now says the default branch, a stacked PR is judged by the default branch's scripts and template, GitHub's default block of the event in public repositories (from 2026-12-02, unless an Actions event policy allows it) is named as a limit, and the run test now models a stacked PR (default branch checked out, the PR's base another branch). The test passed at once on the unchanged workflow, so it proves no new rule; with the fetch also checking out the head it fails on the canary. |
| C2 | 2026-12-12 | the live proof's clean-up, reported to the reviewer | [exit-not-checked] | The throwaway branch was reported deleted from a push's exit, but this environment's proxy refuses a branch delete, by git and by the API, and the branch was still listed. Deleting it is the owner's. No script here deletes a branch; the step is by hand, and a delete now counts only once the branch list no longer shows the branch. |

## 2026-12-12
- Done: tasks 1.1 to 2.3. The guard failed first on the workflow as the stack has it: 13 of 21 failed, among them `the trigger must be pull_request_target alone, not {'pull_request': ...}` and `the checkout must keep no credentials`. A workflow whose fetch also ran `git checkout -q FETCH_HEAD` failed the run test: `the head's code ran: check_report.pycheck_pr_body.pycheck_public_text.pycheck_claims.py`.
- Watch out: the workflow does not run on this change's own PR, since GitHub takes a `pull_request_target` workflow from the base and the main branch has none yet.

## 2026-12-12, later
- Done: C1. The live proof waits until this change is on the main branch.
- Next: the live proof on a throwaway PR against main, once merged and once the event is allowed.
- Watch out: an Actions event policy may block `pull_request_target`; that is a repository setting.
