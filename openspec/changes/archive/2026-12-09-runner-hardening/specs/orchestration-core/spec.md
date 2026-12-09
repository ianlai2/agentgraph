# Spec Delta

## MODIFIED Requirements

### Requirement: The gate artifact is reserved and a missing gate is plain
Only the verifier handoff SHALL produce `gate`. A verdict from a verifier with no test command SHALL be recorded with gate `inconclusive` (an older `none` reads the same), the run log SHALL say a `final` was accepted without a test gate, and the run's result SHALL begin `[inconclusive: no test gate ran]`. A verdict whose gate is NULL SHALL NOT satisfy `final`.

#### Scenario: A verdict with no gate is recorded as such
- **GIVEN** a verifier with no test command that passes the handoff
- **WHEN** the coordinator sends `final`
- **THEN** the run ends, its record's gate is `inconclusive`, its result begins `[inconclusive: no test gate ran]`, and the log says it ended without a test gate

### Requirement: Every runner invocation is recorded
Each invocation SHALL append a run record, with the columns in design D5, to a runs database separate from the mailbox database. Each record SHALL carry one outcome: `ok`, `invalid_action`, `edge_violation`, `runner_error`, `auth_error`, `rate_limited`, `timeout`, `budget_exceeded`, `precondition_missing`, `cancelled`, `lease_lost` or `hop_limit`. Closing the orchestrator SHALL close both databases.

#### Scenario: Records outlive the mailbox
- **GIVEN** a finished run with run records
- **WHEN** the mailbox database file is deleted
- **THEN** the run records are still readable from the runs database

#### Scenario: Invalid output is classified
- **GIVEN** a runner whose output is not a valid action
- **WHEN** it is invoked
- **THEN** a run record with outcome `invalid_action` is stored, and the messages are retried

#### Scenario: A call in flight at shutdown is recorded
- **GIVEN** an agent mid-call when the workers stop
- **WHEN** the worker stops
- **THEN** a run record with outcome `cancelled` is stored for that call, so there is one record per counted call

#### Scenario: Verdicts and test gates are recorded
- **GIVEN** a verifier that runs behind the handoff wrapper with a test command
- **WHEN** it is invoked
- **THEN** its run record carries the SHA it actually checked out, the test gate's result (`pass` or `fail`) and the verifier's verdict (`pass`, `fail` or `unclear`)

#### Scenario: Closing releases both databases
- **GIVEN** an orchestrator
- **WHEN** it is closed
- **THEN** neither the mailbox nor the runs database stays open

## ADDED Requirements

### Requirement: One action is bounded and lands only within the hop limit
An action SHALL send at most `max_sends_per_action` messages and write at most `max_artifacts_per_action` artifacts (20 each by default); more is an invalid action. An action whose messages would take the run past `max_hops` SHALL NOT be applied at all: the call is recorded as `hop_limit` and the run ends as failed naming the hop limit.

#### Scenario: Too many sends in one action
- **GIVEN** a limit of 2 sends per action and a runner that sends 3
- **WHEN** its action is validated
- **THEN** the call is recorded as `invalid_action` and nothing is sent

#### Scenario: The message past the hop limit is never stored
- **GIVEN** a run with a limit of 3 messages and agents that keep messaging each other
- **WHEN** an action would store the fourth
- **THEN** the run holds 3 messages, the call is recorded as `hop_limit`, and the run fails naming the hop limit

### Requirement: Parallel calls share the run's GPU-hours
The calls of one run in a process SHALL charge one pool of the run's remaining GPU-hours as they use them, so calls running at once cannot each spend the whole remainder. A call SHALL stop once the pool is empty.

#### Scenario: Two jobs at once
- **GIVEN** a run with 1.0 GPU-hour left and two jobs that start together and spend until told to stop
- **WHEN** both run
- **THEN** together they spend about 1.0 GPU-hour, not 2.0, and the run fails naming the GPU-hours budget
