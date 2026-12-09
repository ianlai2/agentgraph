# Notes

## Corrections

Same rules as Phase 1: every correction is logged with a class, and a class seen twice becomes a
check at the highest layer that works.

| # | Date | Source | Class | What happened | Check added |
|---|---|---|---|---|---|

## Decisions

- Stacked on `terminal-runners` (draft PR #1), per steering's backlog plan; this PR's base is that branch.

## 2026-12-09 09:20 UTC — paused (steering priority)
- Done: state machine `graph/tests/core/test_mailbox_invariants.py` (Hypothesis, derandomized) and 7 named mutants `mbx-*` in `graph/scripts/prove_tests.py`.
- State: 6 of 7 mutants killed. `mbx-stale-failure-dead-letters` survives, both alone and in parallel. An earlier parallel run reported `mbx-completion-ignores-fencing` survived, though it is killed alone; not reproduced in two later parallel runs. Treat as an open flake question.
- Paused because steering's Phase 1 review (PR #1) found 6 containment defects; `runner-containment` comes first.
- Next: make the search reach a stale failure on a message whose attempts are already at the last try (the case the mutant breaks); then rerun all 7 mutants three times in parallel to settle the flake; then check.sh, push, and open the draft PR.
