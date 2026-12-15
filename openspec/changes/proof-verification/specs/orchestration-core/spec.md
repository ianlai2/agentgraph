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
The checker SHALL give `proved` only when every checker exits 0 within its state bound and time, every property maps to a P-id both ways, each TLA+ invariant has a seeded bug TLC rejects whose twin cfg passes, no proof is assumed (`sorry`, `admit`, `axiom`, Dafny `assume`, `{:axiom}`, `{:verify false}`, an abstract module left unrefined), and the owner has accepted changed statements under `## Spec review`. It SHALL never write the checkout.

#### Scenario: A seeded bug that is not rejected
- **GIVEN** a TLA+ invariant whose seeded-bug cfg TLC does not reject
- **WHEN** the checker runs
- **THEN** its verdict is `failed`, naming the cfg

#### Scenario: Changed statements without the owner's accept
- **GIVEN** models that hold and statements changed against the base with no accept
- **WHEN** the checker runs
- **THEN** its verdict is `unreviewed`, naming the digest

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

## REMOVED Requirements

### Requirement: Verifiers use a different vendor from implementers
**Reason**: A model's verdict, of any vendor, no longer decides a run; the proof checkers do (proof verification).
**Migration**: Give the verifier its checkers (`VerifierHandoff(..., tla_jar=..., dafny=...)`) and write the change's properties under `proofs/`. `--allow-same-vendor` is still taken and only recorded.
