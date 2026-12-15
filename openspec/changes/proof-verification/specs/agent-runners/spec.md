## MODIFIED Requirements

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
- **THEN** the prover is found by its runner, the `full` opt-in sees the inner runner's permission, the inner runner's vendor is recorded, and the cancel event reaches the inner runner's process tree

#### Scenario: The verifier cannot start without a handoff
- **GIVEN** a verifier wrapper
- **WHEN** a graph is built with it
- **THEN** it declares that it needs a `handoff` artifact with `branch` and `sha`, and if it is invoked without one anyway it fails as `precondition_missing` before checking anything out

#### Scenario: A forged registry entry is not removed
- **GIVEN** a registry that names a path outside the repo's `.worktrees/`
- **WHEN** cleanup runs
- **THEN** that path is left alone
