# Notes

## Corrections

Same rules as Phase 1: every correction is logged with a class, and a class seen twice becomes a
check at the highest layer that works.

| # | Date | Source | Class | What happened | Check added |
|---|---|---|---|---|---|
| C39 | 2026-12-09 | self | checked only under the mutant | A new machine rule was run only against the mutant, where an assertion fired first; on clean code it raised `ValueError` cancelling an ended run. Caught by `prove_tests.py`, which runs clean first. | None new: `prove_tests.py --only` already refuses a clean failure. Run clean before mutant by hand too. |

## Decisions

- Stacked on `terminal-runners` (draft PR #1), per steering's backlog plan; this PR's base is that branch.

## 2026-12-09 09:20 UTC — paused (steering priority)
- Done: state machine `graph/tests/core/test_mailbox_invariants.py` (Hypothesis, derandomized) and 7 named mutants `mbx-*` in `graph/scripts/prove_tests.py`.
- State: 6 of 7 mutants killed. `mbx-stale-failure-dead-letters` survives, both alone and in parallel. An earlier parallel run reported `mbx-completion-ignores-fencing` survived, though it is killed alone; not reproduced in two later parallel runs. Treat as an open flake question.
- Paused because steering's Phase 1 review (PR #1) found 6 containment defects; `runner-containment` comes first.
- Next: make the search reach a stale failure on a message whose attempts are already at the last try (the case the mutant breaks); then rerun all 7 mutants three times in parallel to settle the flake; then check.sh, push, and open the draft PR.

## 2026-12-09 11:55 UTC — resumed after `containment-followup`
- Rebased onto `containment-followup` (clean). Fixed the ruff import order that made PR #2 red.
- Why `mbx-stale-failure-dead-letters` survived: dropping `status='leased' AND attempts=?` changes only a message whose attempts still equal the stale token but whose status changed without a new claim. That is a run cancelled while a worker holds its batch. The search rarely produced it. Added the rule `cancel_a_held_run` and the named test `test_a_failure_after_the_run_is_cancelled_changes_nothing` (a spec scenario too). The machine alone now kills the mutant.
- Flake question: all 7 `mbx-*` mutants killed in 3 parallel rounds (21 of 21). It did not recur.
- `check-all`: 325 passed, 164 of 164 mutants, 85 repo tests. Tasks 1.1 to 1.3 ticked.
- Next: 2.1 evidence, 2.2 retro, archive.
