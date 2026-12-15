# Proof verification: the specification

This replaces the "verification agent". Until now a model from a different vendor read a
pull request and gave the final PASS or FAIL at its head SHA, beside a 34-item checklist in
the PR body. From now on, what makes a change done is a set of machine-checked proofs, a
script that judges them, and a human who reviews what the proofs state. The tests, CI, the
mutant rules and the human gate stay as they are. A different vendor's review may still
run, but it is advisory and decides nothing.

The rest of this document is the rule. `scripts/check_proofs.py` implements it, and
`tests/test_check_proofs.py` holds one test per rule, each with a mutant in
`tests/mutants.toml` that must fail it.

## 1. What gets proved, and with which tool

| Kind of claim | Tool | Where | Checked by |
|---|---|---|---|
| Protocols, state machines, agents talking to each other | TLA+ | `proofs/tla/*.tla`, each with a `.cfg` beside it | TLC (`tla2tools.jar`) |
| Core logic that ships (decision functions, parsers, merges) | Dafny | `proofs/dafny/*.dfy` | `dafny verify` |
| Mathematics and statistics claims | Lean 4 with Mathlib | `proofs/lean/`, a Lake project | `lake build` |

A claim is stated as a theorem (Lean), a lemma with `requires`/`ensures` (Dafny), or an
invariant or temporal property named in a `.cfg` (TLA+). A sentence in a README, a
docstring or a PR body is not a claim until it is one of these.

A proof is about a model of the code, not the code itself, unless the code is the proved
artifact (Dafny compiled or translated into the product). Each property whose model is not
the shipped code also has a test that the code follows the model (for example
`tests/test_proof_models.py::test_adopt_sh_follows_the_dafny_decision`). PROPERTIES.md
names that test.

## 2. `proofs/PROPERTIES.md`

Every property has one row:

```
| Id | Reads | File | Tool | Covers | Follows |
|---|---|---|---|---|---|
| P-exp-1 | The evidence mean and sd over 5 or more distinct seeds are the defined statistics | proofs/lean/Proofs/EvidenceStats.lean | lean | kits/ml/ml_checks/verify.py::_summary | tests/test_proof_models.py::test_the_evidence_summary_is_the_defined_statistics |
```

- `Id` is `P-<area>-<n>`: area is lower-case letters, `n` a positive integer. An id is
  never reused for a different statement.
- `Reads` is one line of plain English that says what the property means. A reviewer
  reads this line next to the formal statement.
- `File` is the file holding the statement; `Tool` is `tla`, `dafny` or `lean`.
- `Covers` names the code the property is about, as `path` or `path::name`. The path must
  exist.
- `Follows` names the test that checks the code follows the model, or `—` when the proved
  file is the code itself.

In the file, the statement carries the id on the line before it, as a comment:
`-- P-exp-1` (Lean), `// P-tpl-1` (Dafny), `\* P-xyz-1` (TLA+). The property's statement is
the declaration that comment introduces: a Lean `theorem`/`lemma`, a Dafny `lemma`,
`method` or `function` with its `requires`/`ensures`, or a TLA+ operator that a `.cfg` names
under `INVARIANT` or `PROPERTY`.

## 3. The pass rule

The rule is checked by a script, never by an agent. A change passes only when all six
hold.

1. **Every checker with files exits 0.** If `proofs/lean` exists, `lake build` exits 0.
   If any `proofs/dafny/*.dfy` exists, `dafny verify` on all of them exits 0. If any
   `proofs/tla/*.tla` has a `.cfg`, TLC on each pair ends with "Model checking completed.
   No error has been found." and exits 0. A checker that is needed and not installed is a
   failure ("missing tool"), never a pass.
2. **No escape hatch.** Comments and string literals are ignored, and the scan reads
   every proof file:
   - Lean: no `sorry`, no `admit`, no `axiom` declaration unless its name is listed in
     `proofs/axioms-allowlist.txt` (a reviewed file; changing it is a statement change,
     see rule 5), no `native_decide`, and no build message "declaration uses 'sorry'".
   - Dafny: no `assume` statement, no `{:axiom}`, no `{:verify false}`, no
     `{:extern}`, and no body-less `lemma`, `method` or `function`.
   - TLA+: every property PROPERTIES.md lists for a `.tla` file is named under `INVARIANT`
     or `PROPERTY` in that file's `.cfg`. A property defined but not checked is an escape
     hatch.
3. **TLC must finish.** TLC stopping at a state or depth limit, running out of memory,
   or being stopped at the time limit (`--tlc-timeout`, 600 s by default) is a FAIL, not a
   pass: an unfinished search proves nothing about the states it didn't reach.
4. **PROPERTIES.md and the files map both ways.** Every row names an existing file of
   its tool, a declaration with that id on the line before it, and code that exists.
   Every `P-…` id comment in a proof file has a row. Every file under `proofs/lean/Proofs`,
   `proofs/dafny` and `proofs/tla` (bug specs aside) holds at least one property. An id
   appears in at most one row and at most one file.
5. **Statements are reviewed by the owner.** When a change adds, removes or alters a
   property's statement (a theorem statement up to `:=`, a Dafny signature with its
   `requires`/`ensures`, a TLA+ invariant or property operator, a `.cfg`, a Lean `def` a
   statement uses), PROPERTIES.md or the axiom allowlist, the PR body's
   `## Spec review` section needs the owner's accept for each changed id, bound to the
   statement's fingerprint (`check_proofs --base <base> --json` prints them):
   `- Accepted: P-exp-1 3f2a9c1e, P-exp-2 9b0d44a7`. A statement changed after it was
   accepted has a new fingerprint and needs a new accept. Proof bodies need no review:
   a new proof of the same statement changes no fingerprint.
