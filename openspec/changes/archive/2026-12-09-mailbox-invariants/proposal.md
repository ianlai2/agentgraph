# Proposal

## Why

The mailbox's guarantees (leases, fencing, retries, dead letters, cancel, hop counts) are tested
one scenario at a time. Phase 1's worst bugs (C19, C26) were interleavings that no example test had
in mind. A property-based state machine explores sequences of operations no one wrote down, and
checks the invariants after every step.

## What Changes

- A Hypothesis state machine drives the real `Orchestrator` mailbox layer: start, ping, pause,
  resume, cancel, claim, complete, fail (retried or not), and clock jumps past leases. A stale worker
  completing reclaimed work is part of the space.
- It checks the mailbox invariants after every step (spec delta below).
- Hypothesis runs derandomized (a fixed seed), so CI never depends on unseeded randomness (C22).
- Every invariant has a named mutant that the state machine kills.

## Capabilities

### Modified Capabilities

- `orchestration-core`: adds a requirement that the mailbox invariants hold under any sequence of
  operations.

## Impact

- `graph/tests/core/test_mailbox_invariants.py` (new), `graph/pyproject.toml` and `uv.lock`
  (Hypothesis, a dev dependency only; the runtime stays stdlib-only).
- No runtime behaviour change, unless the state machine finds a bug; any fix is logged in
  `notes.md` Corrections.
