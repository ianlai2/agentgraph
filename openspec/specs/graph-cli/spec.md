# graph-cli Specification

## Purpose

Gives humans and other agents a scriptable command-line control surface for the
graph. Every steering action in the web console is also available as a command
with machine-readable output.

## Requirements

### Requirement: Start, steer and inspect runs from the command line
The `graph` command SHALL provide `serve`, `start`, `ping`, `status`, `pause`, `resume` and `cancel`. Each SHALL act on the database given by `--db`, or by the `AGENTGRAPH_DB` environment variable. They SHALL exit 0 on success and non-zero with a one-line error on failure.

#### Scenario: Start prints the run id
- **WHEN** `graph start --goal "train baseline" --entry coordinator` runs
- **THEN** it prints the new run id and exits 0

#### Scenario: Steering an ended run fails
- **GIVEN** a run that is done
- **WHEN** `graph ping <run> --to planner --message "x"` runs
- **THEN** it exits non-zero and prints that the run has ended

#### Scenario: Serve chooses the demo graph by mode
- **WHEN** `graph serve --mode live` runs without `--graph`
- **THEN** it serves the live demo graph (terminal-agent runners) with the live lease, and `--mode scripted` (the default, or `AGENTGRAPH_MODE`) serves the scripted demo; a graph given with `--graph` always keeps `--lease-seconds`

#### Scenario: Serve holds runs to a call budget
- **GIVEN** `graph serve --graph <module:callable> --max-calls 12`
- **WHEN** a run is started and its agents keep messaging each other
- **THEN** the run ends as failed after 12 agent calls, naming the call budget; without the flag the default budget applies

### Requirement: Graph definitions are loaded from a callable
Commands that need the graph definition (`serve`, `start` and `--dry-run`) SHALL take `--graph <module>:<callable>`, a Python callable that returns the list of nodes, defaulting to the scripted example graph. They SHALL also accept `--allow-same-vendor` and `--allow-full`.

#### Scenario: Unknown graph definition
- **WHEN** `graph start --graph nosuch.module:nodes --goal g --entry coordinator` runs
- **THEN** it exits non-zero, naming the module, and the database has no new run

### Requirement: Status is machine-readable
`graph status --json` SHALL print JSON listing each run's id, goal, status, message and call counts, GPU-hours, open questions to `human`, and dead-lettered count. `graph status <run> --json` SHALL also include that run's recent events and run records.

#### Scenario: Status of one run
- **GIVEN** a run with an unanswered question to `human`
- **WHEN** `graph status <run> --json` runs
- **THEN** the JSON contains that question, with its sender and text

### Requirement: Dry run shows what would execute without executing it
With `--dry-run`:
- every command SHALL validate its inputs and the graph
- for `serve` and `start`, it SHALL print each agent's runner, permission level and exact command line
- it SHALL make no writes to the database and start no processes

#### Scenario: Dry-run start
- **WHEN** `graph --dry-run start --goal g --entry coordinator` runs
- **THEN** it prints each agent's resolved command line, and the database has no new run

### Requirement: The console token stays private
The token file SHALL be created readable only by its owner, from the moment it exists. A `MONITOR_TOKEN` shorter than 24 characters SHALL be refused without echoing it. The token SHALL never be printed; `serve` SHALL say where it is. Every orchestrator SHALL register the token beside its mailbox for redaction. `serve` SHALL refuse a non-loopback address unless `MONITOR_TOKEN` is set.

#### Scenario: An outside bind without a token is refused
- **GIVEN** `graph serve --host 0.0.0.0` with no `MONITOR_TOKEN`
- **WHEN** it starts
- **THEN** it exits non-zero naming `MONITOR_TOKEN`, before listening

#### Scenario: The token is never printed
- **GIVEN** `graph serve` with a generated token
- **WHEN** it prints its console line
- **THEN** the line names the token file, and the token appears nowhere in its output

### Requirement: Notifications are redacted, sent over https and never skipped
Notification titles and messages SHALL be redacted. The notification server SHALL be https, or plain http only to this machine; otherwise notifications are off with a one-line reason. The cursor SHALL advance past an item only once it was sent. A run that ended without a test gate SHALL NOT be announced with a pass mark.

#### Scenario: A failed send is retried
- **GIVEN** a notification server that fails one POST
- **WHEN** the next poll runs
- **THEN** that item is sent again, and none after it was skipped
