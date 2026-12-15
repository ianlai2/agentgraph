# Tasks

## 1. Models

- [x] 1.1 `proofs/tla`: the mailbox, the run lifecycle, the human gate, the final gate, budgets and pause/resume, one cfg per spec with explicit bounds and a state bound, each invariant with a seeded bug in `proofs/tla/bugs/` that TLC rejects.
- [x] 1.2 `proofs/dafny`: P-bud-1 and how a run ends, each lemma with its body; `proofs/tests` checks the Python against the Dafny functions.
- [x] 1.3 `proofs/PROPERTIES.md` in the spec's columns: every id to its file, code and test, both ways; counterexamples for the false ones.
- [x] 1.4 `docs/proof-verification-spec.md`: the template's spec word for word; agentgraph's own text and deviations in design.md.
- [x] 1.5 The template's checker runs the models: each cfg sets `CHECK_DEADLOCK FALSE`, each seed is its spec written out whole, each false statement has a spec of its own, and every Covers and Follows names a definition.

## 2. The checker

- [x] 2.1 `agentgraph.runners.proofs` and `graph/scripts/check_proofs.py [--root DIR] [--json] [--base REF] [--pr-body FILE] [--tlc-timeout S]`: the spec's pass rule, each rule with a failing case and a mutant.

## 3. The prover

- [x] 3.1 The verifier's verdict is the checkers', run through the gate's sandbox on the handed-off commit; fail closed; it runs agent code, so `--allow-full`.
- [x] 3.2 The vendor gate removed from the decision; the vendor and the override recorded only.
- [x] 3.3 The call budget tested and counted in one statement (P-bud-2); a final checked again when applied (P-gate-2); a claimed batch in send order (P-mbx-4).
- [x] 3.4 AGENTS.md rows, features, README, the skill and the examples' text.

## 4. CI

- [x] 4.1 Job `proofs`: TLC and Dafny pinned by hash, the agreement tests, then `check_proofs`; the cost rules list it.
- [x] 4.2 The template's `scripts/check_proofs.py` (agentic-starter 1775275) copied word for word and pinned with the spec by `scripts/check_canonical.py`; the `proofs` job's verdict is that script, rules 1 to 4, then rule 5 (`--review-only`) last.
