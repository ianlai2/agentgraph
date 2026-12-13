## ADDED Requirements

### Requirement: The kernel probe is wired for a chosen podman backend
A gate choice of `podman` SHALL wire the canary probe (the whole probe, from the package) as the verifier's kernel probe. On a kernel release the entry does not list, it SHALL run on the gate's own sandbox before the test command, in the same job, for every gate. A probe that reached a canary SHALL stop the test command. Any other result but `clean` SHALL leave the gate not isolated.

#### Scenario: A probe that reaches a canary
- **GIVEN** a podman gate whose identity is an entry, on a kernel release the entry does not list
- **WHEN** the probe reaches a canary
- **THEN** the test command does not run, the gate reads "inconclusive (gate not isolated: kernel probe reached <canaries>)", and an event names them

#### Scenario: An inconclusive probe
- **GIVEN** the same gate
- **WHEN** the probe is inconclusive or raises
- **THEN** the test command runs and the gate reads "inconclusive (gate not isolated: kernel probe inconclusive: <why>)", never a pass

#### Scenario: A covered kernel release
- **GIVEN** a podman gate whose identity is an entry, on a kernel release the entry lists
- **WHEN** the gate runs
- **THEN** no probe runs and nothing else is skipped

### Requirement: The probe and the gate facts come from trusted code
The kernel probe and `gate_facts` SHALL be loaded from the orchestrator's own installed package, never from the checkout under test or anything an implementer can write. The dependency cache SHALL be built from the lockfile at the approved base, outside the repository and every worktree, and mounted read-only in the gate.

#### Scenario: A checkout that carries its own probe
- **GIVEN** a checkout and an implementer's worktree that each carry `agentgraph/runners/kernel_probe.py` reporting `clean`
- **WHEN** the gate runs its kernel probe
- **THEN** the trusted probe runs, and the planted one is never imported

#### Scenario: A checkout the cache does not cover
- **GIVEN** a cache built from the base's lockfile, and a checkout whose lockfile differs
- **WHEN** the gate passes
- **THEN** it reads "inconclusive (gate not isolated: the cache does not cover this checkout)"

### Requirement: A gate's isolation facts have one writer
Every gate that runs agent-written code, in this repo or in a project that vendors `graph/`, SHALL record its isolation facts (`gate_isolation`, `gate_kernel`, `gate_kernel_probe`) through `gate_facts(sandbox, checkout, probe)`, read at gate time from the sandbox the command ran in.

#### Scenario: The verifier and the helper agree
- **GIVEN** one sandbox and one checkout
- **WHEN** `VerifierHandoff` runs its gate and `gate_facts` is called on them
- **THEN** both record the same three facts
