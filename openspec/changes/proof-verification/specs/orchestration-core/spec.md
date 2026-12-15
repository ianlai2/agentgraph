## ADDED Requirements

### Requirement: A run's verdict is the proof checkers'
A verifier (the prover) SHALL take its verdict, `proved`, `failed` or `unreviewed`, from agentgraph's own proof checker, run on a fresh read-only checkout of exactly the handed-off commit through the gate's sandbox; with no checkers or no readable report it SHALL be `failed`. The agent's own word SHALL decide nothing. A run with a verifier SHALL end `done` only on `proved` and a test gate proven isolated. An agent's vendor SHALL be recorded and decide nothing.

#### Scenario: The agent's pass decides nothing
- **GIVEN** a prover agent that writes `pass` and a checker that reports `failed`
- **WHEN** the coordinator sends `final`
- **THEN** the action is rejected naming the verdict `failed`, and the run does not end `done`

#### Scenario: A prover with no checkers fails closed
- **GIVEN** a verifier given no TLC or Dafny
- **WHEN** it is invoked
- **THEN** its run record's verdict is `failed`

#### Scenario: A checker of the implementer's vendor loads
- **GIVEN** an implementer and a verifier, judge or auditor on one vendor, or on a model no vendor is known for
- **WHEN** the graph is loaded without any override
- **THEN** it loads, and the override, if given, is only recorded

### Requirement: The proof checker fails closed on each rule
The checker SHALL apply the pass rule of docs/proof-verification-spec.md and give `proved` only when each of its rules holds. A needed checker that is not given, or a TLC violation it searched past, SHALL fail it. Given a base, a statement changed since it without the PR body's accept of its fingerprint SHALL make it `unreviewed`. It SHALL never write the checkout.

#### Scenario: A seeded bug that is not rejected
- **GIVEN** a TLA+ invariant whose seeded-bug spec TLC does not reject, or rejects for another reason
- **WHEN** the checker runs
- **THEN** its verdict is `failed`, naming the bug spec

#### Scenario: A violation TLC searched past
- **GIVEN** a cfg that checks a false invariant and a true one, which TLC runs with `-continue` and which says "No error has been found" and exits 0
- **WHEN** the checker runs
- **THEN** its verdict is `failed`, the false property is `failed` and the true one is not

#### Scenario: Changed statements without the owner's accept
- **GIVEN** models that hold and a statement changed against the base with no accept of its fingerprint
- **WHEN** the checker runs
- **THEN** its verdict is `unreviewed`, naming the changed id and printing its fingerprint

### Requirement: A final is checked again when it is applied
The commit a `final` was checked against SHALL be read again in the transaction that applies it, and a handoff replaced in between SHALL leave the final unapplied, recorded `handoff_moved`.

#### Scenario: A handoff replaced between the check and the apply
- **GIVEN** a final checked against a proved verdict for the handoff's commit
- **WHEN** another action replaces the handoff before the final is applied
- **THEN** the final is not applied and the run does not end `done`

### Requirement: The call budget is tested and counted in one statement
The call budget SHALL be tested and counted in one statement, with the token and GPU-hour budgets, so orchestrators sharing a mailbox never both start the last call.

#### Scenario: Two orchestrators and one call left
- **GIVEN** a run with one call left and two connections to its mailbox that both see it
- **WHEN** each tries to start a call
- **THEN** exactly one starts, and the run's count is its budget

### Requirement: A claimed batch reaches the agent in send order
A claim SHALL give its batch to the agent in id order, which is send order, whatever order the database returns the leased rows in.

#### Scenario: Four messages on one channel
- **GIVEN** a run whose agent has four queued messages from one sender
- **WHEN** a worker claims them
- **THEN** the batch lists them in the order they were sent

## MODIFIED Requirements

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
- **THEN** its run record carries the SHA it actually checked out, the test gate's result (`pass` or `fail`) and the verdict of the proof checkers on that SHA (`proved`, `failed` or `unreviewed`), never the agent's own word

#### Scenario: Closing releases both databases
- **GIVEN** an orchestrator
- **WHEN** it is closed
- **THEN** neither the mailbox nor the runs database stays open

### Requirement: A run with a verifier ends only on a passing verdict
In a graph with a verifier, a `final` action SHALL be rejected unless the latest verifier verdict from a call whose action was applied is the proof checkers' `proved`, its test gate is `pass` or a stated `none` (a NULL gate blocks; see "The gate artifact is reserved and a missing gate is plain"), and its SHA is the one the verifier's required input currently names, read again when the final is applied. A graph with no verifier SHALL finish as before.

#### Scenario: Final before any verdict is rejected
- **GIVEN** a coordinator that sends `final` before the verifier has run
- **WHEN** the action is validated
- **THEN** it is rejected naming the missing verdict, and the run ends only after a `proved` verdict

#### Scenario: A failing or stale verdict blocks final
- **GIVEN** a latest verdict of `failed` or `unreviewed`, a failed gate, or a verdict on an older handoff SHA
- **WHEN** the coordinator sends `final`
- **THEN** the action is rejected and the run does not end

#### Scenario: A verdict from a rejected call does not count
- **GIVEN** a verifier whose applied call's verdict was `failed` and whose later call's was `proved` but was rejected
- **WHEN** the coordinator sends `final`
- **THEN** the action is rejected and the run does not end

## REMOVED Requirements

### Requirement: Verifiers use a different vendor from implementers
**Reason**: A model's verdict, of any vendor, no longer decides a run; the proof checkers do (proof verification).
**Migration**: Give the verifier its checkers (`VerifierHandoff(..., tla_jar=..., dafny=...)`) and write the change's properties under `proofs/`. `--allow-same-vendor` is still taken and only recorded.
