## ADDED Requirements

### Requirement: The gate backend is chosen on the command line
`graph start` and `graph serve` SHALL take `--gate-backend` (`host` or `podman`, default `host`, also read from `AGENTGRAPH_GATE_BACKEND`, the flag winning) and `--gate-cache DIR` (only with `podman`), build one gate choice from them before anything runs, and pass it to a graph callable that declares a `gate` parameter. A refused combination SHALL be an error before any run starts.

#### Scenario: The default is the host sandbox
- **WHEN** a run starts with no `--gate-backend` and no `AGENTGRAPH_GATE_BACKEND`
- **THEN** every gate runs in the host sandbox and a passing gate reads "inconclusive (gate not isolated: host sandbox)"

#### Scenario: A cache without podman is refused
- **WHEN** `graph start --gate-cache DIR` is given without `--gate-backend podman`
- **THEN** the command fails before anything runs, naming the flag

#### Scenario: A graph that does not take the choice
- **GIVEN** a graph callable with no `gate` parameter
- **WHEN** it is loaded with `--gate-backend podman`
- **THEN** it is called as before, and dry run says its verifiers use the host sandbox

### Requirement: Dry run and gate-status say whether a gate can be isolated here
`graph --dry-run start` SHALL print, for each verifier, the chosen backend's identity on this machine, whether it is an `ISOLATED_GATES` entry, whether this kernel release is covered, whether the probe is wired, and the one reason a gate cannot be isolated. `graph gate-status` SHALL print the same for this machine without a graph. Neither SHALL start a container.

#### Scenario: Rootful podman
- **GIVEN** `--gate-backend podman` on a machine whose podman runs rootful
- **WHEN** `graph gate-status` runs
- **THEN** it reports the reason "podman rootful" and starts no container

#### Scenario: Windows
- **WHEN** `graph gate-status --gate-backend podman` runs on Windows
- **THEN** it reports the reason "not Linux"
