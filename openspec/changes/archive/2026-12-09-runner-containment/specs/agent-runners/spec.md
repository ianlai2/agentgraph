## MODIFIED Requirements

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

### Requirement: Orphaned jobs are killed before a retry
A job left running by a crashed worker SHALL be killed when its messages are reclaimed, before the retry starts it again, but only when the live process is provably the recorded job: its start time SHALL equal the recorded one, and its command line SHALL match where the OS shows it. A process whose identity cannot be checked SHALL NOT be killed; its record is dropped with a warning.

#### Scenario: Orphaned job is killed on reclaim
- **GIVEN** a job whose worker died, leaving the job's process group running and its pid file in the working directory
- **WHEN** the reclaimed message is retried
- **THEN** the old process group is killed before the new job starts

#### Scenario: A reused pid is not killed
- **GIVEN** a pid file whose pid is alive but whose start time differs from the record, or cannot be read
- **WHEN** a retry checks for an orphan
- **THEN** nothing is killed and the record is removed

## ADDED Requirements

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
