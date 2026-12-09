# Spec Delta

## Purpose

Moves work between agents in a graph durably and safely. Messages survive
crashes and are retried within limits. Every run ends in a known state that a
human can steer.

## ADDED Requirements

### Requirement: The mailbox keeps its invariants under any sequence of operations
Under any sequence of steering, claims, completions, failures and lease expiries, the mailbox SHALL keep its invariants: each message has one known status; done, dead and cancelled messages never change; attempts never decrease; a run's hop count equals its stored messages; a cancelled run holds no queued or leased messages; a claim takes only ready messages of one running run for one agent; and a stale worker's completion or failure changes nothing.

#### Scenario: Stale completion after reclaim
- **GIVEN** a worker holds a batch, its lease expires, and another worker claims the same messages
- **WHEN** the first worker completes its batch
- **THEN** the completion is refused as `lease_lost`, and no message, artifact or status changes

#### Scenario: Failure after the run is cancelled
- **GIVEN** a worker holds a batch and the run is then cancelled
- **WHEN** the worker fails its batch without retry
- **THEN** its messages stay `cancelled`, not `dead`

#### Scenario: Random operation sequences
- **GIVEN** a two-agent graph and the Hypothesis state machine
- **WHEN** it runs its derandomized examples
- **THEN** every invariant holds after every step

#### Scenario: Each invariant is proven
- **GIVEN** a named mutant that breaks one invariant
- **WHEN** the state machine runs against it
- **THEN** it fails
