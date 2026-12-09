# Notes: runner-containment

## Corrections

| # | What went wrong | Class | Fix | Higher-layer check |
|---|---|---|---|---|
| C28 | Phase 1 gave `claude` children unscoped allow rules (`Read`, `Edit`, `Write`, `Bash(git:*)`). The probe showed reads of `~/.ssh` and writes outside the worktree on 2.1.303 and 2.1.340. | allow rule without a scope | `--restricted` and cwd-scoped rules | A scope-lint test over every CLI spec and level |
| C29 | Project settings were loaded from a checkout the implementer wrote (`--setting-sources project`). The probe ran a hook planted in it. | trusting agent-written configuration | `--restricted`; verifier checkouts stripped of agent-tool configuration | The probe's planted hook and allow rules; a strip test |
