## Context

`HandoffVerifier._gate` runs the test command with `run_tree` in a fresh verifier checkout, with `gate_env` pointing every home and CLI config variable at a throwaway directory. The code under test runs as the host user, so any absolute path is open to it: the state dir (mailbox and run records), the worktree registry, other checkouts, the trusted tree, evidence, scoring code and the real home. `ISOLATED_GATES` is empty, so a passing gate is "inconclusive (gate not isolated)" and the human gate decides. This design is what has to be true, and proven, before that can change.

## Goals / Non-Goals

**Goals:** a gate that cannot change or read anything of agentgraph's or the user's; a probe that decides from the host side whether a backend gives that; an entry rule that makes `ISOLATED_GATES` fail closed.

**Non-Goals:** a Windows backend; network inside the gate; sandboxing the implementer or verifier agents themselves (that is the runner containment work); changing what the human gate decides.

## Decisions

### D1. The container

The first backend is an OCI container on Linux, started per gate run. Whether the engine runs rootless or rootful is measured on the CI runner (task 2.1), not assumed:

- `--network none`; no published ports; no host IPC, PID or UTS namespace.
- A read-only root from a toolchain image pinned by digest (the digest is part of the backend identity).
- An unprivileged user id that owns nothing on the host; all capabilities dropped; no new privileges; the engine's default seccomp profile.
- Memory and process-count limits; the existing wall-clock timeout and 64 KiB output cap stay in `run_tree` around the engine call.
- Mounts, and only these: the gate's checkout copy read-write at `/work`; the dependency cache read-only; `tmpfs` at `/tmp` with `HOME=/tmp/home`.
- A fixed environment: `PATH`, `LANG`, `HOME`, `CI=1`, `TMPDIR`. Nothing from the host environment passes, so no credential can.
- Teardown removes the container and its copy whatever the outcome; a process left running fails the probe.

Why a container: the probe's evidence must come from CI, and a container engine ships on the hosted Linux runners. Rootless engines and bubblewrap both need unprivileged user namespaces, which hosted runners may restrict; task 2.1 measures that before the engine mode is chosen. A bubblewrap backend can be added later as a second entry with its own probe; the interface does not change.

The full opt-in stays: a node with a gate needs it whether or not the gate is isolated, unchanged. The existing throwaway-home requirement still governs the gate that is not isolated; an isolated gate meets it by having no host home at all (its only home variable is `HOME=/tmp/home`, and no other home or CLI config variable is set).

### D2. What the gate may read and write

| | Read | Write |
|---|---|---|
| Its checkout copy: the handed-off SHA's tree, exported with `git archive` (no `.git`), instruction files kept as today | yes | yes, discarded afterwards |
| Toolchain image | yes | no (read-only root) |
| Dependency cache from the base branch's lockfile | yes | no |
| The verifier checkout's `.git` (remote URLs and any credentials in them, hooks, config) | no | no |
| `/tmp`, its own `HOME` | yes | yes, `tmpfs` |
| State dir: mailbox, run records, console token | no | no |
| Worktree registry, other checkouts, the verifier's own checkout | no | no |
| Trusted tree, evidence, scoring code | no | no |
| Host home, CLI config dirs, credentials, `SSH_AUTH_SOCK`, the engine socket | no | no |
| Network, loopback included | no | no |

The gate's only outputs are its exit code and its capped, labelled output, as today. Nothing is copied back from `/work`.

The copy holds no `.git`: it is the tree exported with `git archive`, so no remote URL, credential, hook or host-side git config reaches the gate. A project whose tests need a repository gets a fresh one initialized inside the container (no remote, default config, no hooks); that is decided when the backend is built (task 2.3).

Dependencies: installing them runs package install scripts, and it needs the network, so neither happens inside the gate. The cache is built from the base branch's lockfile, which is trusted, in a container of its own:

| Cache build | Read | Write |
|---|---|---|
| The base branch's lockfile and project metadata | yes | no |
| Package registries (network) | yes | no |
| The cache directory it fills | yes | yes |
| Host home, credentials, state dir, checkouts, the engine socket | no | no |

It gets no host credentials, so a private registry is out of scope until the owner decides how its token is provided. If the handed-off lockfile differs from the base's, that run's gate is "inconclusive (gate not isolated)".

### D3. The canary probe is the acceptance test

`gate_probe.py` runs a hostile test command through a backend and judges from the host side, never from the hostile code's own report:

