# agent-runners Specification

## Purpose

Lets an agent in the graph be a terminal coding agent (Claude Code, Codex,
Gemini CLI, opencode), a non-LLM compute job, or a scripted stub. All of them
sit behind one contract, so the graph never calls an LLM API directly.

## Requirements

### Requirement: One contract for every runner
Every runner SHALL take the same input (run goal, agent name, instructions, inbox, artifact index and referenced artifacts, allowed recipients, whether it may finish). It SHALL return an Action (messages, artifacts, final answer) plus metadata: vendor, model, CLI version, tokens, GPU-hours, and the session id when available.

#### Scenario: Scripted and headless runners are interchangeable
- **GIVEN** a graph where one agent uses the scripted runner and another uses a headless runner backed by a fake CLI
- **WHEN** a run executes
- **THEN** both produce Actions the orchestrator accepts, and run records name each runner and vendor

### Requirement: Headless runners drive terminal agents non-interactively
For `claude`, `codex`, `gemini` and `opencode`, the headless runner SHALL:
- build the documented non-interactive command for that CLI's pinned version
- run it in the agent's working directory, with a timeout
- extract the agent's final message from that CLI's structured output field, falling back to the first JSON object in the final text only when no structured field exists
- parse the message into an Action

It SHALL NOT import any LLM provider SDK.

#### Scenario: Claude command line
- **GIVEN** an agent configured as `claude-cli:sonnet` with `edit` permission
- **WHEN** the command is built
- **THEN** it is `claude -p --output-format json --setting-sources project --strict-mcp-config --settings <scratch>/claude-settings.json --permission-mode acceptEdits --model sonnet`, plus the session flags; the allowed tools are in the settings file, and the prompt is not in the argv

#### Scenario: Valid output becomes an Action
- **GIVEN** a fake `codex` that prints recorded `--json` events whose final message is a valid Action
- **WHEN** the runner is invoked
- **THEN** it returns that Action with vendor `openai`, and the token counts when present

#### Scenario: Unparseable output is an invalid action
- **GIVEN** a fake CLI whose final message is not valid Action JSON
- **WHEN** the runner is invoked
- **THEN** it raises an invalid-action error that names the CLI and includes at most the first 500 characters of the output, with secrets redacted

#### Scenario: Auth failures and rate limits are classified
- **GIVEN** a fake CLI that exits non-zero with a recorded "not logged in" error, and another with a recorded rate-limit error
- **WHEN** each runner is invoked
- **THEN** the errors are classified as `auth_error` and `rate_limited`, not as a generic runner error

### Requirement: Prompts never travel on the command line
The headless runner SHALL pass the prompt on stdin, or, for a CLI that cannot read stdin, in a temporary file referenced by a fixed argument. No part of the goal, inbox or artifacts SHALL appear in the argv. Session ids SHALL be validated against the CLI's id format before they are passed to a resume flag.

#### Scenario: Hostile goal string
- **GIVEN** a goal of `--dangerously-bypass-approvals-and-sandbox "; rm -rf ~ & echo` followed by 20,000 characters
- **WHEN** the command is built and run against a fake CLI that records its argv and stdin
- **THEN** the argv is exactly the command builder's fixed flags, and the full goal arrives on stdin unchanged

#### Scenario: Malformed session id
- **GIVEN** a previous invocation that returned the session id `--yolo`
- **WHEN** the next command is built
- **THEN** the id is rejected, the runner starts a fresh session, and the event log records why

### Requirement: Runners own and clean up their process trees
A runner SHALL start each CLI or job in its own process group (POSIX) or job object (Windows). On timeout, cancel, lost lease or shutdown it SHALL kill that whole tree and nothing else. Output SHALL be read as UTF-8 with replacement, through temporary files, and capped (default 1 MiB per stream), keeping the start and end.

#### Scenario: Timeout kills the tree
- **GIVEN** a fake CLI that starts a grandchild process and then never exits, with a timeout of 1 second
- **WHEN** the runner is invoked
- **THEN** a timeout error is raised, and both the CLI and its grandchild are gone

#### Scenario: Only the runner's own tree is killed
- **GIVEN** an unrelated long-running process started outside the runner
- **WHEN** the runner times out and kills its tree
- **THEN** the unrelated process is still alive

#### Scenario: Output is capped
- **GIVEN** a fake CLI that prints 5 MiB, including invalid UTF-8 bytes
- **WHEN** the runner reads its output
- **THEN** at most the cap is held in memory, decoding does not fail, and the kept output has the start and the end

### Requirement: Headless CLIs are contained
Each headless CLI SHALL run without the machine user's settings, hooks, plugins and MCP servers, using that CLI's flags pinned from its `--help`, while still authenticating with the user's existing login. Children SHALL get an environment built from an allowlist. Provider API keys (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY`) and agentgraph's own secrets (`MONITOR_TOKEN`, `NTFY_TOKEN`) SHALL never be passed, even when allowlisted.

#### Scenario: Secrets are not inherited
- **GIVEN** a parent environment with `MONITOR_TOKEN`, `NTFY_TOKEN` and `ANTHROPIC_API_KEY` set, and `ANTHROPIC_API_KEY` named in the extra allowlist
- **WHEN** a fake CLI prints its environment
- **THEN** none of the three variables is present, and `PATH` and `HOME` are

