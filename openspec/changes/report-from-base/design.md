## Context

The report workflow is the only check that reads a PR's body. On `pull_request` it ran with the PR's checkout, so the code judging a PR was that PR's code.

## Decisions

### D1: `pull_request_target`, the default branch checked out, the head as git data
The workflow runs from the default branch: since its change of 2025-11-07, GitHub takes this event's workflow file and default checkout from the repository's default branch, whatever the PR's base. Every command names the PR's base and head by commit (`BASE_SHA`, `HEAD_SHA`) and the checkout fetches every branch, so a stacked PR's diff is still read against its own base. The head is fetched with `git fetch origin refs/pull/<n>/head` (which works for a fork as well) and read only through `git diff`, `git show` and `git cat-file`.
Rejected: checking out the head beside the base (any later step could run it); reading the head through the API only (the scripts read diffs through git, and a rewrite of them to the API would be a larger change with its own risks); checking out the PR's base commit by `ref`, so a stacked PR is judged by its base PR's scripts (it would run code not yet on the default branch, and the guard would have to allow a `ref`: the owner chose the default branch instead).

### D2: read-only, no secrets, no credentials kept
`pull_request_target` can be given a write token; this workflow asks for `contents`, `actions` and `pull-requests` read only, names no secret, and the checkout keeps no credentials, so even a command that ran the head's code would hold nothing to write with.
Rejected: the default permissions (they depend on a repository setting).

### D3: every event field reaches a command through `env`
A PR's title, body and branch name are the author's text. No `${{ }}` expression sits inside a `run` command; each command is one of a fixed list.

### D4: the guard is an allowlist and a run
The guard parses the workflow and refuses anything not on its allowlist (the trigger, the permissions, one action and its two settings, the commands). Each rule has a mutant, among them each way to check out or run the head (`ref:` of the head, `repository:`, `git checkout`, `switch`, `worktree`, `merge`, `pull`, piping a head file to Python). A run of the workflow's own commands on a scratch history, where the head's judging scripts write a canary, shows no canary and HEAD still the default branch.
Rejected: a list of forbidden patterns alone (a new way to run the head would pass it).

### D5: the stack's `ci.yml` history as test fixtures
The check_report tests prove its workflow reader on every revision of `ci.yml` and test it on the runner stack's jobs. The main branch has one revision and none of those jobs, so the stack's 14 revisions are kept under `tests/repo/fixtures/ci-history/`, the newest the sample the structural tests read.
Rejected: weakening the history test to the main branch's one revision.

### D5. One grammar for every workflow, and verdicts the judge does not take alone (the second read)

Two reads found a workflow form the line reader passed over, so by the twice rule every line of a workflow must fit one positive grammar, proven against PyYAML on every revision and on variants of the same meaning; the line reader stays under it as a second layer. The judge holds the minimum, but a head controls what the required steps run, so a change to any judging input, or a test gate not shown isolated by a probe record on the default branch, means the owner reviews it: the judge never takes "ready" alone then.
Rejected: a third patch to the line reader; accepting free text as isolation evidence.

## Risks

- The workflow does not run on this change's own PR, nor on a PR based on it: GitHub runs a `pull_request_target` workflow from the default branch, which has none yet. A throwaway PR based on this branch got no such run. The guard test and its run of the commands stand in for it until it is on the main branch.
- A stacked PR is judged by the default branch's scripts and PR template, so a base PR's change to them judges nothing until it is merged.
- Every PR of the runner stack changes judging inputs, so none is "ready" by the judge alone; the owner reviews each.
- GitHub's default block of `pull_request_target` in public repositories (from 2026-12-02, unless an Actions event policy allows it) would stop the workflow from running at all; allowing it is a repository setting.
