Nothing here starts before the proposal is reviewed by steering and approved by the owner. Each task is test-first, with the failing output in notes, and each check is proven on a mutant.

## 1. The probe in the package

- [x] 1.1 Move `gate_probe.probe` and its canary cases to `agentgraph/runners/kernel_probe.py` (stdlib only). `graph/scripts/gate_probe.py` imports it and keeps its CLI. The script's tests and mutants are re-pointed at the package and still kill.
- [x] 1.2 `VerifierHandoff._gate`: a `fail` probe stops the test command and reads "inconclusive (gate not isolated: kernel probe reached …)", with a `gate_probe_failed` event. An inconclusive, raising or unknown probe runs the command and never passes.
- [x] 1.3 Measure one whole probe on the hosted runner (seconds per gate). Record it in notes before 3.3.

## 2. The choice

- [x] 2.1 `GateChoice(backend, cache)` with `sandbox()` and `probe()`. Refused combinations are a `CliError` before anything runs.
- [x] 2.2 `--gate-backend` and `--gate-cache` on `start` and `serve`; `AGENTGRAPH_GATE_BACKEND` with the flag winning.
- [x] 2.3 `load_graph` passes `gate=choice` only to a callable that declares `gate`. The bundled graphs declare it and use it for every verifier and sandboxed job.
- [x] 2.4 `gate_facts(sandbox, checkout, probe)`: the one writer of the three gate facts. `_gate` uses it, and a test pins that they agree.
- [x] 2.5 An explicit `podman` choice with a graph that does not declare `gate`: `start` and `serve` refuse, with the reason.
- [x] 2.6 The probe and `gate_facts` come from the orchestrator's installed package: a checkout and an implementer's worktree that carry clean-reporting copies change nothing.
- [x] 2.7 The cache: `graph gate-cache build --base <ref> DIR` from the base's lockfile. A path inside the repository, a worktree or the state directory is refused, the mount is read-only, and a differing lockfile reads "the cache does not cover this checkout". One mutant each.
- [x] 2.8 `AGENTGRAPH_GATE_BACKEND` is read by the CLI at start only, and is absent from `child_env`.

## 3. Saying why

- [x] 3.1 `gate_readiness(choice, checkout)` and its fixed reasons, each tested on a scripted podman, on Windows and on macOS.
- [x] 3.2 `graph --dry-run start` prints readiness per verifier (and in `--json`). `graph gate-status` prints it for this machine. Neither starts a container.
- [x] 3.3 The verdict's `gate` artifact carries the reason, and notify and the console show it.
- [x] 3.4 Two caches built from one lockfile give one identity.

## 4. End to end and docs

- [x] 4.1 A required CI job runs one gate through `graph start --gate-backend podman` on the hosted runner, and reads back the identity, the probe result, the gate artifact's reason and the test command's result. Its failing variants (a leaking flag, which changes the identity; an entry patched in-process, by a pytest on the runner, over a leaking sandbox, which the probe catches) must each read "not isolated", and the job fails otherwise.
- [x] 4.2 AGENTS.md rows, the features map, the README's gate section, and "Getting an isolated gate" for a vendoring project (D4), with the reasons it reports when it cannot.
- [x] 4.3 The re-vendor migration note gains `GateChoice` (with `interpreter()`), `gate_facts` (with the run's `cancelled`), the `gate` parameter and the new reasons, each with the line the template changes. It also lists the three places in `graph/agentgraph` where verifier text or verdict-combining code sits, for the owner's rule (the verifier judges the change only; isolation is the gate's to report and never a ground to fail): `runners/handoff.py`'s note to the verifier (`JUDGE_THE_CHANGE_ONLY`), `core/orchestrator.py`'s gate constants, `PASSABLE`, `_latest_gate` and `_await_acceptance` (a pass on a gate not isolated becomes a human question, never a fail), and the bundled toy prompt (`examples/toy_ml_graph.py`, which the dogfood graph reuses).

## 5. Cached gate prep (for the cached entry's own PR)

- [x] 5.1 The package probe's write canary on the cache: the hostile command tries to change the cache at `/deps`, and the host-side judge reads any change to its tree as `write:cache`; proven on a stand-in whose mount is writable.
- [x] 5.2 gate-probe's cached step builds the cache with `graph gate-cache build` from a lockfile at a commit, keeps the probe's stderr, and prints the cached identity and the kernel release.
- [x] 5.3 D6 corrected, and every line of it names the test and mutant that carry it, checked by `tests/repo/test_design_claims.py`.
- [x] 5.4 `gate-e2e`'s pin reads whether an entry is recorded, so an entry does not break it.

