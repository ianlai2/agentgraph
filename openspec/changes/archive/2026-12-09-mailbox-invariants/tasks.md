# Tasks

Test paths are relative to `graph/`. Every test is written first and seen failing on a broken
variant. CI stays green after each task.

## 1. State machine

- [x] 1.1 Add Hypothesis as a dev dependency (runtime stays stdlib-only). Test: `tests/test_guardrails.py` still passes (no runtime import), and `uv sync --locked` works in the vendored job.
- [x] 1.2 `tests/core/test_mailbox_invariants.py`: a `RuleBasedStateMachine` over `Control`, `_claim`, `_apply` and `_fail_batch` with a fake clock, checking the invariants in the spec delta after every step. Derandomized. Test: the machine itself; it passes on the current code.
- [x] 1.3 A named mutant per invariant in `scripts/prove_tests.py`, each killed by the machine. Test: `scripts/prove_tests.py --only <names>`.

## 2. Verification

- [x] 2.1 `scripts/check.sh` green, `openspec validate --all --strict`, repo tests. Evidence: `evidence/2.1-checks.txt`.
- [x] 2.2 Retro with metrics. Evidence: `evidence/2.2-retro.md`. Archive the change as the last commit; the PR stays a draft.

## 3. Steering's review (posted on PR #2 after the night's stop)

- [x] 3.1 `_claim` dead-letters an expired lease at `max_attempts` and never claims past it. Test: `tests/core/test_retry.py::test_an_expired_lease_on_the_last_attempt_is_dead_lettered_not_reclaimed`, seen failing first.
- [x] 3.2 A heartbeat whose renewal raises stops the runner as `lease_lost`, and a stopped runner's result is never applied. Test: `tests/core/test_leases.py::test_a_heartbeat_that_fails_cancels_the_runner_as_lease_lost`, seen failing first (first on the missing cancel, then on the applied result).
- [x] 3.3 The state machine has these:
  - a `StepClock` that moves only when a rule moves it;
  - crash and reopen on the same database;
  - real call, token and GPU-hour limits, through `_handle`;
  - an asserting `steer`;
  - invariants: attempts within the cap, no message lost, an ended run stays ended, calls within budget.
- [x] 3.4 Broken variants, all killed:
  - `mbx-claim-has-no-attempts-cap`, `claim-cap-not-dead-lettered`;
  - `heartbeat-error-swallowed`, `stopped-runner-result-applied`;
  - `mbx-reclaim-keeps-the-token` (restart and exactly-once);
  - `mbx-call-budget-not-checked`, `mbx-spend-budget-not-checked-before-the-call`.
- [x] 3.5 The `ping` idempotency question is answered in `notes.md`.

