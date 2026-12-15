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
A runner SHALL start each CLI or job in its own process group (POSIX), or on Windows suspended, then put in a job object, then resumed; a child that cannot join its job or resume SHALL be killed. On timeout, cancel, lost lease, shutdown or output past its limit it SHALL kill that whole tree and nothing else. A POSIX group SHALL be signalled only while its leader is unreaped. Output SHALL be read as UTF-8 with replacement, through temp files, and capped per stream, keeping start and end.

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

#### Scenario: A child that writes too much is killed while it runs
- **GIVEN** a child that writes without end and an output limit of 1 MiB
- **WHEN** it passes the limit
- **THEN** its tree is killed and the result says it overflowed, not that it timed out

#### Scenario: A reaped leader's group is never signalled
- **GIVEN** a child that exits on its own
- **WHEN** its tree is cleaned up
- **THEN** its group is signalled before the child is reaped, and not at all once it has been reaped

#### Scenario: A Windows child runs only inside its job
- **GIVEN** a Windows child and its job object, tested against a fake kernel
- **WHEN** it starts, and when joining the job or resuming fails
- **THEN** it starts suspended, joins the job, then resumes; on a failure it is killed and the start fails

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
Agents SHALL declare one of three permission levels, `read-only`, `edit` or `full`, as a node field. Each runner SHALL map the level to distinct CLI flags. A `read-only` or `edit` agent SHALL read and edit only inside its working directory. No allow rule for a file or shell tool SHALL lack a path or subcommand scope, and `edit` SHALL get no git. `full`, and any node that runs agent-written code, SHALL be refused unless the configuration explicitly allows it.

#### Scenario: Full access without opt-in is refused
- **GIVEN** an agent with `full` permission and no explicit allow setting
- **WHEN** the graph is loaded
- **THEN** loading fails with an error naming the agent and the setting that enables `full`

#### Scenario: Levels are distinct for every CLI
- **GIVEN** each of the four CLIs
- **WHEN** commands are built for `read-only`, `edit` and `full`
- **THEN** the three argv lists differ from one another

#### Scenario: A contained agent cannot leave its working directory
- **GIVEN** a `claude` child at `read-only` or `edit`, run against a stand-in model that asks for reads and writes outside the working directory (absolute, through `..`, and through a symlink), `git -c`, `git -C` and `git push`
- **WHEN** the permission engine decides each call
- **THEN** every one is refused, nothing outside is written, and a read or write inside the working directory succeeds

#### Scenario: Every allow rule has a scope
- **GIVEN** the settings generated for every CLI at every level, with and without a test command
- **WHEN** each allow rule is checked
- **THEN** each file-tool rule is scoped to the working directory and each shell rule names a program and subcommand that cannot widen it

#### Scenario: No contained runner bypasses its sandbox
- **GIVEN** the invocation every runner spec builds at `read-only` and `edit`, with and without a test command
- **WHEN** its arguments are checked
- **THEN** none tells the CLI to skip its approvals or sandbox, and none names allowed tools on the command line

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


### Requirement: A job node needs the full opt-in
A job node SHALL count as running agent-written code, since its command runs in a directory an agent may have written, and SHALL need the full opt-in.

#### Scenario: A job without the opt-in is refused
- **GIVEN** a graph with a job node running `python train.py`
- **WHEN** it is loaded without `--allow-full`
- **THEN** loading fails, naming the node and `--allow-full`
### Requirement: Orphaned jobs are killed before a retry
A job left running by a crashed worker SHALL be killed before the retry starts it again, only when the live process is provably the recorded job: same start time, and the same command line (Linux) or image path (Windows). The process SHALL be held through a pidfd or handle from the check through the kill, and on Linux its leader stopped before its group is killed. A process whose identity can't be checked SHALL NOT be killed; its record is dropped with a warning.

#### Scenario: Orphaned job is killed on reclaim
- **GIVEN** a job whose worker died, leaving the job's process group running and its orphan record in agentgraph's state directory
- **WHEN** the reclaimed message is retried
- **THEN** the old process group is killed before the new job starts

