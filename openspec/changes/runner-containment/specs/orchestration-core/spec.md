## MODIFIED Requirements

### Requirement: Verifiers use a different vendor from implementers
An agent with the verifier role SHALL use a different vendor from every agent with the implementer role in the same graph. A runner that declares its role (the handoff wrappers) SHALL decide it, whatever the node is labelled. A graph that breaks this rule SHALL fail to load, unless the documented same-vendor override is set explicitly. When the override is set, every run record SHALL show that the override was in effect.

#### Scenario: Same-vendor verifier refused
- **GIVEN** an implementer and a verifier that both use vendor `anthropic`
- **WHEN** the graph is loaded without the override
- **THEN** loading fails with an error naming both agents and the override

#### Scenario: Override allowed and recorded
- **GIVEN** the same graph, loaded with the same-vendor override set
- **WHEN** a run executes
- **THEN** the run proceeds, and each run record shows the override was in effect

#### Scenario: An unlabelled verifier is still gated
- **GIVEN** an implementer handoff and a verifier handoff on the same vendor, on nodes with no role labels
- **WHEN** the graph is loaded without the override
- **THEN** loading fails as for labelled nodes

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

### Requirement: A run with a verifier ends only on a passing verdict
In a graph with a verifier, a `final` action SHALL be rejected unless the latest verifier verdict is `pass`, its test gate did not fail, and its SHA is the one the verifier's required input currently names. A graph with no verifier SHALL finish as before.

#### Scenario: Final before any verdict is rejected
- **GIVEN** a coordinator that sends `final` before the verifier has run
- **WHEN** the action is validated
- **THEN** it is rejected naming the missing verdict, and the run ends only after a passing verdict

#### Scenario: A failing or stale verdict blocks final
- **GIVEN** a latest verdict of `fail`, a failed gate, or a verdict on an older handoff SHA
- **WHEN** the coordinator sends `final`
- **THEN** the action is rejected and the run does not end
