# Proposal

## Why

The template's first bounded live run on agentgraph (vendored at 56005bb) stopped on its own driver's defects, and it showed two gaps in how a run ends (steering, after that run):

- Nothing bounds a whole run in time. There is a call budget and a per-call timeout (1800 s by default), so a run of many slow calls, or one waiting on a lease, runs as long as its calls allow.
- A run whose node was dead-lettered ends `stalled`, the same as a run with nothing pending, and its result counts the dead messages without naming them. A driver has to infer a dead run from its artifacts.

## What Changes

- `Limits.max_run_seconds` (off by default; `graph serve --max-run-seconds`): a wall clock for the whole run, measured from its start. It is checked before every call, like the budgets, and by the watchdog, which stops a call in flight at once. A run past it ends `timed_out`, with the limit named.
- A run that goes quiet with a dead-lettered message ends `dead_lettered`, its result naming the node and its last error; `stalled` stays for a run with nothing pending and nothing dead. Both statuses are on the orchestrator's one list, so notify publishes them and the console styles them.

## Impact

- `graph/agentgraph/core/` (types, store, control, orchestrator), the CLI, the console's styles.
- The runs table gains a `started` column; a mailbox made before it gains it when opened.
