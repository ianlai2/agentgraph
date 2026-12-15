# Notes

## Corrections log

| Id | Date | Where | Class | Fix |
|---|---|---|---|---|
| P1 | 2026-12-15 | Task 1.1, the first seeded bugs | [vacuous-seed] (new) | Seeds were checked against properties that already failed unseeded, so their rejection proved nothing. Each seed now needs a twin cfg, equal but `BUG`, that passes; the checker enforces it (`a-seed-that-differs-in-more-than-bug`). |
| P2 | 2026-12-15 | Task 3.3, the recheck test | [closed-list] | `records.append` refused the new outcome `handoff_moved`, so the test failed for the wrong reason; the outcome is on the list. |

## 2026-12-15, the change (one session)

- Done: tasks 1 to 4. TLC and Dafny were run in this session's container, pinned by hash (the CI job's pins).
- Watch out: P-mbx-1, P-mbx-2 and P-run-1 fail as stated (PROPERTIES.md has the counterexamples); the proposed restatements are unreviewed; the statements' digest needs the owner's accept; the `proofs` CI job is red until both.
- No cross-vendor review was run, at the owner's instruction.
