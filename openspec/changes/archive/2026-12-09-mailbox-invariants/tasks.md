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


## 4. Steering's verification of `153ff60` (posted on PR #2)

- [x] 4.1 The heartbeat cancels before it logs, and logs in its own `try`. Test: `tests/core/test_leases.py::test_a_heartbeat_whose_error_log_also_fails_still_cancels_the_runner`, seen failing first. Mutant: `heartbeat-logs-before-it-cancels`.
- [x] 4.2 A renewal that raises is retried while the next try can still land before the lease expires. A renewal that finds the lease taken still cancels at once. Test: `tests/core/test_leases.py::test_one_failed_renewal_while_the_lease_is_still_valid_does_not_cancel`, seen failing first. Mutant: `heartbeat-cancels-on-one-failure`.
- [x] 4.3 The crash rule keeps the pre-crash batches, so `complete` and `fail` replay them after the reopen; a claim never reissues a token. Test: `test_a_completion_from_before_a_restart_is_applied_at_most_once`. Mutant: `mbx-restart-gives-back-the-crashed-attempt`.
- [x] 4.4 Every message is in exactly one valid state, and an at-cap expired lease of a running run is dead after one claim pass. Test: `test_an_expired_last_attempt_is_dead_after_one_claim_pass`. Mutant: `mbx-last-attempt-requeued-not-dead`.
- [x] 4.5 The claim's dead-letter UPDATE touches running runs only. Test: `tests/core/test_retry.py::test_a_paused_runs_expired_last_lease_waits_for_the_resume`, seen failing first. Mutant: `dead-letter-touches-a-paused-run`.
- [x] 4.6 A run dead-lettered on the claim path ends `stalled`, the same as one dead-lettered by `_fail_batch`. Choice recorded in `notes.md` and the spec.
- [x] 4.7 The state machine's transition table is written from the spec, not copied from `control.py`.
- [x] 4.8 The lost-lease test steals through `_claim` with the step clock.

## 5. Steering's re-verification of `9c7b703` (fixed on `runner-hardening`, pushed with it)

- [x] 5.1 The heartbeat reads the clock after the renewal returns. Test: `tests/core/test_leases.py::test_a_renewal_that_blocks_past_the_lease_and_then_fails_cancels`, seen failing first. Mutant: `heartbeat-reads-the-clock-before-the-renewal`.
- [x] 5.2 The renewal runs in a thread, on a connection of its own (`Store.own_tx`): the shared connection's transactions would interleave with the event loop's. Test: `test_the_renewal_runs_off_the_event_loop`, seen failing first. Mutant: `heartbeat-renews-on-the-event-loop`.
- [x] 5.3 `steer`'s success branch asserts the source is in the spec's table; the spec now states the transitions. Test: `tests/core/test_mailbox_invariants.py::test_a_paused_run_cannot_be_paused_again`. Mutant: `mbx-a-paused-run-can-be-paused-again`.
- [x] 5.4 A log line that cannot be written goes to stderr. Test: the stderr assertion in `test_a_heartbeat_whose_error_log_also_fails_still_cancels_the_runner`, seen failing first. Mutant: `a-lost-log-line-is-silent`. The claim path's `stalled` end is a test now: `tests/core/test_retry.py::test_a_run_dead_lettered_on_the_claim_path_ends_stalled` (it passed at once: it pins a recorded choice, it does not fix anything).
