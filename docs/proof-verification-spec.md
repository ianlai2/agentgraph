# Proof verification

How agentgraph decides that a run's work is done: by machine-checked proofs, not by a model's verdict. It
replaces the verification agent (a different-vendor model giving the final PASS/FAIL, the vendor gate).
Isolation, containment, budgets, the human gate and mutant-proven tests stay as they are.

The template repository (agentic-starter) is to carry this document in full; when this was written it had
no copy, so this one states the rules the owner gave, and `graph/scripts/check_proofs.py` implements
them. When the template's copy lands, it replaces this one.

## Where proofs live

- `proofs/tla/`: TLA+ models of protocols and state machines, checked by TLC. Each model `M.tla` has cfgs
  `M.<name>.cfg`, each with explicit bounds (its constants) and a `\* bound: <N>` line: the most distinct
  states TLC may find. A seeded-bug cfg also has `\* expect: <property>`.
- `proofs/dafny/`: core logic, checked by `dafny verify`. Statements are lemmas in an `abstract module` in
  a `*_spec.dfy` file; proofs are the same lemmas with bodies in a `module ... refines ...` in a
  `*_proof.dfy` file. A spec's functions are the model of the code; `proofs/tests` checks the code agrees
  with them on generated cases.
- Lean 4 only if needed (none today).
- `proofs/PROPERTIES.md` maps every P-id to its statement, its checks and its code, and back.

## The pass rule, checked by script

`check_proofs [--root DIR] [--json]` (graph/scripts/check_proofs.py; the code is
`agentgraph.runners.proofs`, which the prover node runs too) gives one verdict:

- every checker exits 0: TLC reports no error and leaves no state on its queue; Dafny verifies at least one
  thing with no error;
- TLC finding more distinct states than the cfg's bound (its state limit) or running out of time is a FAIL;
- no `sorry`, `admit` or `axiom` anywhere under `proofs/`; no Dafny `assume`, `{:axiom}` or
  `{:verify false}`; every abstract Dafny module is refined by a proof;
- no property missing from a cfg: every property a PROPERTIES.md row checks is in that cfg's INVARIANT or
  PROPERTY lines, and every property a cfg checks and every lemma a spec states has a row;
- each TLA+ property that holds has at least one seeded-bug cfg that TLC must reject, whose constants
  differ from a passing cfg of the same model only in `BUG` (a rejection by a model that also fails without
  the bug proves nothing);
- a change to any statement (a `.tla`, a `.cfg`, a `*_spec.dfy`, PROPERTIES.md) needs the owner's accept:
  an `Accepted: <digest>` line under `## Spec review` in the PR (the digest is the one `check_proofs`
  prints), or the digest given to the prover by its operator. A line in a PR body does not show who wrote
  it: the accept is the owner's only where only the owner can write it;
- tests and CI stay green.

Verdicts: `proved` (every check passes and the statements are accepted), `failed` (a check failed, a
checker did not run, or a property is false), `unreviewed` (the checks pass but a statement is a proposal
or not accepted). Only `proved` is done; `check_proofs` exits 0 only for it.

## The prover node

The verifier node is a prover. An agent may write proofs (the implementer, in its commit), and the prover's
agent may read and review them, but the run's verdict is the checkers': agentgraph runs its own checker,
read-only, on a fresh checkout of exactly the handed-off commit, through the test gate's sandbox (the
checkers read agent-written files, so the prover needs `--allow-full`, as the gate does). The verdict in
the run record and the `verdict` artifact the next agent reads are the checkers'; the agent's own word is
kept after it as its review and decides nothing.

A run with a prover ends `done` only on `proved` plus a test gate that passed isolated
(`decide.final_end`, proved in `proofs/dafny/RunEnd_spec.dfy`). A gate not isolated waits for the human
gate as before; no gate ends `ungated`; anything but `proved` refuses the final. The vendor of any agent's
model is recorded and decides nothing (`--allow-same-vendor` is only recorded).

Fail closed: a prover given no checkers (TLA+ tools and Dafny), a checker that cannot run, a timeout or
output that is not the checker's report all give `failed`. The checkers run through the gate's sandbox;
the pinned podman gate's image has no Java or Dafny, so today a prover proves only through the host
sandbox, which is not isolated, so such a run waits for the human gate.

## CI

The `proofs` job runs `check_proofs` with `tla2tools.jar` pinned by its sha256 and Dafny pinned by version
and the sha256 of its release archive, and runs `proofs/tests` (the Python agrees with the Dafny functions)
first. It is red while a property the owner stated is false.
