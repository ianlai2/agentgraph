## ADDED Requirements

### Requirement: An unprobed CLI runs only read-only unless allowed
A runner whose CLI has no probe evidence for its permission flags SHALL be refused at `edit` and `full` when the graph loads, naming the CLI and `--allow-unprobed`. With `--allow-unprobed` the graph SHALL load. `read-only` SHALL be unaffected.

#### Scenario: opencode edit is refused by default
- **GIVEN** a node running `opencode-cli` at `edit`
- **WHEN** the graph is loaded without `--allow-unprobed`
- **THEN** loading fails naming opencode and `--allow-unprobed`
