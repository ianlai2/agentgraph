# Feature map

Where each behaviour lives: feature → code → tests → spec requirement. One file
per capability (`openspec/specs/<capability>/` once archived, or the active
change's `specs/<capability>/` before that).

- [orchestration-core.md](orchestration-core.md): mailbox, leases, retries, budgets, steering, records
- [agent-runners.md](agent-runners.md): headless CLI runners, processes, containment, jobs, handoff
- [pr-report.md](pr-report.md): the judges of a PR, run from the default branch
- [graph-cli.md](graph-cli.md): the `graph` command, status, dry run

`tests/repo/test_features_map.py` fails if a path here stops existing, or if a
spec requirement is missing from every table. Paths are from the repo root; a
test may be a file or `file::test_name`.
