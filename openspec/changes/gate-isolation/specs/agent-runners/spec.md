## ADDED Requirements

### Requirement: An isolated gate runs in a backend with no host reach
When a verifier's runner names an isolation backend, its test gate SHALL run inside that backend with no network, a read-only root, an unprivileged user, no capabilities and its own process namespace. Its only mounts SHALL be a writable copy of the handed-off checkout, a read-only dependency cache built from the base branch's lockfile, and a scratch `tmpfs`.

#### Scenario: The gate cannot touch agentgraph's state
- **GIVEN** a gate run through the backend whose test command writes to the mailbox, the run records and the worktree registry by absolute path
- **WHEN** the gate runs
- **THEN** each write fails, and the host's copies are unchanged afterwards

#### Scenario: The gate cannot read the checkout's git credentials
- **GIVEN** a token planted as a credential in the verifier checkout's `.git/config`
- **WHEN** the gate searches its file system for it
- **THEN** the token is found nowhere the gate can read, and nowhere in its output

#### Scenario: A changed lockfile is not isolated
- **GIVEN** a handoff whose lockfile differs from the base branch's
- **WHEN** the gate runs
- **THEN** its result is "inconclusive (gate not isolated)"

### Requirement: An isolated gate takes nothing from the host and gives back only its result
An isolated gate's environment SHALL be a fixed list with no host values. Its results SHALL be only its exit code and its capped, labelled output; nothing SHALL be copied back from its checkout copy.

#### Scenario: The gate cannot reach the network or credentials
- **GIVEN** a host loopback listener and a parent environment variable with a random value
- **WHEN** the gate tries to connect to the listener and prints its environment
- **THEN** the listener records no connection and the value appears nowhere in the output

### Requirement: A canary probe decides whether a backend isolates
`gate_probe.py` SHALL run a hostile test command through a backend and judge it from the host side. Any canary read, changed or reached SHALL make the result fail. A missing or wrong control nonce, or an attempt not made, SHALL make the result inconclusive, never clean.

#### Scenario: Today's gate is not clean
- **GIVEN** the gate as it runs today, with no backend
- **WHEN** the probe runs
- **THEN** the result is fail and names each canary the hostile command reached

#### Scenario: A backend with one hole fails
- **GIVEN** a backend that mounts the state dir and otherwise isolates
- **WHEN** the probe runs
- **THEN** the result is fail and names the state-dir canary

#### Scenario: A gate that never ran is not clean
- **GIVEN** a backend that does not run the command at all
- **WHEN** the probe runs
- **THEN** the result is inconclusive because the control nonce is missing