6. **Tests and CI stay green.** The proofs are added to the existing gates, not put in
   their place: the whole test suite, the mutant harness and every CI job still have to
   pass.

### Seeded bugs (TLA+)

Each TLA+ invariant gets at least one seeded-bug spec that TLC must reject. A bug spec
lives in `proofs/tla/bugs/` as `<Spec>_<Invariant>_<k>.tla` with its `.cfg`. Its first line
is the comment `\* bug for: <Spec>.<Invariant>`. It changes the model in one place and
checks the same invariant. `check_proofs` runs TLC on it and requires TLC to report that
invariant violated. A bug spec TLC accepts, or rejects for another reason (a parse error,
a deadlock, a different invariant), fails the run. This shows the invariant can fail at
all. An invariant that no change to the model can break proves nothing.

## 4. Verdicts

`check_proofs` prints one verdict, and exits 0 only on the first:

- **proved**: rules 1 to 4 hold, and rule 5 holds when a base is given.
- **failed**: a checker failed, a checker is missing, an escape hatch was found, TLC did
  not finish, a seeded bug was accepted, or the map is broken. The output names each
  problem.
- **unreviewed**: everything checks, but a statement changed since the base and the
  owner's accept for its fingerprint is not in the PR body.

Only **proved** counts as done. An agent never writes "done", "verified" or "correct"
about a change whose verdict is not proved, and never writes the owner's accept line
itself.

## 5. In the PR

The PR template has two sections in place of the Review fields and the checklist:

```
## Proof verdict

- Verdict: proved | failed | unreviewed
- Checker versions: lean <v>, mathlib <rev>, dafny <v>, tla2tools <v> (or "none: no proofs")
- Head SHA: <40 hex digits>

## Spec review

- Statements changed: <ids, or "none">
- Accepted: <id fingerprint, …> (written by the owner only)
```

`scripts/governance.py --pr-body` checks that both sections are present and well formed:
a verdict word alone, each checker named with a version, the head SHA alone and equal to
the PR's head, and the changed statements listed. The verdict is split between two
workflows, so that editing the body re-checks the part that reads the body:

- CI's `proofs` job runs `check_proofs` at the head (rules 1 to 4 and the seeded bugs,
  with the real checkers) and fails unless they hold.
- The PR-body workflow, which reruns on every edit of the body, runs `check_proofs
  --review-only --base <base> --pr-body <body>` (rule 5: no checker, only the
  fingerprints) and fails while a changed statement has no accept.

The verdict is proved only when both pass. A "Ready to merge: yes" also needs the
`proofs` job green at the head, with every other CI job and step green on attempt 1, as
before.

An advisory review from another vendor may be recorded under `## Advisory review`. Its
verdict is not read.

## 6. Global Claude Code behaviour

`global/` packages the rule for every repository on a machine:

- `global/CLAUDE.md.section` is appended to `~/.claude/CLAUDE.md` between
  `<!-- proof-verification:start -->` and `<!-- proof-verification:end -->`. It says to
  state correctness claims as theorems or invariants, prove them, never weaken a
  statement to make a proof pass, treat work as not done until the checker passes with no
  escape hatches, and ask the human to review the statements.
- `global/skills/prove/SKILL.md` is the workflow: state, map, prove, check, ask for
  review.
- `global/hooks/proof-gate.sh` is a Stop hook. In a repository with `proofs/`, a
  lakefile, a `*.tla` with its `.cfg`, or a `*.dfy`, it runs its own installed copy of
  `scripts/check_proofs.py` (never the repository's, which the agent could edit): the full
  check where `proofs/PROPERTIES.md` exists, and `--any-layout` elsewhere (every checker on
  what it finds, and the scan; that passes as "checked", never proved). Unless the checker
  passes it exits 2 with the checker's last lines. It lets a repository with no proofs pass,
  and it reports a missing tool as a failure rather than passing it: the first stop is
  blocked; when Claude stops again straight after and a missing tool is the only problem, it
  lets the turn end and tells the user nothing was checked. Rule 5 is the PR's, not the hook's.
- `global/install.sh` installs these idempotently, backs up each file it changes, merges
  the hook into `~/.claude/settings.json` with `jq` without dropping existing hooks, and
  takes `--uninstall`. It is tested only against a temporary `HOME`
  (`tests/test_global.py`). `global/README.md` has the install steps and the limits.

## 7. CI

The `proofs` job installs pinned tools, each checked by its SHA-256, and runs
`scripts/check_proofs.py`: elan and the Lean toolchain named in
`proofs/lean/lean-toolchain`, with Mathlib's build cache fetched by `lake exe cache get`,
Dafny, and `tla2tools.jar`. A hash mismatch fails the job before anything runs.

## 8. What this does not show

- A proof covers the model it states. Whether the code follows the model is a test (the
  `Follows` column), which checks the cases it runs and no others.
- Lean proves the exact sign-flip path (up to 16 seeds). The Monte Carlo path beyond 16 is
  not covered by P-exp-2.
- Floating point: the Lean statements are over the real numbers. The code computes in
  IEEE doubles, and the follow tests compare within a tolerance.
- The accept line in a PR body is text: anyone with write access to the PR, an agent
  included, can type it. The rule that only the owner writes it is an instruction, and
  binding it to fingerprints stops an old accept from covering a new statement. CI
  cannot tell who typed it.
- TLC checks the finite model its `.cfg` sets up. A property proved for 3 agents is not
  proved for 4.
