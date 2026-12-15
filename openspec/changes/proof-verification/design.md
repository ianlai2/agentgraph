# Design

## Context

AGENTS.md's vendor-gate row made a different-vendor model's PASS the final word on a run. `docs/proof-verification-spec.md` states the replacement; this change implements it in agentgraph.

## Decisions

- **D1. The verdict is the checker's report, not the agent's word.** `VerifierHandoff` with `tla_jar` and `dafny` runs `agentgraph.runners.proofs` as a child (`python -I`) through the gate's sandbox, on a fresh read-only checkout of the handed-off commit, before the test gate runs any agent-written code there. Its JSON verdict goes into the call's meta after the inner runner's, so the agent cannot claim it; the `verdict` artifact the next agent reads starts with the checkers' verdict and keeps the agent's own text after it as a review that decides nothing. No checkers, no report, or a report that cannot be read gives `failed`.
- **D2. The identifiers stay.** The node is still a `verifier` in code and records, so stored runs and the console read the same; judges and auditors load with any vendor and decide nothing about the end.
- **D3. The orchestrator's decisions are functions the proofs state.** `agentgraph.core.decide` holds the budget refusal, the hop check, the one-statement call claim and `final_end(proof, gate)`; `proofs/dafny` proves the same functions and `proofs/tests` checks the Python against Dafny's compiled output on a full grid.
- **D4. The checker fails closed and never writes the checkout.** It copies `proofs/` to a temporary folder, runs TLC with `-noGenerateSpecTE` and a metadir of its own, and Dafny in the copy. Each seeded bug counts only when its twin cfg (constants equal but `BUG`) passes.
- **D5. Statements need the owner.** The digest of the statement files (TLA+ modules and cfgs, Dafny specs, PROPERTIES.md) changed against the base must be accepted under `## Spec review` in the PR (`Accepted: <digest>`); until then the verdict is at best `unreviewed`. Agents never write that line.
- **D6. No mechanical tie from TLA+ to the code.** The TLA+ models are written from the code and cite it; PROPERTIES.md says so. The Dafny functions are tied by the agreement tests.

## Risks

- The podman gate image has no Java or Dafny, so today a prover proves only through the host sandbox, which is not isolated: such a run still stops at the human gate.
- P-mbx-1, P-mbx-2 and P-run-1 as the owner stated them are false of the code (retry reorders, dead-lettering is by design, `cancelled` and revival); their counterexamples are in PROPERTIES.md with proposed restatements, unreviewed.
