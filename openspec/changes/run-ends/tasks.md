# Tasks

Each: a test seen failing first, the smallest change that passes, and a named mutant per guarantee.

## 1. The run's wall clock

- [x] 1.1 `Limits.max_run_seconds`, measured from the run's recorded start; checked before every call and by the watchdog, which stops a call in flight; the run ends `timed_out`, the limit named; off unless set; `graph serve --max-run-seconds`.

## 2. A dead-lettered run says so

- [x] 2.1 A run that goes quiet with a dead-lettered message ends `dead_lettered`, its result naming the node and its last error; `stalled` stays for nothing pending and nothing dead; both revive as before.

## 3. CI time

- [x] 3.1 A measured proposal, no change: the Windows `graph` job and the mailbox machine copy, from a run's log.
