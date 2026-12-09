# Design

## D1. Drive the synchronous mailbox layer, not the async workers

The workers add timing and threads; the invariants are about the database. The state machine
calls the same methods the workers call (`_claim`, `_apply`, `_fail_batch`) and the same steering
methods the CLI and console call (`Control`), with an injectable clock. That makes each step
deterministic, fast and shrinkable. The async path is already covered by the example tests and by
verify-graph's `one_record_per_call` check.

Rejected: a state machine over `asyncio` workers. Shrinking a failure there is unreliable because
the interleaving isn't part of the example.

## D2. A model alongside the database

The machine keeps a small model: the batches workers hold (with their fencing tokens), terminal
statuses seen, and attempts seen. Every rule checks its own expected outcome against the model,
and the invariants check the whole database after every step.

## D3. Derandomized

`derandomize=True`, a bounded number of examples and steps, and no deadline. CI gets the same
examples every run; widening the search is a local `--hypothesis-seed` or profile change.