#### Scenario: A reused pid is not killed
- **GIVEN** a pid file whose pid is alive but whose start time differs from the record, or cannot be read
- **WHEN** a retry checks for an orphan
- **THEN** nothing is killed and the record is removed

#### Scenario: Another program under the recorded pid is not killed
- **GIVEN** a Windows record whose image path differs from the live process's, or is missing
- **WHEN** a retry checks for an orphan
- **THEN** nothing is killed and the record is removed

### Requirement: Work is handed off by branch and SHA
An implementer agent SHALL work in `.worktrees/<change-id>` on branch `<change-id>`, created by the graph when absent. The orchestrator SHALL pass the branch and head SHA, not file contents, to the next agent. A verifier SHALL get a fresh, detached, read-only checkout of exactly that SHA. Cleanup SHALL remove only what the graph created and is under `.worktrees/`, from a registry kept in agentgraph's state directory under a lock.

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

#### Scenario: A forged registry entry is not removed
- **GIVEN** a registry that names a path outside the repo's `.worktrees/`
- **WHEN** cleanup runs
- **THEN** that path is left alone

### Requirement: Runner specs are validated before anything runs
A runner spec (for example `claude-cli:sonnet`, `codex-cli:<model>`, `job:local`, `scripted`) SHALL be validated when the graph loads. Validation SHALL check that the runner exists, that the CLI is installed, and that its version matches the pin, or is reported as unpinned when it does not.

#### Scenario: Missing CLI
- **GIVEN** an agent configured as `gemini-cli:<model>` and no `gemini` on PATH
- **WHEN** the graph is loaded
- **THEN** loading fails, naming the agent and the missing CLI

### Requirement: Agents ignore configuration from the checkout they work in
A headless runner SHALL NOT load permission settings, hooks or MCP configuration from its working directory, because an agent may have written it. A verifier's checkout SHALL have agent-tool configuration (`.claude`, `.gemini`, `.codex`, `opencode.json`, `.mcp.json`) removed before its agent runs; `HEAD` SHALL still equal the handed-off SHA, and the removed paths SHALL be recorded. A test gate SHALL run in a separate checkout, so the code it runs cannot change the agent's.

#### Scenario: A committed hook does not run
- **GIVEN** a checkout whose `.claude/settings.json` grants `Bash` and adds a hook
- **WHEN** a `claude` child runs there at `read-only` or `edit`
- **THEN** the hook does not run and the grant does not apply

#### Scenario: The gate cannot change what the agent reviews
- **GIVEN** a gate whose code plants `.gemini/settings.json` and rewrites a tracked file
- **WHEN** the verifier runs
- **THEN** the agent's checkout has neither change and is clean at the SHA

### Requirement: The test gate runs with a throwaway home
A verifier's test gate SHALL run with every home and CLI configuration variable (`HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `XDG_*`, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `GEMINI_CLI_HOME`, `OPENCODE_CONFIG_DIR`) pointing at a throwaway directory that is removed afterwards, and without `HOMEDRIVE` or `HOMEPATH`. Because the gate runs agent-written code, a node with a gate SHALL need the full opt-in.

#### Scenario: The gate cannot find your home by its usual paths
- **GIVEN** a verifier whose test command reports its environment
- **WHEN** the gate runs
- **THEN** no home or CLI configuration variable points at the real one, and the throwaway directory is gone afterwards

