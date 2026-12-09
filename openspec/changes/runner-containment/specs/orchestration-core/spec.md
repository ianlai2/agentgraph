## ADDED Requirements

### Requirement: Only the producer may write a reserved artifact
A runner MAY declare the artifact keys it produces. A key that any node produces SHALL be reserved, and an action from any other node that writes it SHALL be rejected by name before anything is applied. The implementer handoff SHALL produce `handoff`, and the verifier handoff SHALL produce `verdict`.

#### Scenario: A forged handoff is rejected
- **GIVEN** an implementer whose runner produces `handoff`, and a coordinator that writes a `handoff` artifact of its own
- **WHEN** the coordinator's action is validated
- **THEN** it is rejected as an invalid action naming the key and its producer, and the verifier sees only the implementer's handoff

### Requirement: Steers respect declared inputs and answer only their recipient
A steer (`graph ping` or the console) SHALL be refused, naming what is missing, when its recipient's declared inputs are absent; the check SHALL work from any process, so each node's declared inputs are stored with it. A steer from the human SHALL mark as answered only the open questions its recipient asked.

#### Scenario: A steer to a verifier without a handoff is refused
- **GIVEN** a verifier that requires `handoff`, and a run with no `handoff` artifact
- **WHEN** the operator pings the verifier from another process
- **THEN** the ping fails naming the missing artifact, and succeeds once the artifact exists

#### Scenario: A steer answers only its recipient's question
- **GIVEN** open questions to the human from agents `a` and `b`
- **WHEN** the operator pings `a`
- **THEN** only `a`'s question is marked answered
