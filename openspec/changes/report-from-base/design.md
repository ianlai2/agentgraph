## Context

The report workflow is the only check that reads a PR's body. On `pull_request` it ran with the PR's checkout, so the code judging a PR was that PR's code.

## Decisions

### D1: `pull_request_target`, the base checked out, the head as git data
The workflow runs from the base: GitHub takes this event's workflow file from the base branch, and the default checkout is the base branch. The head is fetched with `git fetch origin refs/pull/<n>/head` (which works for a fork as well) and read only through `git diff`, `git show` and `git cat-file`.
Rejected: checking out the head beside the base (any later step could run it); reading the head through the API only (the scripts read diffs through git, and a rewrite of them to the API would be a larger change with its own risks).

### D2: read-only, no secrets, no credentials kept
`pull_request_target` can be given a write token; this workflow asks for `contents`, `actions` and `pull-requests` read only, names no secret, and the checkout keeps no credentials, so even a command that ran the head's code would hold nothing to write with.
Rejected: the default permissions (they depend on a repository setting).

### D3: every event field reaches a command through `env`
A PR's title, body and branch name are the author's text. No `${{ }}` expression sits inside a `run` command; each command is one of a fixed list.

### D4: the guard is an allowlist and a run
The guard parses the workflow and refuses anything not on its allowlist (the trigger, the permissions, one action and its two settings, the commands). Each rule has a mutant, among them each way to check out or run the head (`ref:` of the head, `repository:`, `git checkout`, `switch`, `worktree`, `merge`, `pull`, piping a head file to Python). A run of the workflow's own commands on a scratch history, where the head's judging scripts write a canary, shows no canary and HEAD still the base.
Rejected: a list of forbidden patterns alone (a new way to run the head would pass it).

### D5: the stack's `ci.yml` history as test fixtures
The check_report tests prove its workflow reader on every revision of `ci.yml` and test it on the runner stack's jobs. The main branch has one revision and none of those jobs, so the stack's 14 revisions are kept under `tests/repo/fixtures/ci-history/`, the newest the sample the structural tests read.
Rejected: weakening the history test to the main branch's one revision.

## Risks

- The workflow does not run on this change's own PR: GitHub runs a `pull_request_target` workflow from the base, and the main branch has none yet. The guard test and its run of the commands stand in for it until it is on the main branch.
