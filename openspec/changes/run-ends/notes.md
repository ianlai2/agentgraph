# Notes

## 2026-12-10, task 1.1, the run's wall clock (test-first)

- Steering's order after the template's first bounded live run (it stopped on the template driver's own defects: an unprobed CLI refused by `check_graph`, the human gate held, an implementer dead-lettered after five failures and the run `stalled`).
- The tests failed first: `TypeError: Limits.__init__() got an unexpected keyword argument 'max_run_seconds'` (three tests) and `SystemExit: 2` for `--max-run-seconds`.
- Choices logged: a status of its own (`timed_out`) rather than `failed` with a reason, so a driver reads it without parsing text; off by default, so no run changes unless its operator sets it; paused runs count against it (the wall clock is the run's, not its work's); a run waiting at the human gate is not ended by it, as `_finish` ends only a live run; a run from a mailbox made before runs had a start time has none to measure from and is not ended by it.
- The watchdog stops a call in flight at once (the heartbeat would notice only at its next renewal, a third of a lease later). Eight mutants, all killed; `a-run-end-left-off-the-list` re-anchored on the longer list.
