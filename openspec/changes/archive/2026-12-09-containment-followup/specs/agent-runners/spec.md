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

### Requirement: Nothing under `.git` runs as the user
A contained `edit` agent SHALL be refused writes under the working directory's `.git`. Every git command agentgraph runs in a repo an agent can write SHALL run no hook and no `core.fsmonitor` command.

#### Scenario: A planted hook and fsmonitor never run
- **GIVEN** a repo whose config sets `core.fsmonitor` and whose hooks include `post-commit` and `post-checkout`
- **WHEN** the implementer handoff checks out, stages and commits
- **THEN** none of them runs

### Requirement: Verifier checkouts lose instruction files, the gate's checkout keeps them
The verifier's checkout SHALL have no `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` or agent-tool configuration at any depth, matched without regard to case. The test gate's checkout SHALL keep them.

#### Scenario: Instruction files are stripped for the agent only
- **GIVEN** a handoff commit with `AGENTS.md`, `sub/CLAUDE.md` and `.Gemini/settings.json`
- **WHEN** the verifier runs with a test gate
- **THEN** the agent's checkout has none of them, and the gate's checkout has `AGENTS.md`

### Requirement: The job pidfile lives outside the job's working directory
A job's orphan record SHALL be written to agentgraph's state directory, not to any directory an agent may write.

#### Scenario: The pidfile is not in the workdir
- **GIVEN** a running job
- **WHEN** its record is written
- **THEN** no record file is in the job's working directory

### Requirement: A verifier names the change it verifies
`VerifierHandoff` SHALL require a `change_id`, so a handoff naming another existing branch is refused.

#### Scenario: A verifier without a change id is refused
- **GIVEN** a `VerifierHandoff` built without `change_id`
- **WHEN** it is constructed
- **THEN** it raises
