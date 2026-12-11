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
