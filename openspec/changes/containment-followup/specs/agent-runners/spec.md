## ADDED Requirements

### Requirement: An unprobed CLI runs only read-only unless allowed
A runner whose CLI has no probe evidence for its permission flags SHALL be refused at `edit` and `full` when the graph loads, naming the CLI and `--allow-unprobed`. With `--allow-unprobed` the graph SHALL load. `read-only` SHALL be unaffected.

#### Scenario: opencode edit is refused by default
- **GIVEN** a node running `opencode-cli` at `edit`
- **WHEN** the graph is loaded without `--allow-unprobed`
- **THEN** loading fails naming opencode and `--allow-unprobed`

### Requirement: A test command's shell rule is scoped when it is built
The runner SHALL refuse to build an invocation whose test command is a shell, `env`, `sudo`, `git` or an interpreter given inline code. The program name SHALL be compared after taking its basename, dropping `.exe` and folding case.

#### Scenario: An inline-code test command is refused
- **GIVEN** a test command `python -c "..."`, `/bin/sh -c ...` or `CMD.EXE /c ...`
- **WHEN** the invocation is built
- **THEN** it is refused, and `python -m pytest -q` is still accepted
