## ADDED Requirements

### Requirement: The gate artifact is reserved and a missing gate is plain
Only the verifier handoff SHALL produce `gate`. A verdict from a verifier with no test command SHALL be recorded with gate `none`, and the run log SHALL say a `final` was accepted without a test gate. A verdict whose gate is NULL SHALL NOT satisfy `final`.

#### Scenario: A verdict with no gate is recorded as such
- **GIVEN** a verifier with no test command that passes the handoff
- **WHEN** the coordinator sends `final`
- **THEN** the run ends, and the log says it ended without a test gate
