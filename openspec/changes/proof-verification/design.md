# Design

## Context

AGENTS.md's vendor-gate row made a different-vendor model's PASS the final word on a run. The owner replaces it with machine-checked proofs. `docs/proof-verification-spec.md` is agentic-starter's specification, copied word for word from its branch `proof-verification` at commit a7b55e004b818dab4ab2428acdb15e23bb3a9d16. That branch had no `scripts/check_proofs.py` when this change was written, so agentgraph's checker is written here, to the interface the spec gives. Everything below is agentgraph's: how it applies the spec, and where it departs from it.

## How the spec's names map here

| The spec says | Here |
|---|---|
| `scripts/check_proofs.py` | `graph/scripts/check_proofs.py`, a wrapper of `graph/agentgraph/runners/proofs.py` (the prover node runs the same module) |
| `tests/test_check_proofs.py`, one test per rule | `graph/tests/runners/test_proofs.py`: `test_each_rule_fails_on_a_model_that_breaks_it` has one case per rule, and the other tests cover the verdicts, fingerprints and the checkout |
| `tests/mutants.toml` | `graph/scripts/prove_tests.py`'s mutant list, which `prove_tests.py --changed` runs |
| `scripts/governance.py --pr-body` checks the PR's two sections | Not here: `scripts/check_pr_body.py` checks the checklist this repo pins. The PR body carries both sections by hand (deviation 4) |
| `global/` (the CLAUDE.md section, the skill, the Stop hook, the installer) | Not here: it packages the rule for every repository on a machine, which is the template's job |

## Decisions

- **D1. The verdict is the checker's report, not the agent's word.** `VerifierHandoff` with `tla_jar` and `dafny` runs `agentgraph.runners.proofs` as a child (`python -I`) through the gate's sandbox, on a fresh read-only checkout of the handed-off commit, before the test gate runs any agent-written code there. Its JSON verdict goes into the call's meta after the inner runner's, so the agent cannot claim it. The `verdict` artifact the next agent reads starts with the checkers' verdict and keeps the agent's own text after it, as a review that decides nothing. No checkers, no report, or a report that cannot be read gives `failed`.
- **D2. The identifiers stay.** The node is still a `verifier` in code and records, so stored runs and the console read the same. Judges and auditors load with any vendor and decide nothing about the end.
- **D3. The orchestrator's decisions are functions the proofs state.** `agentgraph.core.decide` holds the budget refusal, the hop check, the one-statement call claim and `final_end(proof, gate)`. `proofs/dafny` proves the same functions, and `proofs/tests` checks the Python against Dafny's compiled output on a full grid (`proofs/tests/Agreement.dfy`, outside `proofs/dafny` because it is a program, not a proof).
- **D4. The checker fails closed and never writes the checkout.** It copies `proofs/` to a temporary folder and runs the checkers there. TLC runs with `-noGenerateSpecTE` and a metadir of its own, and each spec runs with `-continue`, so every invariant of a cfg is judged on its own. With `-continue`, TLC says "No error has been found" and exits 0 even when it reported a violation (seen with tla2tools 1.7.4 and with the rolling 1.8.0 build), so the checker fails any run whose output names a violated property, whatever the summary line says. CI pins tla2tools 1.7.4 by hash: the `v1.8.0` release asset is a rolling build, rebuilt nightly, so no hash pins it. TLC 1.7.4 writes a trace spec only when asked (`-generateSpecTE`) and refuses `-noGenerateSpecTE`, so that one refusal is run again without the flag. TLC runs with one worker: 1.7.4 with `-continue` and two workers sometimes threw while evaluating a violated invariant (exit 255, 1 run in 4 on the mailbox spec), and every model here checks in seconds.
- **D5. Statements need the owner, in CI.** Each id's fingerprint is 8 hex digits of a sha256 over its PROPERTIES.md row and its statement. For TLA+, that is the operator with its cfg and every operator either uses, the spec's `Next` included, because a TLA+ property means nothing apart from its model. For Dafny, it is the signature with its requires and ensures and the functions they use. For Lean, it is the statement up to `:=` with the defs it uses and the axiom allowlist. Proof bodies are left out. `check_proofs --base` prints each changed id. The PR body's `- Accepted: <id> <fingerprint>` under `## Spec review` accepts it. Agents never write that line. The prover node runs rules 1 to 4 only: it has no PR body, and the owner's review is CI's `proofs` job's.
- **D6. Seeded bugs change one constant.** A bug spec `proofs/tla/bugs/<Spec>_<Invariant>_<k>.tla` is `EXTENDS <Spec>`, and its cfg is the spec's with another `BUG`. The spec carries each bug behind `BUG` (the code it is a model of has `BUG = "none"`), so "changes the model in one place" can be checked: the checker refuses a bug spec that is not `EXTENDS <Spec>` or whose cfg differs in anything else. A rejection counts only while the spec without the bug holds the invariant: a bug for a false property proves nothing.
- **D7. One cfg per spec.** Where a property needs other bounds than its spec's cfg (P-mbx-2 with crashes alone, P-mbx-4 with no failure), a module `EXTENDS` the spec and states the property under its own name, with its own cfg.

## Deviations from the spec

1. **The `\* bound:` line.** Each cfg also states the most distinct states TLC may find; more is "state limit hit", a FAIL (rule 3). The spec has no such line; it is how "TLC hitting its state limit" is checked here.
2. **Covers names the id back.** The Covers file must contain the id, so the map runs code to property too (the owner's "both ways"). The spec asks only that the path exists.
3. **P-comms-1 has no Covers or Follows.** No product code carries the cross-session pause (PROPERTIES.md), so its row breaks rule 4 and the verdict is `failed` until such code exists.
4. **The PR sections are not checked by a script here.** `## Proof verdict` and `## Spec review` are in the PR body; `check_pr_body.py` checks this repo's pinned checklist, and the spec's `governance.py --pr-body` is not ported.
5. **`dafny verify` runs once per file**, not on all files at once; each file must verify with no error and at least one thing verified.
6. **No Lean.** Nothing here needs it; the checker implements the Lean rules (lake build, the scan, the allowlist) and its tests run them on a faked lake.

## Risks

- The podman gate image has no Java or Dafny, so today a prover proves only through the host sandbox, which is not isolated: such a run still stops at the human gate.
- P-mbx-1, P-mbx-2 and P-run-1, as the owner stated them, are false of the code (a retry reorders, dead-lettering is by design, `cancelled` and revival). Their counterexamples are in PROPERTIES.md, beside restatements that hold, which wait for the owner's accept.
- The accept is a line of text; anyone who can edit the PR body can type it (the spec, section 8).
