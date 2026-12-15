# Proposal

## Why

The verification spec gave a run's final PASS/FAIL to a verification agent: a verifier, judge or auditor on a different vendor from the implementer (the vendor gate), a same-vendor pass capped `inconclusive`. A model's verdict is still a model's verdict. The owner replaces it with machine-checked proofs: the run's verdict comes from proof checkers that agentgraph runs itself. Isolation, containment, budgets, the human gate and mutant-proven tests stay as they are.

## What Changes

- `proofs/`: TLA+ models (TLC) of the mailbox, the run lifecycle, the human gate, the final gate, budgets and cross-session pause/resume, each invariant with a seeded-bug cfg TLC must reject; Dafny proofs of the budget and hop decisions and of how a run ends; `proofs/PROPERTIES.md` mapping every P-id to its statement, checks and code, both ways.
- `graph/scripts/check_proofs.py` (`agentgraph.runners.proofs`): the pass rule, checked by script, with verdicts `proved`, `failed` and `unreviewed`; the template repository had no copy of the spec or the script, so both are written here (`docs/proof-verification-spec.md`).
- The verifier node becomes the prover: an agent may write proofs, but the run's verdict is the checkers', run read-only on the handed-off commit through the gate's sandbox. A run ends `done` only on `proved` and a test gate proven isolated.
- The vendor gate no longer decides anything: a checker of any vendor loads, the vendor is recorded, and `--allow-same-vendor` is only recorded.
- Two fixes the models found, with tests and mutants: the call budget is tested and counted in one statement (P-bud-1), and a final is checked again in the transaction that applies it (P-gate-2).
- CI job `proofs`: TLC and Dafny pinned by hash, the agreement tests, then `check_proofs`.

## Impact

- `graph/agentgraph/core/` (a new `decide.py`; the orchestrator's vendor gate removed), `graph/agentgraph/runners/handoff.py` and `proofs.py`, `scripts/verify_graph.py`, the example graphs' text, the README.
- A graph whose verifier is given no checkers can no longer end `done`: its verdict is `failed`.
- CI is red on the `proofs` job until every property is proved and the owner accepts the statements.
