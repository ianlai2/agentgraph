# Tasks

## 1. Models

- [x] 1.1 `proofs/tla`: the mailbox, the run lifecycle, the human gate, the final gate, budgets and pause/resume, each cfg with explicit bounds and a state bound, each invariant with a seeded bug TLC rejects and a twin cfg that passes.
- [x] 1.2 `proofs/dafny`: P-bud-1 and how a run ends, statements in `*_spec.dfy`, proofs in `*_proof.dfy`; `proofs/tests` checks the Python against them.
- [x] 1.3 `proofs/PROPERTIES.md`: every P-id to its statement, checks and code, both ways; counterexamples for the false ones.

## 2. The checker

- [x] 2.1 `agentgraph.runners.proofs` and `graph/scripts/check_proofs.py [--root DIR] [--json]`: the pass rule, each rule with a failing case and a mutant.

## 3. The prover

- [x] 3.1 The verifier's verdict is the checkers', run through the gate's sandbox on the handed-off commit; fail closed; it runs agent code, so `--allow-full`.
- [x] 3.2 The vendor gate removed from the decision; the vendor and the override recorded only.
- [x] 3.3 The call budget tested and counted in one statement (P-bud-1); a final checked again when applied (P-gate-2).
- [x] 3.4 AGENTS.md rows, features, README, the skill and the examples' text.

## 4. CI

- [x] 4.1 Job `proofs`: TLC and Dafny pinned by hash, the agreement tests, then `check_proofs`; the cost rules list it.
