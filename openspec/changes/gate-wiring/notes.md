# gate-wiring notes

## 2026-12-11 — the proposal (Claude)

- Done: proposal, design, tasks and spec deltas, from steering's brief. No code. Feature-map rows are marked "Proposed (gate-wiring, not built)" and point at the code and tests each requirement extends, so the map stays complete.
- Read before writing: the CLI (`load_graph`, the shared flags, `limits_from`), `VerifierHandoff._gate` and its kernel probe hook, `PodmanSandbox.identity`, `graph/scripts/gate_probe.py`, gate isolation's design (D4, D6) and notes, and the template's `experiment_graph/` on agentic-starter's `experiment-graph` branch (e61a27d), read only.
- Conservative readings, logged:
  - "The short probe" is not defined anywhere, so the whole probe runs (gate isolation read it the same way).
  - No clean probe result is cached across gates.
  - A dirty probe stops the test command.
  - `serve` does not refuse a `podman` choice it cannot isolate.
  - The default stays `host`.
- Next: steering's review, then the owner's approval. No code before both.
- Watch out: the template's `VerifierGate` records the evidence commit as its verdict's `sha` and declares no `handoff`. Under PR 5 its runs cannot end `done` (runner-hardening notes, the migration note). Its own change must fix that before it can use any of this.

## 2026-12-11 — steering's review, six changes (Claude)

- An explicit `podman` choice with a graph that does not declare `gate` now refuses at `start` and `serve`. Before, the host gate kept running silently. Starting when podman cannot be isolated here still starts, as logged.
- The probe and `gate_facts` come only from the installed package (D2a), with a planted-copy test.
- The cache (D2b): built by the operator from the base's lockfile, outside the repository, every worktree and the state directory, and mounted read-only. A path inside any of them is refused, and a differing lockfile reads "the cache does not cover this checkout". One mutant each.
- `AGENTGRAPH_GATE_BACKEND` is read by the CLI at start only, and is absent from `child_env`.
- Task 4.1 is a required job. It reads back the identity, the probe result, the gate artifact's reason and the test command's result. Its failing variants (a leaking flag; an entry patched in-process over a leaking sandbox) must read "not isolated".
- The proposal now says near the top that PR 7's uncached entry runs no real tests (standard library only). Until a cached entry is reviewed, this change gives no project an isolated gate that runs them.
- "Not in scope" gains any change to what the template reports.

## 2026-12-11 — group 1 (tasks 1.1 to 1.3), built test-first

- Failing output first. Before the code, the new tests failed at collection or import:
  - `tests/runners/test_gate_probe.py`: `ImportError: cannot import name 'kernel_probe' from 'agentgraph.runners'`.
  - `tests/runners/test_handoff.py`: `ModuleNotFoundError: No module named 'agentgraph.runners.kernel_probe'`.
  - `tests/core/test_gate_isolation.py::test_a_gate_whose_kernel_probe_reached_a_canary_waits_for_the_human_saying_nothing_was_tested`: `ImportError: cannot import name 'GATE_PROBE_FAILED' from 'agentgraph.core.orchestrator'`.
- 1.1: the probe, its canaries, its judge and its gates are `agentgraph/runners/kernel_probe.py`; `scripts/gate_probe.py` imports `probe`, `Verdict` and `main` from it and keeps its CLI, so gate-probe.yml records the code the gate runs. Its mutants are re-pointed at the package and the script's identity is pinned by a test and a mutant.
- Deviation from D2's wording, logged: `run(sandbox, root)` runs the whole probe in a child process (`python -I -m agentgraph.runners.kernel_probe`), not in the orchestrator's process. Why: the probe sets the canary variable and `HTTP(S)_PROXY` in its own environment, and in the orchestrator that would reach agents started by other calls at the same time (`child_env` passes `LC_*`, and the proxy would break their network) and make any in-process HTTP call read as `fetch:proxy`. The child names the identity it probed; one that is not the gate's, or an answer that is not a verdict, is inconclusive. `-I` keeps the working directory and `PYTHON*` variables off its path (D2a); group 2's planted-copy tests prove it further.
- 1.2: the probe gets a fresh empty root under the state dir's `tmp` (the system temp area when a context has no state dir), removed afterwards. Only a `Verdict` counts: a bare word, "clean" included, is inconclusive.
- 1.2, a probe that reached a canary: the test command does not run; the gate artifact reads "inconclusive (gate not isolated: kernel probe reached <canaries>)"; the record's gate result is the fixed `GATE_PROBE_FAILED`, which a final may follow and which always waits for the human, never through `_gate_pass`, so dogfood never accepts a run whose tests never ran; the orchestrator logs `gate_probe_failed` with the canaries (`gate_probe_reached`, which the verifier wrapper always sets after the agent's meta). The human's question says the test command did not run. The accepted end keeps its text, "(test gate inconclusive)", which claims no pass. The note to the verifier agent states only what happened, with no rule about isolation (that rule is the template's, per the owner's decision).
- Steering's question: no verifier instruction text in `graph/agentgraph` makes isolation a ground to fail a change. The places that touch it: `runners/handoff.py`, `VerifierHandoff.run`'s note to the agent (facts only: the exit code, or that the gate did not run and why); `core/orchestrator.py` `_gate_pass` and `_final_gate_mark`, which combine the verdict and the gate and never turn isolation into a fail (it routes to the human gate); and `_await_acceptance`'s question to the human. The bundled graphs' verifier prompts do not mention isolation; `examples/toy_ml_graph.py`'s `VERIFIER_` says the `gate` artifact holds the test command's output, "already run on this checkout", which is untrue once a probe stops the command (the wrapper's note then says it did not run). Left as it is and named to steering, as the rule's wording is the template's.
- Mutants: `prove_tests.py --changed origin/gate-isolation` killed 216 of 217. The survivor, `the-probe-runs-in-the-orchestrators-process`, showed the child-process test checked the environment only after the run, which an in-process probe restores; the test now fails if the probe's `_environment` runs in the test's process at all, and the mutant is killed. 217 of 217.
- 1.3, the measurement: gate-probe run 48725839142 on 6bfabc8 (the hosted runner, attempt 1, success). One whole probe as the gate runs it (`kernel_probe.run(PodmanSandbox(), root)`: the child, the verifier checkout and the container) took 2 s, clean, with the identity checked; the script's own podman probe in the same job was clean too. At 2 s per gate, D2's choice of no cache across gates stands. The runner's kernel there was 7.0.0-1020-azure, a release PR 7's entry (7.0.0-1018-aws) does not list: on such a runner the rule runs this probe first, which is the case the wiring is for.
- CI run 48725839039 on 6bfabc8: green on attempt 1, every job (read from the jobs list).
