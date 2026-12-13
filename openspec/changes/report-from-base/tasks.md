## 1. The workflow judged from the default branch

- [x] 1.1 The guard test, failing first on the workflow as it was (`pull_request`, credentials kept): `tests/repo/test_report_from_base.py`
- [x] 1.2 The report workflow on `pull_request_target`: the default branch checked out, no credentials kept, the head fetched as git data, read-only permissions, no secrets, event fields through `env` only, concurrency keyed on the PR
- [x] 1.3 The guard's mutants: each rule, each way to check out or run the head
- [x] 1.4 The run of the workflow's commands on a scratch history, shown to fail on a workflow that checks out the head

## 2. The judging scripts on the main branch

- [x] 2.1 The four judging scripts, the workflow lint and the PR template, with their tests, as the runner stack has them at b9197a0; the differences named in the PR body
- [x] 2.2 The stack's `ci.yml` revisions as fixtures for the workflow reader's tests
- [x] 2.3 `ci.yml`: the judging scripts' tests and this change's validation

## 3. The other vendor's whole read of PR 11 (8 rows), and checklist items 34 and 35

- [x] 3.1 Row 1: the judge holds a minimum CI (`MINIMUM` in `scripts/check_report.py`): every job of this branch's CI, step for step, on Linux; the job list the report check reads refuses a `ci.yml` below it (a claim is checked against its run's own CI)
- [x] 3.2 Row 2: the workflow reader refuses any line under `steps` it does not read (a step list at another indent, a flow step, a deeper line under a valued key, a flow step list, a job id or key twice); folded values and `env`/`with` blocks are read as YAML reads them, on every revision of `ci.yml`
- [x] 3.3 Row 3: the report workflow's guard lists the workflow, job and step keys, the runner, each `env` value and each step condition
- [x] 3.4 Row 4: the execution proof needs each judge to exit 0 and say it passed, with a body every judge passes; it no longer skips; its control shows it fails when a judge runs the head's script or no judge runs
- [x] 3.5 Row 5: the claims tests carry their own CI fixture; no repo test reads a commit outside this branch
- [x] 3.6 Row 6: diffs are read by position (`added_lines`), so an added line that begins `++ ` is read, by the public-text and claims checks
- [x] 3.7 Row 7: what an HTML comment hides answers no checklist item and is no verdict
- [x] 3.8 Row 8: the guard fails when it saw no job, a job with no step, or not exactly the listed commands
- [x] 3.9 Items 34 (reworded) and 35 word for word from agentic-starter's 8cbd90d; the pin moved there
- [x] 3.10 Item 35 for the judges: `scripts/prove_judges.py`, tested by `tests/repo/test_prove_judges.py`, run by CI; the guard's mutant workflows run its unchanged test

## 4. The other vendor's second read of PR 11 (9 rows, two of them classes seen twice), and item 26

- [x] 4.1 Class A (rows 2 of both reads, and row 5): every line of a workflow fits a positive grammar (`read_workflow`) or is an error; the same workflow written 33 ways YAML allows is read as YAML reads it or refused; the reader is proven on every revision of `ci.yml` on every branch (36 texts); a `changes` job is exempt only when its whole content is a known earlier one
- [x] 4.2 Class B (row 8 of the first read, row 9 of the second): `tests/repo/inventory.py`'s `discovered` fails on an empty list, and a meta-test finds every listing in the repo tests outside it
- [x] 4.3 Row 1: a "ready" verdict is refused when the head changes any judging input against the judge's own commit; the body names each (`check_pr_body.judges`)
- [x] 4.4 Row 3: "ready" needs item 34 answered pass with an isolation probe record on the default branch; otherwise item 34 is the dogfood state and the owner decides
- [x] 4.5 Row 4: the `judges-windows` job, in bash with line ends as committed, in the minimum; a skipped or expected-to-fail repo test fails the run
- [x] 4.6 Rows 6 and 7: the harness requires a passing, unskipped baseline and refuses a tracked link or submodule
- [x] 4.7 Row 8: git's quoted file names are decoded in diff headers; changed names are read with `-z`
- [x] 4.8 Item 26: the checklist is compared with a committed copy pinned by blob id, offline; `scripts/check_canonical.py`, the `canonical` job, compares it with agentic-starter live