#### Scenario: Containment flags per CLI
- **GIVEN** each of the four CLIs
- **WHEN** a command is built
- **THEN** it carries that CLI's containment flags from design D3 (for `claude`: `--setting-sources project --strict-mcp-config`)

### Requirement: Sessions resume per run and agent
When a CLI supports resuming by session id, the headless runner SHALL resume the session from that agent's previous invocation in the same run. When it does not, the runner SHALL start a fresh session and rely on the prompt alone.

#### Scenario: Second invocation resumes
- **GIVEN** a first `claude` invocation that returned session id `S`, a valid UUID
- **WHEN** the same agent is invoked again in the same run
- **THEN** the command includes `--resume S`

### Requirement: Permissions map to each CLI's safest equivalent
Agents SHALL declare one of three permission levels, `read-only`, `edit` or `full`, as a node field. Each runner SHALL map the level to distinct CLI flags; two levels SHALL NOT map to the same flags. An `edit` agent SHALL be able to edit files and run the project's test and git commands in its own worktree. `full` SHALL be refused unless the configuration explicitly allows it.

#### Scenario: Full access without opt-in is refused
- **GIVEN** an agent with `full` permission and no explicit allow setting
- **WHEN** the graph is loaded
- **THEN** loading fails with an error naming the agent and the setting that enables `full`

#### Scenario: Levels are distinct for every CLI
- **GIVEN** each of the four CLIs
- **WHEN** commands are built for `read-only`, `edit` and `full`
- **THEN** the three argv lists differ from one another

### Requirement: Job runner executes non-LLM work and reports completion
The job runner SHALL run a declared command (for example a training or eval script) through a backend, without blocking other workers, with a timeout and the same process-tree ownership, output cap and environment allowlist as headless runners. When the job finishes, it SHALL return an Action that sends the job's result (exit code, metrics, wall time, GPU-hours) to the configured next agent. The local backend SHALL run subprocesses.

#### Scenario: Successful local job
- **GIVEN** a job that writes `metrics.json` and exits 0
- **WHEN** the job runner is invoked
- **THEN** the next agent receives a message with exit code 0 and the metrics, and the run record has the job's wall time

#### Scenario: Failed job
- **GIVEN** a job that exits 1
- **WHEN** it finishes
- **THEN** a runner error is raised with the exit code and the redacted end of stderr, and the message is retried per policy

### Requirement: Orphaned jobs are killed before a retry
A job left running by a crashed worker SHALL be killed when its messages are reclaimed, before the retry starts it again.

#### Scenario: Orphaned job is killed on reclaim
- **GIVEN** a job whose worker died, leaving the job's process group running and its pid file in the working directory
- **WHEN** the reclaimed message is retried
- **THEN** the old process group is killed before the new job starts

### Requirement: Work is handed off by branch and SHA
An implementer agent SHALL work in `.worktrees/<change-id>` on branch `<change-id>`, created by the graph when absent. The orchestrator SHALL pass the branch and head SHA, not file contents, to the next agent. A verifier SHALL get a fresh, detached, read-only checkout of exactly that SHA. Cleanup SHALL remove only the worktrees and checkouts the graph created, and it SHALL record what it created.

#### Scenario: Verifier sees exactly the handed-off SHA
- **GIVEN** an implementer that commits in its worktree and hands off `(branch, sha)`
- **WHEN** the verifier is invoked
- **THEN** it runs in a new detached checkout whose `HEAD` equals `sha`, and its files are not writable

#### Scenario: Cleanup removes only what the graph created
- **GIVEN** a repo with a pre-existing worktree the graph did not create, and the worktrees the graph did create
- **WHEN** cleanup runs
- **THEN** only the graph's worktrees and checkouts are removed, and the pre-existing worktree and its branch remain

#### Scenario: The handoff travels as data written by code
- **GIVEN** an implementer behind the handoff wrapper
- **WHEN** its call ends
- **THEN** the wrapper commits its changes under a fixed non-personal identity and writes a `handoff` artifact `{branch, sha}`; a verifier given a missing, garbled or non-hex SHA refuses before checking anything out

#### Scenario: Wrappers keep every safety gate
- **GIVEN** a runner wrapped for handoff
- **WHEN** the graph is loaded or the run is cancelled
- **THEN** the vendor gate and the `full` opt-in see the inner runner's vendor and permission, and the cancel event reaches the inner runner's process tree

#### Scenario: The verifier cannot start without a handoff
- **GIVEN** a verifier wrapper
- **WHEN** a graph is built with it
- **THEN** it declares that it needs a `handoff` artifact with `branch` and `sha`, and if it is invoked without one anyway it fails as `precondition_missing` before checking anything out

### Requirement: Runner specs are validated before anything runs
A runner spec (for example `claude-cli:sonnet`, `codex-cli:<model>`, `job:local`, `scripted`) SHALL be validated when the graph loads. Validation SHALL check that the runner exists, that the CLI is installed, and that its version matches the pin, or is reported as unpinned when it does not.

#### Scenario: Missing CLI
- **GIVEN** an agent configured as `gemini-cli:<model>` and no `gemini` on PATH
- **WHEN** the graph is loaded
- **THEN** loading fails, naming the agent and the missing CLI
