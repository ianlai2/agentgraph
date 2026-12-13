# Tasks

Each: a test seen failing first, the smallest change that passes, and a named mutant per guarantee.

## 1. The run's wall clock

- [x] 1.1 `Limits.max_run_seconds`, measured from the run's recorded start; checked before every call and by the watchdog, which stops a call in flight; the run ends `timed_out`, the limit named; off unless set; `graph serve --max-run-seconds`.

## 2. A dead-lettered run says so

- [x] 2.1 A run that goes quiet with a dead-lettered message ends `dead_lettered`, its result naming the node and its last error; `stalled` stays for nothing pending and nothing dead; both revive as before.

## 3. CI time

- [x] 3.1 A measured proposal, no change: the Windows `graph` job and the mailbox machine copy, from a run's log.
- [x] 3.2 Longest mutants first: `prove_tests.py --cache DIR` keeps each mutant's last time per platform and starts the longest first (one with no time first of all); CI caches the directory.
- [x] 3.3 The mailbox machine's Hypothesis examples, one database per mutant in the same cache, replayed first; the machine's search pinned by a seed, as `derandomize` forbids a database.
- [x] 3.4 The Windows leg's slowest test files (`graph/scripts/slow_tests.txt`) run in a job of their own, `graph (windows-latest, slow tests)`, and the Windows `graph` job runs every other test; one list serves both, and a CI rule with mutants keeps both on Windows.
- [x] 3.5 Re-measure from that run and set each changed job's limit to about twice its measured time.


## 4. After the template's fourth live attempt (steering)

- [x] 4.1 The run record keeps a refusal whole, redacted; the retry prompt keeps its first 500 characters (`PROMPT_ERROR_CHARS`, why 500 beside it).
- [x] 4.2 A finishing node may end a run as failed: `fail` in the action, the status `goal_failed`, validated like `final`; listed in the migration note.
- [x] 4.3 A node that requires an artifact gets it whole in its prompt, referenced or not; an artifact inlined only because a message names it is cut at the limit with its size and hash said; in the migration note.
- [x] 4.4 The real-time rule counts a run reached on the real clock, directly or through a test helper at any depth, per file against a budget that only goes down; it fails on the gate-reads tests as they were at 7c3d147, and the gate-reads tests run on a scripted clock.
- [x] 4.5 Codex round 16: the spec said an artifact the system prompt names is inlined in full; the code cuts it at the inline limit unless the node requires it. The spec now says so, with the cut's notice as a scenario, and the cut test covers an artifact the system prompt names.
- [x] 4.6 Codex round 17, rows 2 and 3: the real-clock rule counts a call whose `**` is anything but its function's own (`fast_limits(**{})`) as naming no clock, and reads a builder, a helper or `Orchestrator` under an import's `as`, a module-level alias or a module attribute; a builder's own definition is its caller's. Six fixtures added; mutants `any-expansion-passes-limits-on`, `an-imported-alias-is-not-resolved`, `an-assigned-alias-is-not-resolved`, `a-module-attribute-call-is-not-read`, and the three 4.4 mutants retargeted.
