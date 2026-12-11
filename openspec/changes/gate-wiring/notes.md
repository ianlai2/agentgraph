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
