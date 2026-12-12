## ADDED Requirements

### Requirement: A run in a graph with no verifier ends ungated

A `final` action in a graph that has no verifier SHALL end the run `ungated`, its result prefixed
`[inconclusive: no verifier in the graph]`, and never `done`: nothing checked what it reports.

#### Scenario: A lone finishing node
- **WHEN** a graph's only node has no verifier role and sends `final`
- **THEN** the run ends `ungated` with the prefixed result, and not `done`
