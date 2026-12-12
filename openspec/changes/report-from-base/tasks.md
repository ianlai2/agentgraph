## 1. The workflow judged from the default branch

- [x] 1.1 The guard test, failing first on the workflow as it was (`pull_request`, credentials kept): `tests/repo/test_report_from_base.py`
- [x] 1.2 The report workflow on `pull_request_target`: the default branch checked out, no credentials kept, the head fetched as git data, read-only permissions, no secrets, event fields through `env` only, concurrency keyed on the PR
- [x] 1.3 The guard's mutants: each rule, each way to check out or run the head
- [x] 1.4 The run of the workflow's commands on a scratch history, shown to fail on a workflow that checks out the head

## 2. The judging scripts on the main branch

- [x] 2.1 The four judging scripts, the workflow lint and the PR template, with their tests, as the runner stack has them at b9197a0; the differences named in the PR body
- [x] 2.2 The stack's `ci.yml` revisions as fixtures for the workflow reader's tests
- [x] 2.3 `ci.yml`: the judging scripts' tests and this change's validation
