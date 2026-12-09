# Tasks

Test paths are relative to `graph/`. Every test is written first and seen failing on a broken
variant. CI stays green after each task.

## 1. State machine

- [x] 1.1 Add Hypothesis as a dev dependency (runtime stays stdlib-only). Test: `tests/test_guardrails.py` still passes (no runtime import), and `uv sync --locked` works in the vendored job.
- [x] 1.2 `tests/core/test_mailbox_invariants.py`: a `RuleBasedStateMachine` over `Control`, `_claim`, `_apply` and `_fail_batch` with a fake clock, checking the invariants in the spec delta after every step. Derandomized. Test: the machine itself; it passes on the current code.
- [x] 1.3 A named mutant per invariant in `scripts/prove_tests.py`, each killed by the machine. Test: `scripts/prove_tests.py --only <names>`.

## 2. Verification

- [ ] 2.1 `scripts/check.sh` green, `openspec validate --all --strict`, repo tests. Evidence: `evidence/2.1-checks.txt`.
- [ ] 2.2 Retro with metrics. Evidence: `evidence/2.2-retro.md`. Archive the change as the last commit; the PR stays a draft.
