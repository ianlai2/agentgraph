# Notes

## Corrections log

| Id | Date | Where | Class | Fix |
|---|---|---|---|---|
| P1 | 2026-12-15 | Task 1.1, the first seeded bugs | [vacuous-seed] (new) | Seeds were checked against properties that already failed unseeded, so their rejection proved nothing. A seed now counts only while its spec, the same cfg but `BUG`, holds the invariant; the checker enforces it (`a-seed-may-differ-in-more-than-bug`, `a-property-needs-no-seed`). |
| P2 | 2026-12-15 | Task 3.3, the recheck test | [closed-list] | `records.append` refused the new outcome `handoff_moved`, so the test failed for the wrong reason; the outcome is on the list. |
| P3 | 2026-12-15 | Task 2.1, TLC with `-continue` | [trusted-summary] (new) | With `-continue`, TLC prints "No error has been found" and exits 0 after reporting a violation; a check on the summary line alone would pass a false property. The checker fails any run that names a violated property (`a-violation-tlc-searched-past-counts-as-no-error`). |
| P4 | 2026-12-15 | Task 1.4, the spec | [unverified-template] | The first draft said the template had no copy of the spec and wrote the rules from the task; the template's copy had landed. It is now copied word for word, the checker conforms to it, and design.md names each deviation. |
| P5 | 2026-12-15 | Task 4.1, the merged stack under the judges | [closed-list] | The judges' list of file classes had no `proofs/`; the existing check over every tracked file caught it before any push (`tests/repo/test_pr_body.py::test_every_tracked_file_is_classified`), which is the higher-layer check for this class, so none is added. `proofs/` is now a judging input. |
| P6 | 2026-12-15 | Task 4.1, the judges' mutants | [merged-history] (new) | The mutant `row5-claims-read-a-stack-commit` planted d52188d as a commit outside the branch; merging the stack made it an ancestor and the mutant survived. It now plants PR 10's head, which this branch does not merge. |
| P7 | 2026-12-15 | Task 4.1, the CI pin | [rolling-pin] (new) | The `proofs` job pinned the `v1.8.0` tla2tools.jar by hash, but that asset is rebuilt nightly (its manifest named a build of the same day), so the job would fail on the next build. It pins the fixed v1.7.4 release; the checker runs that TLC (one worker, the trace-spec flag only where it is known), each with a test and a mutant (`tlc-runs-two-workers`, `an-old-tlc-refusing-the-flag-is-not-run`). |

## 2026-12-15, the change (one session)

- Done: tasks 1 to 4. TLC and Dafny were run in this session's container, pinned by hash (the CI job's pins).
- Watch out: P-mbx-1, P-mbx-2 and P-run-1 fail as stated (PROPERTIES.md has the counterexamples); P-comms-1 has no code to cover; every statement is new, so each needs the owner's accept of its fingerprint; the `proofs` CI job is red until all of these are settled.
- No cross-vendor review was run, at the owner's instruction.
