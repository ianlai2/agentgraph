# Proposal

## Why

The verification spec gave a run's final PASS/FAIL to a verification agent: a verifier, judge or auditor on a different vendor from the implementer (the vendor gate), a same-vendor pass capped `inconclusive`. A model's verdict is still a model's verdict. The owner replaces it with machine-checked proofs: the run's verdict comes from proof checkers that agentgraph runs itself. Isolation, containment, budgets, the human gate and mutant-proven tests stay as they are.

## What Changes

- `docs/proof-verification-spec.md` and `scripts/check_proofs.py`: agentic-starter's specification and checker, copied word for word (its branch `proof-verification` at 1775275) and pinned by blob id in `scripts/check_canonical.py`.
- `proofs/`: TLA+ models (TLC) of the mailbox, the run lifecycle, the human gate, the final gate, budgets and cross-session pause/resume, each invariant with a seeded bug TLC must reject; Dafny proofs of the budget and hop decisions and of how a run ends; `proofs/PROPERTIES.md` mapping every id to its file, code and test, both ways.
- `graph/scripts/check_proofs.py` (`agentgraph.runners.proofs`): the spec's pass rule, checked by script, with verdicts `proved`, `failed` and `unreviewed`, written here to the spec's interface before the template had a script; the prover node runs it, inside the vendored product.
- The verifier node becomes the prover: an agent may write proofs, but the run's verdict is the checkers', run read-only on the handed-off commit through the gate's sandbox. A run ends `done` only on `proved` and a test gate proven isolated.
- The vendor gate no longer decides anything: a checker of any vendor loads, the vendor is recorded, and `--allow-same-vendor` is only recorded.
- Three fixes the models found, with tests and mutants: the call budget is tested and counted in one statement (P-bud-2), a final is checked again in the transaction that applies it (P-gate-2), and a claimed batch reaches the agent in send order (P-mbx-4).
- CI job `proofs`: TLC and Dafny pinned by hash, the agreement tests, agentgraph's checker for each property's verdict, then the template's `check_proofs` (rules 1 to 4) and `check_proofs --review-only --base --pr-body` (rule 5), which decide.

## Impact

- `graph/agentgraph/core/` (a new `decide.py`; the orchestrator's vendor gate removed), `graph/agentgraph/runners/handoff.py` and `proofs.py`, `scripts/verify_graph.py`, the example graphs' text, the README.
- A graph whose verifier is given no checkers can no longer end `done`: its verdict is `failed`.
- CI is red on the `proofs` job until every property is proved and the owner accepts the statements.
