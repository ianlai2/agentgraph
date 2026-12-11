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
