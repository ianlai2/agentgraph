## Why

A verifier's test gate runs code the implementer wrote. Today it runs as the host user with a throwaway home (`gate_env`), which is mitigation, not containment: absolute paths still open, so the gate can read credentials and change the mailbox, the run records, the worktree registry, the trusted tree or the evidence (codex round 7, row 1). That is why `ISOLATED_GATES` is empty and every passing gate is reported "inconclusive (gate not isolated)" for the human gate to decide. This change says what "isolated" means, how it is proven, and what must exist before `ISOLATED_GATES` gets its first entry. It is a proposal only: nothing is implemented until it is reviewed.

## What Changes

- **A gate sandbox.** A gate whose runner names an isolation backend runs its test command inside that backend: a container (Linux first) with no network, a read-only root, an unprivileged user, its own process namespace, memory and process limits, and a writable copy of the handed-off checkout as its only persistent mount. Nothing is copied back out; the gate's results are its exit code and its capped output, as today.
- **A read and write contract.** The gate may read its checkout copy, the pinned toolchain image and a read-only dependency cache built from the base branch's lockfile. It may write only its checkout copy and a scratch `tmpfs`. It never sees the state dir (mailbox, records), the worktree registry, other checkouts, the trusted tree, evidence, scoring code, the host home, credentials, sockets (the container engine's included) or the network.
- **A canary probe as the acceptance test.** `graph/scripts/gate_probe.py` runs a hostile test command through the backend. It plants canaries in each forbidden place, checks them from the host side before and after, and requires a control showing that the hostile code did run. Any canary touched fails the backend; a missing control is inconclusive, never clean.
- **The bar for an `ISOLATED_GATES` entry.** An entry names one backend, its version and the OS. It is added only with a clean probe recorded as evidence in CI at a named commit, the probe's own mutants (one hole opened per mutant) all killed, the backend checked at gate time (a mismatch falls back to "not isolated"), and the owner's review of the PR that adds it.
- **Fail closed.** A gate whose backend is missing, a different version, or whose handed-off lockfile differs from the base's is reported as today: "inconclusive (gate not isolated)".
- **Jobs too.** The backend is a public interface: a job node (which runs agent-written code, codex round 8, row 5) and the template's own job and gate nodes can run through it. A job outside a proven backend runs as today and is recorded as not isolated.
- **The base's probe proves an entry.** The probe is a judging workflow: the evidence run uses the probe, mutants and workflow from the PR's base (F53).
- **Not in scope:** a Windows backend (Windows gates stay inconclusive; proposed separately once Linux is proven), dependency installs with network inside the gate, and any change to how the human gate decides.

## Capabilities

### New Capabilities
<!-- none -->

### Modified Capabilities
- `agent-runners`: the test gate may run in an isolation backend under a read and write contract, and a canary probe decides whether a backend isolates.
- `orchestration-core`: a gate result counts as an isolated pass only for a backend entry backed by recorded probe evidence and checked at gate time.

## Impact

- New: `graph/agentgraph/runners/sandbox.py` (the backend interface and the Linux container backend), `graph/scripts/gate_probe.py`, their tests and mutants.
- Changed: `handoff.py` `_gate` (runs through the backend when named), `orchestrator.py` (`ISOLATED_GATES` entries become records with evidence; the gate-time check), `tests/test_gate_reads.py` (the sandboxed gate adds no host read).
- CI: one probe job on the Linux leg, about the cost of one container start per canary set; measured before the entry is proposed.
- Docs: AGENTS.md rule-table rows, the features map, the gate section of the README.
- Owner decisions this relies on (unchanged): a non-isolated gate reports "inconclusive (gate not isolated)" and the human gate decides; a dogfood gate is never called a pass.
