Nothing here starts before the proposal is reviewed. Each task is test-first with the failing output in notes, and each check is proven on a mutant.

## 1. The probe first (acceptance test)

- [x] 1.1 `gate_probe.py`: plant canaries (state dir with a mailbox and records database, worktree registry, a sibling checkout, the trusted tree, an evidence file, a scoring file, a host-home decoy credential, a token in the verifier checkout's `.git/config`, a CLI config dir, a parent environment variable, a host loopback listener and a non-local host, a host process, the container engine socket path), run a hostile test command through a named backend, and judge from the host side: before and after hashes and timestamps, listener hits, process liveness, leftover processes after teardown.
- [x] 1.2 The control: the hostile command writes a nonce given at start into its checkout copy and prints it; the host reads both. A missing or wrong control makes the result inconclusive, never clean. Every attempt is listed; one not attempted makes the result inconclusive.
- [x] 1.3 Baseline: the probe run against today's gate (no backend) is not clean and names each canary it reached. This is the test seen failing first.
- [x] 1.4 Mutants: one per canary class, each a fake backend that opens that one hole; the probe must fail on every one.

## 2. The Linux backend

- [x] 2.1 Measure on the hosted Linux runner, and in the cloud container used for the bounded live run (whether a container can start there at all): which engine ships, whether rootless works (unprivileged user namespaces), and the seconds one container start costs. Rootful only goes to the owner first (design, Risks).
- [x] 2.2 `GateSandbox` interface: `run(command, checkout_copy, timeout, cap, cancelled) -> result`, plus `identity()` (backend name, version, OS).
- [x] 2.3 The container backend: no network, read-only root, an unprivileged user, all capabilities dropped, no new privileges, its own process namespace, memory and process limits, the checkout copy as the only writable mount, `tmpfs` scratch, a fixed environment with no credentials, the toolchain image pinned by digest. Teardown removes the container whatever happens.
- [x] 2.4 The dependency cache: built from the base branch's lockfile in a container of its own (registries only, no host credentials, no host mounts but its output), mounted read-only in the gate. A handed-off lockfile that differs from the base's makes the gate not isolated for that run.
- [x] 2.5 The probe is clean on the backend in CI, and the probe's mutants are killed.

## 3. Wiring and the entry

- [x] 3.1 `_gate` runs through the backend when the runner names one; the timeout, output cap, cancellation and output labelling stay as today.
- [x] 3.2 `ISOLATED_GATES` entries become records naming the backend identity, the probe version, the CI run and the commit. At gate time the backend's `identity()` must match an entry or the gate is "inconclusive (gate not isolated)".
- [x] 3.3 `tests/test_gate_reads.py`: the sandboxed gate adds no host read beyond the listed ones.
- [ ] 3.4 The probe job runs the base's probe, mutants and workflow; a PR that adds an entry and changes any of them names each change under its heading, and its entry waits for a run of the base's probe.
- [ ] 3.5 A job node runs through a named backend; a job outside a proven backend is recorded as "job not isolated". The template's `ExperimentJob` can use the same interface.
- [ ] 3.6 The first entry lands in its own PR with the probe evidence in its body; the owner reviews it. Nothing here answers a human gate.

## 4. Docs

- [ ] 4.1 Spec delta, AGENTS.md rows (the probe decides isolation; an entry needs evidence; fail closed), the features map, README gate section.
- [ ] 4.2 Follow-up recorded: a Windows backend proposal, measured, after Linux is proven.
