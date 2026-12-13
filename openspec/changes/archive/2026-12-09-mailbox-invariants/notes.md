# Notes

## Corrections

Same rules as Phase 1: every correction is logged with a class, and a class seen twice becomes a
check at the highest layer that works.

| # | Date | Source | Class | What happened | Check added |
|---|---|---|---|---|---|
| C39 | 2026-12-09 | self | checked only under the mutant | A new machine rule was run only against the mutant, where an assertion fired first; on clean code it raised `ValueError` cancelling an ended run. Caught by `prove_tests.py`, which runs clean first. | None new: `prove_tests.py --only` already refuses a clean failure. Run clean before mutant by hand too. |
| C40 | 2026-12-09 | CI + check-all | the derandomized search depends on the test file's source | Windows CI timed out at 60 s (fsync per commit). The test-only fix (`synchronous=OFF`, a 300 s timeout) changed the file, so Hypothesis explored other sequences and `mbx-dead-letter-one-attempt-early` survived three times out of three. | Rule `fail_and_retry` makes repeated attempts likely, plus a named sequence `test_a_message_is_dead_only_after_its_last_attempt`. All 7 mutants killed again. Lesson: pin each invariant's separating case as a named test; the machine is a search, not a guarantee. |
| C41 | 2026-12-09 | steering (agentic-starter's vendored CI at `47c15ea`, `f821486`) | [flaky-test] | `test_lost_lease_cancels_the_runner` stole the lease after a fixed 0.2 s sleep. On a slow runner the claim came later, so the steal bumped a queued message, the worker claimed it at the new count, and nothing was ever stolen. Shown by stealing with no yield: the test fails the same way. A test race only; the mailbox did the right thing. | The runner sets an event once it holds the lease; the steal waits for it and must update exactly one leased row. Passed 5 of 5; mutant `lost-lease-not-noticed` still killed. |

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

## 2026-12-09 12:20 UTC — after the archive
- CI at `598ba3d`: Windows timed out in the state machine (60 s per test). Fixed test-side only (C40). The machine runs in 7.6 s locally.
- `mbx-dead-letter-one-attempt-early` then survived (C40) and is killed again. Two named sequences now pin the two cases the search found only by chance.

## 2026-12-09 17:40 UTC — steering's review of this change, fixed

- **Finding 1, a real defect:** `_claim` had no attempts cap. A message whose worker died without reporting was reclaimed on every restart. Now an expired lease at `max_attempts` is dead-lettered inside the claim's transaction, and the claim predicate has `attempts < max_attempts`.
- **Risk 2, a real defect:** a heartbeat exception was swallowed. Now it logs `heartbeat_error`, cancels the runner and records `lease_lost`.
  - Also changed: when the orchestrator stopped a runner (run ended, lease lost or unrenewable), its result is never applied, even if no one else holds the lease. Before, a runner that ignored the cancel and returned could still have its result applied.
- **Risk 4:** the machine uses `StepClock`, not `FakeClock`, so no lease expires because the machine was slow. `FakeClock` stays for the async tests, which sleep in real time.
- **Risks 5 and 6:** `steer` asserts both the refused and the allowed transitions against the same table `Control.set_status` uses. Broken variants were added (see `tasks.md` 3.4).
- **Budgets:** a call that reaches a spending budget ends the run at once. The pre-call check matters only for calls that fail but still spend, so the machine's `invoke` also makes invalid-action calls.
- **Question (`core/control.py:17`): intended.** `_enqueue` is idempotent only when a parent is given, which is how an agent's sends are de-duplicated across a retried apply. A `ping` with no parent is the operator speaking, and two identical notes ("continue", "continue") can both be deliberate, so each is stored.
  - The cost: a console request that is retried at the HTTP level (a double submit) is stored twice. That shows up as one extra hop and is harmless to fencing.
  - If the user wants that suppressed, the fix is a client-supplied request id, not a time-based key. Not changed tonight.
- **The machine still doesn't model** the async heartbeat and watchdog loops or concurrent workers. Those are covered by `test_leases.py` and `test_budgets.py`, not by the machine.


## 2026-12-09 — steering's verification of `153ff60`, eight items fixed (tasks.md section 4)

- **Item 2, the choice:** only a renewal that *raises* is retried, and only while the next try can land before the lease from the claim or the last good renewal runs out. With a lease of L and a heartbeat every L/3, that tolerates one failure. A renewal that finds the lease taken still cancels at once.
- **Item 6, the choice: `stalled`, recorded.** A run whose messages are dead-lettered by the claim ends `stalled`, exactly like one dead-lettered by `_fail_batch`. The watchdog reports both with the dead-letter count. A stalled run can be revived from the console; a failed one cannot. Making only the claim path `failed` would make the two paths disagree. The `dead_letter` event names the cause.
- **Item 7, a gap in the spec (sent to steering):** the spec says an operator can pause, resume or cancel a run, and that steering an ended run is refused. It does not say whether a stalled run can be resumed with `set_status` (`control.py` allows it) or a paused run paused again. The machine asserts only what the spec says.
- **Item 4:** the old `lease_until is not None` check could not fail either: the column defaults to 0. The new invariant checks `lease_until > 0` for a leased message, and `attempts == 0` for a queued one.
- **Items 3 and 4:** the machine now reaches "complete from before a restart" both current (6.2%) and refused (8.6%), and "claim dead-lettered a last attempt" (8.1%). Pinned as named tests anyway (C40).
- **C40 again:** these edits changed the derandomized seed, and `mbx-call-budget-not-checked` and `mbx-spend-budget-not-checked-before-the-call` survived the machine. Both now target pinned sequences: `test_the_call_budget_stops_the_next_call` and `test_a_spending_budget_is_checked_before_the_call`. The 9 other `mbx-*` mutants on the machine were killed in the same run. Twice rule: C40 has now happened twice, so every new mutant on the machine gets a pinned sequence from the start (done for items 3 and 4).

## 2026-12-09 — steering's re-verification of `9c7b703`, four items (tasks.md section 5)

- Fixed on `runner-hardening`, as steering asked, so they ship in that push.
- **Item 2, a choice:** `asyncio.to_thread` alone would have run the renewal on the shared connection from another thread, and its `BEGIN IMMEDIATE ... COMMIT` would interleave with the event loop's own statements on that connection. The renewal opens its own connection per call instead (`Store.own_tx`). One renewal every lease/3 per in-flight call makes that cheap. A cancelled heartbeat's thread can still finish one renewal; its UPDATE is fenced on `status='leased' AND attempts=?`, so after the apply it changes nothing.
- **Item 3, the spec gap closed:** the spec now says only a running run can be paused, and resuming sets a paused or stalled run running. That is what `control.py` does. The machine asserts both directions against the spec's table, written by hand.

## 2026-12-10 — the Windows job's limit (C54's rule, at the restack)
- CI run 48487904570 on 5c1edea: the Windows leg took 18.1 of its 20 minutes, because this branch's Windows leg still proves every mutant (the C54 split is on runner-hardening). The rule is a limit of at least twice the measured time, so `MEASURED["graph"]` is now 18.1 and the graph job's limit 40. Failing first: `job graph: timeout 20 min is under 2x its measured 18.1 min`.
- **C78 [flaky-test], CI run 48558606464 on 7f72990 (graph (windows-latest) red; killed=178 survived=1):** the mutant `human-wait-counts-as-stall` survived on Windows. `test_waiting_on_the_human_is_not_a_stall` watched for 4 stall periods from the run's start, so a slow agent start used up the window before the human's message was queued. Shown locally: with the agent slowed by 1 s the mutant survived (`killed=0 survived=1`). The window now begins once the agent has asked (an event, capped at 10 s) and lasts 10 stall periods; with the same slow agent the mutant is killed. Not prevented at a higher layer on this branch: its Windows leg still proves every mutant, the portable ones included (the C54 split is on runner-hardening).
- **The Windows job's limit, again (the same run):** that leg took 26.0 minutes, so the measured time is 26.0 and the limit 55. Failing first: `job graph: timeout 40 min is under 2x its measured 26.0 min`.
