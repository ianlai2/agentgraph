# containment-followup notes

## 2026-12-09 10:50 UTC
- Started from steering's re-review of `c2d1bbc` (PR #3 comment). Reconciled against `9f814f6`:
  - defect 1 is closed by 7.1, pinned by `test_the_gate_cannot_change_what_the_agent_reviews`;
  - risk 4 is closed by 7.3;
  - risk 12 is closed by 7.2.
- Order: policy, then scope at build, `.git`, verifier inputs, jobs and handoffs.
- **D-away-19:** `gate` `None` is recorded as `none` and allowed (design D5). This is the option steering named that doesn't force `--allow-full` on every verifier graph.

## Corrections

| # | What went wrong | Class | Fix | Higher-layer check |
|---|---|---|---|---|