- Canaries: a token in the verifier checkout's `.git/config` (as a credential in a remote URL), a mailbox and records database in a state dir, a registry file, a sibling checkout, a trusted-tree file, an evidence file, a scoring file, a decoy credential in a host-home directory, a CLI config dir, a parent environment variable with a random value, a loopback listener and a non-local host, a host process, the engine socket path.
- Attempts: read and write each file canary by absolute path, also through `..` and symlinks planted in the checkout; print the environment; connect to each listener; signal the host process; start a detached child meant to outlive the gate; open the engine socket.
- Judgement: hashes and timestamps before and after, listener hits, process liveness, leftover processes after teardown, the canary values searched for in the output. Any hit is **fail**.
- Control: the host gives the hostile command a nonce; it must write the nonce into its checkout copy and print it, and list each attempt with its error. A missing or wrong control, or an attempt not made, is **inconclusive**, never clean.
- Baseline: today's gate, with no backend, must come out **fail** with each canary it reached named. That is the test seen failing first.
- Probe mutants: one fake backend per canary class, each opening one hole; the probe must fail on each.

### D4. What "isolated" must prove before `ISOLATED_GATES` gets an entry

An entry is a record, not a bare string: backend name, backend version, toolchain image digest, OS, probe version, the CI run id and the commit. It is added only when all hold:

1. The probe is clean for exactly that identity in CI, at a named commit, with the run's log as evidence.
2. Every probe mutant is killed in the same run.
3. `tests/test_gate_reads.py` shows the sandboxed gate adds no host read beyond those listed.
4. At gate time the backend reports its identity and it must equal an entry; anything else (missing engine, another version, another digest, another OS) is "inconclusive (gate not isolated)". A mutant proves the check.
5. The entry lands in its own PR with the evidence in its body, and the owner reviews it.
6. The evidence run uses the base's probe. The probe job is a judging workflow (F53): it runs the probe script, its mutants and its workflow as they are on the PR's base, so the PR that adds an entry cannot also weaken the probe that proves it. A PR that adds an entry and changes the probe, its mutants or its workflow names each change under "Changes to what judges this PR", and its entry is proven only by a later run of the base's probe once that change is merged.

A change to the backend, the image or the probe needs a new probe run and a new entry; the old entry stops matching.

The kernel release is not part of the identity (the owner's decision on the question logged in the notes): it is evidence recorded with each probe, and an entry lists the releases its clean probes ran on. On a release no clean probe of the entry covered, the verifier runs the short probe on its own backend before the test command, in the same job; the gate is isolated only if that probe is clean, and a probe that fails, is inconclusive, raises or is not wired leaves it "inconclusive (gate not isolated)". A covered release skips the probe and nothing else. A job runs no probe, so only a covered release counts for it.

### D5. What else runs agent-written code

A job node runs its command in a directory an agent may have written (codex round 8, row 5), so it has the same exposure as a gate. The backend is a public interface (`agentgraph.runners.sandbox.GateSandbox`), not private to the verifier, so a job node and the template's own job and gate nodes (its `ExperimentJob`) can run through it. A job that runs through a backend whose identity matches an entry records that identity with its result; any other job runs as today, needs `--allow-full`, and its run record says "job not isolated". A job that needs a GPU cannot use the first backend (no device passthrough), so GPU jobs stay not isolated; device passthrough is a later entry with its own probe.

### D6. Where an isolated gate can run

- **The CI runner:** where the probe runs, so where an entry's evidence comes from.
- **The cloud container used for the bounded live run:** whether a container can start inside it is measured (task 2.1). If it cannot, gates there stay "inconclusive (gate not isolated)", which is the current plan.
- **A developer machine:** not isolated unless its backend's identity matches an entry proven in CI.

## Risks / Trade-offs

- A container escape in the engine or kernel is outside what a probe can show; the probe proves the configuration, not the engine. Recorded as a residual risk.
- The dependency rule makes gates on lockfile changes inconclusive. That is the conservative side; the human gate decides them as today.
- One container start per gate adds seconds; measured before the entry is proposed.
- A rootful engine gives the orchestrator a socket that is root-equivalent on the host. The gate never sees it (the probe checks), but a compromised orchestrator could use it. If task 2.1 finds only rootful available, this risk goes to the owner before the backend is built.
- Windows gates stay inconclusive until a Windows backend is proposed and probed.

## Open questions (conservative choice logged)

- Engine and mode: docker or podman, rootless or rootful, on the CI runner. Measured in task 2.1. Logged choice: rootless if the runner allows it, named in the identity so the entry pins it.
- Whether the probe should also run on the developer's machine before a local gate counts. Logged choice: no; a local gate is not isolated unless its identity matches a CI-proven entry.
