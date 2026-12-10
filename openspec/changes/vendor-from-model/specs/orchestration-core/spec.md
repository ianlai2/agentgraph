## MODIFIED Requirements

### Requirement: Verifiers use a different vendor from implementers
The vendor of an agent SHALL be the vendor of the model its runner pins, never the vendor of the CLI that drives it. An agent with the implementer role, or with a checking role (verifier, judge or auditor), whose runner pins no model, or a model from no vendor agentgraph knows, SHALL make the graph fail to load, with or without the same-vendor override. An agent with a checking role SHALL use a different vendor from every agent with the implementer role in the same graph. A runner that declares its role (the handoff wrappers) SHALL decide it, whatever the node is labelled. A graph that breaks this rule SHALL fail to load, unless the documented same-vendor override is set explicitly. When the override is set, every run record SHALL show that the override was in effect, and a same-vendor checker's passing verdict SHALL count as at most `inconclusive (same vendor)`: a run that ends on it SHALL end with status `inconclusive`, never `done`.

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
