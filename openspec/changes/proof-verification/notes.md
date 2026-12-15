# Notes

## Corrections log

| Id | Date | Where | Class | Fix |
|---|---|---|---|---|
| P1 | 2026-12-15 | Task 1.1, the first seeded bugs | [vacuous-seed] (new) | Seeds were checked against properties that already failed unseeded, so their rejection proved nothing. A seed now counts only while its spec, the same cfg but `BUG`, holds the invariant; the checker enforces it (`a-seed-may-differ-in-more-than-bug`, `a-property-needs-no-seed`). |
| P2 | 2026-12-15 | Task 3.3, the recheck test | [closed-list] | `records.append` refused the new outcome `handoff_moved`, so the test failed for the wrong reason; the outcome is on the list. |
| P3 | 2026-12-15 | Task 2.1, TLC with `-continue` | [trusted-summary] (new) | With `-continue`, TLC prints "No error has been found" and exits 0 after reporting a violation; a check on the summary line alone would pass a false property. The checker fails any run that names a violated property (`a-violation-tlc-searched-past-counts-as-no-error`). |
| P4 | 2026-12-15 | Task 1.4, the spec | [unverified-template] | The first draft said the template had no copy of the spec and wrote the rules from the task; the template's copy had landed. It is now copied word for word, the checker conforms to it, and design.md names each deviation. |

## 2026-12-15, the change (one session)

- Done: tasks 1 to 4. TLC and Dafny were run in this session's container, pinned by hash (the CI job's pins).
- Watch out: P-mbx-1, P-mbx-2 and P-run-1 fail as stated (PROPERTIES.md has the counterexamples); P-comms-1 has no code to cover; every statement is new, so each needs the owner's accept of its fingerprint; the `proofs` CI job is red until all of these are settled.
- No cross-vendor review was run, at the owner's instruction.
