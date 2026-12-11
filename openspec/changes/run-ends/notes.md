# Notes

## 2026-12-10, task 1.1, the run's wall clock (test-first)

- Steering's order after the template's first bounded live run (it stopped on the template driver's own defects: an unprobed CLI refused by `check_graph`, the human gate held, an implementer dead-lettered after five failures and the run `stalled`).
- The tests failed first: `TypeError: Limits.__init__() got an unexpected keyword argument 'max_run_seconds'` (three tests) and `SystemExit: 2` for `--max-run-seconds`.
- Choices logged: a status of its own (`timed_out`) rather than `failed` with a reason, so a driver reads it without parsing text; off by default, so no run changes unless its operator sets it; paused runs count against it (the wall clock is the run's, not its work's); a run waiting at the human gate is not ended by it, as `_finish` ends only a live run; a run from a mailbox made before runs had a start time has none to measure from and is not ended by it.
- The watchdog stops a call in flight at once (the heartbeat would notice only at its next renewal, a third of a lease later). Eight mutants, all killed; `a-run-end-left-off-the-list` re-anchored on the longer list.

## 2026-12-10, task 2.1, a dead-lettered run says so (test-first)

- The tests failed first: `assert 'stalled' == 'dead_lettered'`, the result reading `no pending messages and no final answer (1 dead-lettered)`, naming neither the node nor its error.
- A run that goes quiet with a dead-lettered message ends `dead_lettered`; its result counts the dead messages, names each node once and the last one's error (capped at 300 characters; the error was redacted when it was stored). `stalled` is kept for nothing pending and nothing dead. Both are revived by an instruction and can be resumed or cancelled (`QUIET` in control); the console shows both as active.
- Choice logged: the count is over the run's life, so a revived run that goes quiet again still names the messages dead before its revival.
- Six tests that expected `stalled` for a dead-lettered run now expect `dead_lettered`; three were renamed so their names say so, and their mutants follow them. Six new mutants, all killed; five re-anchored on the new code.
- Correction R1 [copied-list] (C66's class, found while widening a test): the test that every end status is published and styled read a hand-written copy of four statuses, so the console never styled `ungated` or `accepted`, nor would it have styled the two new ones. The test now reads the orchestrator's list itself, the console styles all of them, and two mutants (a new end unstyled; `ungated` and `accepted` unstyled) are killed.

## 2026-12-11 — Claude Code: task 3.1, a measured proposal to shorten CI (no change made)

Measured from the job logs and step times of run 48673164922 (runner-hardening at 1372ed4) and run 48564339059 (mailbox-invariants at a73fa35). Nothing below has been built; each item says what it would save and what it would cost. None of them drops a check.

**Where the time goes**
- Windows `graph` job at a73fa35: 1124 s, of which 942 s was the mutant step, which ran all 179 mutants on Windows. pytest took 151 s.
- Windows `graph` job at 1372ed4: 418 s. The Windows leg now proves only its own 25 mutants (46.5 s of runs). pytest takes 355 s for 591 tests. The 15 slowest tests take 196 s:
  - ten `test_codex_probe.py` tests take 123.8 s, each starting a fake codex and its stand-in server;
  - `TestMailboxInvariants`, the mailbox state machine, takes 42.4 s on Windows and 9.0 s on Linux;
  - `test_verify_graph.py::test_the_mailbox_is_removed_unless_kept` takes 14.1 s.
- Linux `graph` job: 517 s. pytest takes 155 s, and the 377 mutants take 354 s of wall time for 889.8 s of runs, 4 at a time.
- `vendored` job: 583 s. It is the same pytest, plus all 377 mutants again in the copy: 955.0 s of runs.
- The seven `mbx-*` mutants, all killed by the mailbox state machine, make up 287 s of the 15 slowest mutant runs in each Linux job. The largest is `mbx-dead-letter-one-attempt-early` at 129.7 s, and it is each job's long pole.

**Proposals, cheapest first**
1. *Schedule the longest mutants first* (`prove_tests.py`, which today runs them in list order). It would order by the times the job summary already records, and fall back to list order when there are none. Wall time is bounded by the larger of the total runs divided by 4 (about 222 s) and the long pole (130 s). Estimate: about 130 s saved in each of the Linux `graph` and `vendored` jobs. No check changes.
2. *Cache the Hypothesis example database for the mailbox machine* (`actions/cache`, keyed on `test_mailbox_invariants.py` and the machine's code). A mutant run would replay the stored failing example instead of searching for it. The machine still runs and still kills every `mbx-*` mutant. Only the search is skipped, and a cold cache searches as today. Estimate: most of the 287 s of `mbx-*` runs on a warm cache, about 70 s of wall time per Linux job and about 25 s of the 42 s machine run on Windows. Cost: `prove_tests.py`'s snapshot would need the database path passed in, and a stale entry only costs a search.
3. *Split the Windows pytest across two parallel jobs*: `test_codex_probe.py` and the mailbox machine (about 166 s) in one, everything else in the other. The Windows critical path would go from about 418 s to about 260 s, for one more runner start (about 30 s) and a second required check name. I prefer this to `pytest-xdist`, which would add a dev dependency and is untested against the wait budget and the shared temporary folders.
4. *Put the Windows limit back to twice the measured time.* That would be 15 min, against today's 25 min on this branch and 55 min on PR 2. The rule only needs at least twice; this only shortens a hung job.

**Not proposed: a decision for the owner.** The `vendored` copy could reuse the Linux job's mutant result when `graph/`'s tree hash is identical. That saves about 390 s, but the copy would no longer prove its own mutants in its own layout, which is part of what "passes its own checks when copied out alone" means today.

## 2026-12-11 — Claude Code: tasks 3.2 to 3.4, the speed work steering approved (no check dropped)

- Test-first: `test_mutants_run_longest_first_by_the_times_the_cache_recorded` failed with `TypeError: prove() got an unexpected keyword argument 'cache'`, `test_each_mutant_run_keeps_its_own_hypothesis_examples` with `TypeError: run_mutant() takes 2 positional arguments but 3 were given`, and `test_the_mailbox_machine_uses_the_example_database_it_is_given` printed `None` for the machine's database.
- Found on the way: Hypothesis refuses an example database when `derandomize=True` (`InvalidArgument: derandomize=True implies database=None`). The machine's search is now pinned by `@seed(SEARCH_SEED)` with no database, except where a mutant run names one. With seed 0 every one of the ten mutants whose test is the machine is still killed from a cold cache.
- Measured locally, ten machine mutants, four at a time: cold cache 207.8 s of runs (67 s wall); warm cache 6.8 s of runs (9 s wall). The warm runs replay the failing example each mutant's last run saved.
- One database per mutant: Hypothesis drops a saved example that no longer fails, so a shared database would lose one mutant's example to another's run.
- CI caches `.prove-cache` per OS (`actions/cache`, a new key each run, restoring the latest). A pull request's first run, or one after the cache expires, is cold and searches as before.
- 3.4: `graph/scripts/slow_tests.txt` names the two files (ten codex-probe tests at 123.8 s and the machine at 42.4 s on Windows, from run 48673164922). `check.sh` reads `GRAPH_SHARD`: `fast` leaves them out, `slow` runs only them, and `all` (Linux, the vendored copy, local runs) runs everything.
- The new job `graph (windows-latest, slow tests)` is in `check_report.FULL_JOBS` and its checking step in `CHECK_STEPS`. The test that reads the steps off ci.yml now names a job by its `name`, as GitHub does.
- Three CI-cost mutants cover the shards: the slow tests run on Linux; the slow tests are left out and not run; Linux leaves them out. Its measured time is an estimate (4 min) until 3.5 measures it.
- Found by the claims check before the push: with the new job in `FULL_JOBS`, every green claim on an earlier run failed (14 of them), because those runs never had the job. A job added later (`ADDED_LATER`) is now required of every run that lists it. `test_a_job_added_later_is_required_of_every_run_that_has_it` failed first (`full CI run 123 has no green graph (windows-latest, slow tests)`). Two hand mutants were killed: never required, and always required.
- 3.5, measured. CI run 48687960810 on 756b2b2 (cold cache): graph (windows-latest) 3.5 min, its slow tests 4.9, graph (ubuntu-latest) 10.2, vendored 10.3. CI run 48691286685 on a74483a: 3.7, 4.2, 7.8 and 9.1. CI run 48692646960 on 55e2ca9: 4.2, 5.4, 8.9 and 7.6. Before the split the Windows graph job took about 13 min with every test in it; the leg now takes the longer of its two jobs, at most 5.4 min. The limits are about twice the longest measured time: the Windows graph job 9 min and Linux 25 (one matrix job, its limit given per system in the one form the CI-cost rule reads), the slow tests 11; vendored stays 25. Mutants: `windows-timeout-under-the-measured-time`, `linux-gets-the-windows-timeout`, `a-timeout-in-another-form`, `slow-tests-timeout-under-the-measured-time`.
- Codex round 11 superseded two parts of 3.4: the required jobs are read from ci.yml at each run's commit (`ADDED_LATER` and the kept list are gone), and the shard rule checks the test ids each job runs, not the text of `GRAPH_SHARD` (C95 in the runner-hardening notes).

## 2026-12-11 — Claude Code: the speed work re-measured (steering's order)
- Three green runs at the round 11 to 13 heads (48695452434, 48698550273, 48700862460; attempt 1 each): Windows graph 4.0, 4.4, 4.4 min; its slow tests 5.8, 5.1, 5.4; ubuntu graph 7.7, 7.9, 7.5; vendored 7.5, 7.6, 7.6; openspec 0.5, 0.3, 0.3; docker 0.2.
- The slow-tests job's 5.8 min broke the rule (a limit at least twice the measured time): `MEASURED` took 5.8 first and `test_ci_cost` failed ("timeout 11 min is under 2x its measured 5.8 min"); its limit is now 12. Windows graph 4.4 stays under its 9; ubuntu and vendored stay well under 25.
- Against the 13 min the Windows leg took before the split, the Windows jobs now take at most 4.4 and 5.8 min, in parallel.


## 2026-12-11 — after the template's fourth live attempt: items 4.1 and 4.2 (Claude)

- 4.1 red first: `test_the_record_keeps_a_refusal_whole_and_the_retry_prompt_its_first_500_characters` failed with `assert ('the-reason-at-the-end' in "EdgeViolation: a may not message 'why why ...why wh")`: the record held the same 500 characters as the prompt. Cause: `redact` cut every refusal to 500 before either saw it, and the record cut `detail` again. Fix: the refusal is redacted whole; `_fail_batch` cuts what the retry prompt repeats (`PROMPT_ERROR_CHARS`); the record keeps it whole. The `error` event keeps its 500-character cut (not asked; the record is the place to read the whole). Mutants: `the-record-cuts-the-refusal`, `the-refusal-is-cut-before-the-record`, `the-retry-prompt-repeats-the-whole-refusal`.
- Why 500 in the prompt: every refusal starts with its reason; what may follow is quoted agent output up to the runner's output cap, which would grow every retry prompt by its size. 500 is runner hardening 4.1's bound, not measured.
- Watch out: a run of 48 or more letters with no space reads as base64 to `redact`; the test's filler is spaced for that reason.
- 4.2, what `graph/` offered before for "this run is finished and it failed": nothing an agent could use. A finisher's `final` ended a run only `done` (or its capped forms: `inconclusive`, `ungated`, `accepted`, or waiting for the human); `failed` was set only by the orchestrator for a spent budget or the hop limit; an operator could cancel. A finisher that wrote a FAIL outcome and no `final` left the run `running` until it went quiet and ended `stalled` after `stall_seconds`, as the template's third and fourth attempts showed.
- 4.2 red first: the five new tests in `test_run_ends.py` failed: `assert ('stalled', '...to revive it') == ('goal_failed', 'accuracy 0.41 < 0.9')` (twice), `assert ('ok', False) == ('edge_violation', True)` for a non-finisher's `fail`, both validation cases taken as `ok`, and the schema had no `fail`. Fix: `fail` in `ACTION_SCHEMA` (required, empty string when unused, as strict schemas need every property listed), checked in `_validate` beside `final`, and `_after` ends the run `goal_failed` before any `final` handling. It asks for no verdict: it claims no pass. Mutants: `the-fail-end-is-not-applied`, `a-fail-end-asks-for-a-verdict`, `a-node-that-may-not-finish-ends-a-run-failed`, `final-and-fail-together-are-taken`, `a-fail-that-is-not-a-string-is-taken`, `the-schema-has-no-fail`, `the-prompt-does-not-tell-others-to-leave-fail-empty`; `a-run-end-left-off-the-list` and `the-console-does-not-style-a-new-end` re-anchored.
- Decision (conservative, logged): the status is `goal_failed`, not the existing `failed`, so a reader can tell a finisher's verdict on the goal from a spent budget or the hop limit.
