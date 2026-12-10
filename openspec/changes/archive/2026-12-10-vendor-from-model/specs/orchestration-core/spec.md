## MODIFIED Requirements

### Requirement: Verifiers use a different vendor from implementers
A checking agent (verifier, judge or auditor) SHALL use a different vendor from every implementer in its graph; an agent's vendor is that of the model its runner pins, not of its CLI, and a role the runner declares decides over the node's label. A graph that breaks this, or has an implementer or checker with no known vendor, SHALL fail to load. The documented same-vendor override lifts only the first, and caps a same-vendor pass at `inconclusive (same vendor)`.

#### Scenario: Same-vendor verifier refused
- **GIVEN** an implementer and a verifier that both use vendor `anthropic`
- **WHEN** the graph is loaded without the override
- **THEN** loading fails with an error naming both agents and the override

#### Scenario: Override allowed and recorded
- **GIVEN** the same graph, loaded with the same-vendor override set
- **WHEN** a run executes and the verifier passes the work
- **THEN** each run record shows the override was in effect, the verifier's verdict is recorded as `inconclusive (same vendor)`, and the run ends with status `inconclusive`, not `done`

#### Scenario: An unlabelled verifier is still gated
- **GIVEN** an implementer handoff and a verifier handoff on the same vendor, on nodes with no role labels
- **WHEN** the graph is loaded without the override
- **THEN** loading fails as for labelled nodes

#### Scenario: The same CLI with models of different vendors passes
- **GIVEN** an implementer and a verifier that both run through `opencode-cli`, one pinned to an Anthropic model and one to an OpenAI model
- **WHEN** the graph is loaded without the override
- **THEN** it loads

#### Scenario: Different CLIs with models of the same vendor are refused
- **GIVEN** an implementer on `claude-cli` pinned to `opus` and a verifier on `opencode-cli` pinned to `anthropic/claude-sonnet-4-5`
- **WHEN** the graph is loaded without the override
- **THEN** loading fails naming both agents and vendor `anthropic`

#### Scenario: No pinned model, or an unknown vendor, is refused
- **GIVEN** a verifier whose runner pins no model, or a model id that matches no known family, or whose provider prefix contradicts its family
- **WHEN** the graph is loaded, with or without the override
- **THEN** loading fails naming the agent and why its vendor is unknown

#### Scenario: A judge or an auditor is gated like a verifier
- **GIVEN** an implementer and a judge, or an auditor, on the same vendor
- **WHEN** the graph is loaded without the override
- **THEN** loading fails naming both agents
