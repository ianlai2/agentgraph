# report-from-base notes

## Corrections log

| Id | Date | Where | Class | Fix |
|---|---|---|---|---|

## 2026-12-12
- Done: tasks 1.1 to 2.3. The guard failed first on the workflow as the stack has it: 13 of 21 failed, among them `the trigger must be pull_request_target alone, not {'pull_request': ...}` and `the checkout must keep no credentials`. A workflow whose fetch also ran `git checkout -q FETCH_HEAD` failed the run test: `the head's code ran: check_report.pycheck_pr_body.pycheck_public_text.pycheck_claims.py`.
- Watch out: the workflow does not run on this change's own PR, since GitHub takes a `pull_request_target` workflow from the base and the main branch has none yet.
