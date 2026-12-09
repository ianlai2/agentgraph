# Spec Delta

## RENAMED Requirements

- FROM: `### Requirement: An unprobed CLI runs only read-only unless allowed`
- TO: `### Requirement: An unprobed CLI runs at no level unless allowed`

## MODIFIED Requirements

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

## ADDED Requirements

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
