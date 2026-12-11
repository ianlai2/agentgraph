## ADDED Requirements

### Requirement: The gate backend is chosen on the command line
`graph start` and `graph serve` SHALL take `--gate-backend` (`host` or `podman`, default `host`, also read from `AGENTGRAPH_GATE_BACKEND`, the flag winning) and `--gate-cache DIR` (only with `podman`), build one gate choice from them before anything runs, and pass it to a graph callable that declares a `gate` parameter. A refused combination SHALL be an error before any run starts.

#### Scenario: The default is the host sandbox
- **WHEN** a run starts with no `--gate-backend` and no `AGENTGRAPH_GATE_BACKEND`
- **THEN** every gate runs in the host sandbox and a passing gate reads "inconclusive (gate not isolated: host sandbox)"

#### Scenario: A cache without podman is refused
- **WHEN** `graph start --gate-cache DIR` is given without `--gate-backend podman`
- **THEN** the command fails before anything runs, naming the flag

#### Scenario: An explicit choice the graph cannot take
- **GIVEN** a graph callable with no `gate` parameter
- **WHEN** `graph start` runs with `--gate-backend podman`, or with `AGENTGRAPH_GATE_BACKEND=podman`
- **THEN** it refuses before any run starts, saying the graph does not take a `gate`, so its gates would run in the host sandbox

#### Scenario: A cache inside what an agent can write
- **WHEN** `--gate-cache` names a directory inside the repository, a worktree or the state directory, directly or through a link
- **THEN** the command fails before anything runs, naming the path

#### Scenario: The choice stays with the CLI
- **GIVEN** `AGENTGRAPH_GATE_BACKEND` set in the orchestrator's environment
- **WHEN** any node's child process starts
- **THEN** its environment does not carry the variable

### Requirement: Dry run and gate-status say whether a gate can be isolated here
`graph --dry-run start` SHALL print, for each verifier, the chosen backend's identity on this machine, whether it is an `ISOLATED_GATES` entry, whether this kernel release is covered, whether the probe is wired, and the one reason a gate cannot be isolated. `graph gate-status` SHALL print the same for this machine without a graph. Neither SHALL start a container.

#### Scenario: Rootful podman
- **GIVEN** `--gate-backend podman` on a machine whose podman runs rootful
- **WHEN** `graph gate-status` runs
- **THEN** it reports the reason "podman rootful" and starts no container

#### Scenario: Windows
- **WHEN** `graph gate-status --gate-backend podman` runs on Windows
- **THEN** it reports the reason "not Linux"
