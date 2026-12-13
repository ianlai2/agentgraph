## Why

The report workflow judges a PR's body: its verdict line against a CI run, its checklist, its public text, and the run results it claims. It ran on `pull_request`, from the PR's own checkout, so a PR could change the scripts that judge it, or the workflow that runs them, and be judged by its own changes. A PR body had to name such a change (F53), but a PR that also removed that rule was not caught. The owner decided the judges run from the base. GitHub runs `pull_request_target` from the repository's default branch (since its change of 2025-11-07), so the judges are the default branch's: a PR's own changes never judge it, and the base's copy judges it only when the base is the default branch.

## What Changes

- The report workflow runs on `pull_request_target`: the workflow file and the scripts it runs are the default branch's, whatever the PR's base. It checks out the default branch, keeps no credentials, fetches the PR's head as git data only (diffs and files read through git) and never checks out or runs the head's tree. Its token is read-only, and it uses no secrets.
- The judging scripts the workflow runs, and their tests, come to the main branch: `scripts/check_report.py`, `scripts/check_pr_body.py`, `scripts/check_public_text.py`, `scripts/check_claims.py`, with `scripts/lint_workflows.py` and the PR template the body check reads.
- A guard test holds the workflow to this, with mutants: the trigger, read-only permissions, no secrets, one checkout of the default branch keeping no credentials, a fixed list of commands, and a run of the workflow's commands on a scratch history where the head's scripts write a canary.
- A `ci.yml` that runs those tests and validates this change, so its runs can back a report.

## Out of scope

- `ci.yml` stays the PR's own code: a PR can still change the jobs that test it. The report check reads the jobs from `ci.yml` at the run's commit.
- A stacked PR is judged by the default branch's scripts and PR template, not by its base PR's: a change to them in a base PR judges nothing until it reaches the default branch.
- From 2026-12-02 GitHub blocks `pull_request_target` by default in public repositories unless an Actions event policy allows it (its changelog of 2026-11-02; not observed here). Allowing it is a repository setting, outside this change.
- Making the report a required check is a repository setting, outside this change.
- The runner work (agent runners, the containment and gate work) comes on top of this, in its own PR.
