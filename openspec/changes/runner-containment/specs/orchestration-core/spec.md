## ADDED Requirements

### Requirement: Only the producer may write a reserved artifact
A runner MAY declare the artifact keys it produces. A key that any node produces SHALL be reserved, and an action from any other node that writes it SHALL be rejected by name before anything is applied. The implementer handoff SHALL produce `handoff`, and the verifier handoff SHALL produce `verdict`.

#### Scenario: A forged handoff is rejected
- **GIVEN** an implementer whose runner produces `handoff`, and a coordinator that writes a `handoff` artifact of its own
- **WHEN** the coordinator's action is validated
- **THEN** it is rejected as an invalid action naming the key and its producer, and the verifier sees only the implementer's handoff