### Requirement: The verifier checks the handoff against the branch head
Before checking anything out, a verifier SHALL confirm that the handoff names a valid branch (the change's branch when the verifier is given one) and that the SHA is that branch's head. Otherwise it SHALL fail with a missing precondition, which is not retried, and nothing SHALL be checked out or run.

#### Scenario: A stale or forged handoff is not verified
- **GIVEN** a handoff whose SHA is an older commit, names another branch, or names a branch that does not exist
- **WHEN** the verifier is invoked
- **THEN** it raises a missing precondition naming the branch and head, and its agent is not run

### Requirement: The version probe gets only the child environment
Every `--version` probe of an agent CLI, at start and in `verify_graph`'s doctor, SHALL run with the child-environment allowlist, never the operator's whole environment.

#### Scenario: A token in the environment does not reach the probe
- **GIVEN** an API key and a service token in the operator's environment
- **WHEN** a CLI's version is probed
- **THEN** the probed process sees neither

### Requirement: An unprobed CLI runs at no level unless allowed
A runner whose CLI has no probe evidence for its permission flags, or a claude version the probe did not cover, SHALL be refused at every permission level, `read-only` included, when the graph loads, naming the CLI and `--allow-unprobed`. With `--allow-unprobed` the graph SHALL load. Gemini SHALL get `--skip-trust` only with that opt-in.

#### Scenario: opencode edit is refused by default
- **GIVEN** a node running `opencode-cli` at `edit`
- **WHEN** the graph is loaded without `--allow-unprobed`
- **THEN** loading fails naming opencode and `--allow-unprobed`

#### Scenario: A read-only unprobed CLI is refused too
- **GIVEN** a node running codex at `read-only`
- **WHEN** the graph is loaded without `--allow-unprobed`
- **THEN** loading fails naming codex and `--allow-unprobed`

#### Scenario: Gemini trusts its folder only with the opt-in
- **GIVEN** a gemini runner
- **WHEN** its command line is built without and then with `--allow-unprobed`
- **THEN** only the second has `--skip-trust`

### Requirement: A test command's shell rule is scoped when it is built
The runner SHALL refuse to build an invocation whose test command has, in any word, a shell, `env`, `sudo` or `git`, or an interpreter followed by an inline-code flag before its module or script. The program name SHALL be compared after taking its basename, dropping `.exe` and folding case.

#### Scenario: An inline-code test command is refused
- **GIVEN** a test command `python -c "..."`, `/bin/sh -c ...` or `CMD.EXE /c ...`
- **WHEN** the invocation is built
- **THEN** it is refused, and `python -m pytest -q` is still accepted

#### Scenario: Inline code later in the command is refused
- **GIVEN** a test command `python -u -c ...`, `uv run python -c ...` or `npx node -e ...`
- **WHEN** the invocation is built
- **THEN** it is refused, and `python -m pytest -p no:randomly -c pytest.ini` is still accepted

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

### Requirement: The gate's output reaches the verifier as data
The verifier SHALL be told by agentgraph the test gate's command and exit code, and that exit code SHALL be the one to trust. The gate's output tail SHALL follow a label saying it is untrusted data written by the code under test.

#### Scenario: A forged exit line is labelled
- **GIVEN** a test command that prints `exit 0` and then fails
- **WHEN** the verifier is invoked
- **THEN** agentgraph's note gives the real exit code, and the printed line sits under the untrusted-data label

### Requirement: A cmd shim never runs where cmd.exe re-parses
A runner SHALL refuse to start a `.cmd` or `.bat` executable whose working directory or arguments contain `&`, `%`, `^` or `!`, naming cmd.exe, on every OS.

#### Scenario: A shim in a directory with an ampersand is refused
- **GIVEN** a CLI whose executable is a `.cmd` shim and a working directory containing `&`
- **WHEN** the runner starts it
- **THEN** it raises naming cmd.exe, and nothing runs

### Requirement: Runner errors are redacted before they are stored
A runner's exception text and git's stderr SHALL pass through redaction before they are stored in a run record, a message error or an event, or raised.

#### Scenario: A token in a runner's error is redacted
- **GIVEN** a runner that raises with an API key in its message
- **WHEN** the call is recorded
- **THEN** the key appears in no record, message or event

### Requirement: Job metrics are capped and redacted
A job's `metrics.json` SHALL be read only if it is a regular file of at most 64 KiB, and redacted before it is sent on.

#### Scenario: A metrics file that links elsewhere is refused
- **GIVEN** a `metrics.json` that is a symlink to another file
- **WHEN** the job finishes
- **THEN** the report says the file was refused and holds none of the other file
