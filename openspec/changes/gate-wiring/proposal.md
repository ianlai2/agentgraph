## Why

Gate isolation built the rootless podman gate, the canary probe and the first `ISOLATED_GATES` entry (PR 7, with the owner). Nothing can use them yet. No CLI path builds a podman gate: the CLI and the example graph construct `VerifierHandoff` with the default host sandbox, whose identity is never an entry. No kernel probe is wired, so on any kernel release the entry's evidence did not cover, the verifier reads "not run (no probe)" and the gate is not isolated. The entry therefore changes nothing for a user of the CLI, and nothing for the template that vendors `graph/`. Every passing gate still reads "inconclusive (gate not isolated)" and waits for the human gate.

## What Changes

- **Selecting a gate backend.** `graph start` and `graph serve` take `--gate-backend {host,podman}` (default `host`, also read from `AGENTGRAPH_GATE_BACKEND`) and `--gate-cache DIR` (a dependency cache built by `build_cache`). The choice becomes one `GateChoice` that `load_graph` hands to a graph callable declaring a `gate` parameter. The bundled graphs declare it and pass it to every `VerifierHandoff` and sandboxed job. A graph that does not declare it keeps the host sandbox, and `--dry-run` says so for each verifier.
- **The kernel probe, wired.** The canary probe moves into the package (`agentgraph.runners.kernel_probe`, stdlib only), and the choice wires it for the podman backend. It is the whole probe, every canary class: gate isolation read "the short probe" that way, because no subset is defined, and a subset would need its own evidence that it finds what the whole probe finds. On a kernel release the entry does not list, it runs on the gate's own backend before the test command, in the same job, for every gate. Clean: the gate can be isolated. Probe reached a canary: the test command does not run, the gate reads "inconclusive (gate not isolated: kernel probe reached …)", and the run's events record it. Probe inconclusive, raised, or missing: the test command runs as today and the gate reads "inconclusive (gate not isolated: kernel probe …)". It is never a pass.
- **Saying why, before and after.** `graph --dry-run start` and a new `graph gate-status` print, for the chosen backend on this machine: its identity, whether that is an entry, whether this kernel release is covered, whether the probe would run, and, when the gate cannot be isolated, the one reason. The reasons are: Windows, podman missing, rootful podman, a different podman version, image or flags, a cache that does not cover the checkout, or no entry for the cached identity. The verdict's `gate` artifact carries the same reason.
- **The template's path.** A project that vendors `graph/` gets an isolated gate by doing what the CLI does: build its gate and job sandboxes from one `GateChoice`, and record a gate's facts through one public helper, `gate_facts(sandbox, checkout, probe)`, never by hand. Where it cannot (Windows, no podman, a rootful engine, an identity with no entry), every passing gate reads "inconclusive (gate not isolated: <reason>)" and the human gate decides, as today. Never a pass.
- **The cached gate's own entry.** The entry in PR 7 is the uncached gate, and its image has only the Python standard library, so a test command needing `pytest` fails there. A cached identity needs its own entry: its own PR, the base's probe run and the owner's review, as the first one did. This change makes the cached gate's identity stable enough to be an entry, and proposes no entry itself.

## Capabilities

### New Capabilities
<!-- none -->

### Modified Capabilities
- `graph-cli`: a gate backend is chosen on the command line, shown in dry run, and reported by `gate-status`.
- `agent-runners`: the kernel probe is wired for a chosen backend, and a gate records its facts through one helper.
- `orchestration-core`: a gate whose kernel probe reached a canary does not run its test command, and its verdict says why.

## Impact

- New: `graph/agentgraph/runners/kernel_probe.py` (the canary probe, moved from `graph/scripts/gate_probe.py`, which then imports it); `GateChoice` and `gate_facts` in `agentgraph/runners/sandbox.py`; a `gate-status` command; tests and mutants.
- Changed: `cli.py` (flags, `load_graph`, dry run), `examples/toy_ml_graph.py` and the demo graphs (declare `gate`), `handoff.py` (the probe's dirty and missing results), `notify.py` and the console (the reason shown).
- The template: its own change, in agentic-starter, after this lands and is re-vendored. It is listed here only as the contract it uses.
- CI: the `gate-probe` workflow also runs the CLI path end to end on the hosted runner (one gate through `--gate-backend podman`), about one container start more. It is measured before the CI change.
- Docs: AGENTS.md rule rows, the features map, the README's gate section, and a "getting an isolated gate" section for a vendoring project.
- Owner decisions this relies on (unchanged): a non-isolated gate reports "inconclusive (gate not isolated)" and the human gate decides; the kernel release is evidence, not identity; Windows gates stay inconclusive; an `ISOLATED_GATES` entry needs its own PR, probe evidence and the owner's review.

## Not in scope

- A Windows, macOS, docker or rootful backend: each stays "inconclusive (gate not isolated)".
- Any new `ISOLATED_GATES` entry, the cached one included: each goes in its own PR.
- Network inside the gate, and dependency installs at gate time.
- GPU jobs through a sandbox: still refused.
- Gate-isolation task 3.4 (the probe job runs the base's probe): it stays in gate-isolation.
- Any change to how the human gate decides, or to what `accepted` and `done` mean.
- Changing the template's code: that is agentic-starter's own change.
