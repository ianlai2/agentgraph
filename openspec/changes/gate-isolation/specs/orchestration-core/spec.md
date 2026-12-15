## ADDED Requirements

### Requirement: An isolated pass needs a proven backend entry
A passing gate SHALL be recorded as "pass (isolated)" only when the backend's identity reported at gate time (backend name, version, toolchain image digest, OS) equals an `ISOLATED_GATES` entry. Each entry SHALL record that identity, the probe version, and the CI run and commit where the probe was clean with all its mutants killed. Any other passing gate SHALL be recorded as today: "inconclusive (gate not isolated)", or "inconclusive (gate not isolated), accepted for dogfood" under `--dogfood`.

#### Scenario: A backend that is not the one proven
- **GIVEN** an entry for one backend version, and a gate whose backend reports another version
- **WHEN** the gate passes
- **THEN** the result is "inconclusive (gate not isolated)" and the human gate decides

#### Scenario: No entry, no isolated pass
- **GIVEN** `ISOLATED_GATES` with no entries
- **WHEN** a gate passes through any backend
- **THEN** the result is never "pass (isolated)"

### Requirement: The kernel release is evidence, not identity
The kernel release SHALL NOT be part of an entry's identity: each probe SHALL record it as evidence, and an entry SHALL list the releases its clean probes ran on. On a release no clean probe of the entry covered, the verifier SHALL run the short probe on its own backend before the test command, in the same job, and the gate SHALL count as isolated only if that probe is clean. A covered release SHALL skip only the probe, never the identity match.

#### Scenario: A kernel release no clean probe covered
- **GIVEN** an entry whose clean probes ran on one kernel release, and a gate whose backend reports the entry's identity on another
- **WHEN** the gate runs
- **THEN** the short probe runs first in the same job, and the pass is isolated only if that probe is clean; a dirty or missing probe gives "inconclusive (gate not isolated)"

#### Scenario: A covered kernel release skips nothing else
- **GIVEN** a gate on a kernel release the entry's evidence covers
- **WHEN** the gate passes
- **THEN** no probe runs, and the pass is isolated only if the rest of the identity equals the entry's

#### Scenario: A probe that cannot answer
- **GIVEN** a gate on an entry's identity and an uncovered kernel release, whose probe raises, answers something else or is not wired
- **WHEN** the gate passes
- **THEN** the result is "inconclusive (gate not isolated)"

### Requirement: A job node can run through a named backend
A job node MAY run its command through a named backend (`agentgraph.runners.sandbox.GateSandbox`), in the backend's copy of its working directory. Its metrics SHALL be read from where it ran, before that copy is removed. It SHALL report its backend's identity for that run, or none when the backend does not cover the working directory. A job that needs a GPU SHALL NOT run through a backend that passes no device through.

#### Scenario: Metrics come from where the job ran
- **GIVEN** a `metrics.json` already in the host working directory, and a job that runs through the podman backend
- **WHEN** the job writes its own metrics and finishes
- **THEN** its report carries the metrics it wrote in the backend's copy, and the copy is removed

#### Scenario: A GPU job and a sandbox
- **GIVEN** a job that needs a GPU
- **WHEN** it is given a backend that passes no device through
- **THEN** it is refused when it is built

### Requirement: A job's isolation is recorded only from a proven backend entry
The orchestrator SHALL record a job's isolation as the identity the job reported only when it equals an `ISOLATED_GATES` entry and the job ran on a kernel release the entry's evidence covers (a job runs no probe), and as "job not isolated" otherwise, a failed job and a local one included. No other runner's record SHALL carry one. The record SHALL change neither what a job needs (`--allow-full`) nor how a run ends.

#### Scenario: A job through a backend that is not an entry
- **GIVEN** `ISOLATED_GATES` with no entries, and a job that runs through the podman backend
- **WHEN** the job finishes
- **THEN** its run record says "job not isolated"
