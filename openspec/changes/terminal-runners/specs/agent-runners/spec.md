# Spec Delta

## Purpose

Lets an agent in the graph be a terminal coding agent (Claude Code, Codex,
Gemini CLI, opencode), a non-LLM compute job, or a scripted stub. All of them
sit behind one contract, so the graph never calls an LLM API directly.

## ADDED Requirements

### Requirement: One contract for every runner
Every runner SHALL take the same input (run goal, agent name, instructions, inbox, artifact index and referenced artifacts, allowed recipients, whether it may finish). It SHALL return an Action (messages, artifacts, final answer) plus metadata: vendor, model, tokens, GPU-hours, and the session id when available.

#### Scenario: Scripted and headless runners are interchangeable
- **GIVEN** a graph where one agent uses the scripted runner and another uses a headless runner backed by a fake CLI
- **WHEN** a run executes
- **THEN** both produce Actions the orchestrator accepts, and run records name each runner and vendor

### Requirement: Headless runners drive terminal agents non-interactively
For `claude`, `codex`, `gemini` and `opencode`, the headless runner SHALL:
- build the documented non-interactive command for that CLI's pinned version
- run it in the agent's working directory, with a timeout
- extract the agent's final message from that CLI's JSON output
- parse the message into an Action

It SHALL NOT import any LLM provider SDK.

#### Scenario: Claude command line
- **GIVEN** an agent configured as `claude-cli:sonnet` with edit permission
- **WHEN** the command is built
- **THEN** it is `claude -p <prompt> --output-format json --permission-mode acceptEdits --model sonnet`, plus the session flags

#### Scenario: Valid output becomes an Action
- **GIVEN** a fake `codex` that prints recorded `--json` events whose final message is a valid Action
- **WHEN** the runner is invoked
- **THEN** it returns that Action with vendor `openai`, and the token counts when present

#### Scenario: Unparseable output is an invalid action
- **GIVEN** a fake CLI whose final message is not valid Action JSON
- **WHEN** the runner is invoked
- **THEN** it raises an invalid-action error that names the CLI and includes the start of the output

#### Scenario: Timeout
- **GIVEN** a fake CLI that never exits, and a timeout of 1 second
- **WHEN** the runner is invoked
- **THEN** the process is killed and a timeout error is raised

### Requirement: Sessions resume per run and agent
When a CLI supports resuming by session id, the headless runner SHALL resume the session from that agent's previous invocation in the same run. When it does not, the runner SHALL start a fresh session and rely on the prompt alone.

#### Scenario: Second invocation resumes
- **GIVEN** a first `claude` invocation that returned session id `S`
- **WHEN** the same agent is invoked again in the same run
- **THEN** the command includes `--resume S`

### Requirement: Permissions map to each CLI's safest equivalent
Agents SHALL declare one of three permission levels: `read-only`, `edit` or `full`. Each runner SHALL map the level to its CLI's flags. `full` SHALL be refused unless the configuration explicitly allows it.

#### Scenario: Full access without opt-in is refused
- **GIVEN** an agent with `full` permission and no explicit allow setting
- **WHEN** the graph is loaded
- **THEN** loading fails with an error naming the agent and the setting that enables `full`

### Requirement: Job runner executes non-LLM work and reports completion
The job runner SHALL run a declared command (for example a training or eval script) through a backend, without blocking other workers. When the job finishes, it SHALL return an Action that sends the job's result (exit code, metrics file contents, wall time, GPU-hours) to the configured next agent. The local backend SHALL run subprocesses.

#### Scenario: Successful local job
- **GIVEN** a job that writes `metrics.json` and exits 0
- **WHEN** the job runner is invoked
- **THEN** the next agent receives a message with exit code 0 and the metrics, and the run record has the job's wall time

#### Scenario: Failed job
- **GIVEN** a job that exits 1
- **WHEN** it finishes
- **THEN** a runner error is raised with the exit code and the end of stderr, and the message is retried per policy

### Requirement: Runner specs are validated before anything runs
A runner spec (for example `claude-cli:sonnet@edit`, `codex-cli:<model>`, `job:local`, `scripted`) SHALL be validated when the graph loads. Validation SHALL check that the runner exists, that the CLI is installed, and that its version matches the pin, or is reported as unpinned when it does not.

#### Scenario: Missing CLI
- **GIVEN** an agent configured as `gemini-cli:<model>` and no `gemini` on PATH
- **WHEN** the graph is loaded
- **THEN** loading fails, naming the agent and the missing CLI
