"""The orchestrator's decisions that proofs/dafny states and proves, as pure functions.

`budget_refusal` and `hop_lands` are `MayStart` and `HopLands` of proofs/dafny/Budget.dfy, `final_end` is
`FinalEnd` of proofs/dafny/RunEnd.dfy. The orchestrator calls these, not copies of them, and
proofs/tests/test_agreement.py compares them with the Dafny functions on a generated grid. P-bud-1 and
P-bud-4 are proved of `budget_refusal` and `hop_lands`; P-end-1, P-end-2 and P-end-3 of `final_end`.
`claim_call` is the same budget test made atomic in SQL, so two orchestrators sharing a mailbox never both
start the last call (P-bud-2, Budget.tla, seeded bug "twostep"); the agreement test runs it too.
"""

from __future__ import annotations

import sqlite3

# The prover's verdict: from running the checkers read-only on the handed-off commit, never the agent's.
PROVED = "proved"
FAILED = "failed"
UNREVIEWED = "unreviewed"
PROOF_VERDICTS = (PROVED, FAILED, UNREVIEWED)

# A test gate's labels, as the orchestrator gives them (gate isolation): only an isolated pass can end done.
GATE_ISOLATED_PASS = "pass (isolated)"
GATE_NOT_ISOLATED = "inconclusive (gate not isolated)"
GATE_DOGFOOD = "inconclusive (gate not isolated), accepted for dogfood"
# A verdict's gate when no test gate ran (`none` in records made before runner hardening).
NO_GATE_RAN = ("inconclusive", "none")

# How a run whose final is asked for ends (RunEndSpec.End).
DONE = "done"
AWAITING_END = "awaiting"
ACCEPTED_DOGFOOD = "accepted_dogfood"
UNGATED = "ungated"
REFUSED = "refused"


def budget_refusal(
    calls: int,
    max_calls: int,
    tokens: int,
    max_tokens: int | None,
    gpu: float,
    max_gpu: float | None,
    elapsed: float,
    max_seconds: float | None,
) -> str | None:
    """Why no call may start ("wall", "calls", "tokens" or "gpu", in that order), or None when one may.
    BudgetSpec.MayStart; a limit of None is unlimited."""
    if max_seconds is not None and not elapsed < max_seconds:
        return "wall"
    if not calls < max_calls:
        return "calls"
    if max_tokens is not None and not tokens < max_tokens:
        return "tokens"
    if max_gpu is not None and not gpu < max_gpu:
        return "gpu"
    return None


def hop_lands(hops_after: int, max_hops: int) -> bool:
    """Whether an action that leaves the run at `hops_after` hops may land. BudgetSpec.HopLands; `_apply` asks it
    before the commit, so none of an action past the limit lands (P-bud-3, proofs/tla/Budget.tla)."""
    return hops_after <= max_hops


def claim_call(
    db: sqlite3.Connection, run_id: str, max_calls: int, max_tokens: int | None, max_gpu: float | None
) -> bool:
    """Count one call against the run, only if `budget_refusal` (the wall clock aside, which is the caller's)
    would let it start, in one statement: the test and the increment cannot be split by another orchestrator
    on the mailbox. Returns whether the call was counted."""
    cur = db.execute(
        "UPDATE runs SET calls=calls+1 WHERE id=? AND calls<? "
        "AND (? IS NULL OR tokens<?) AND (? IS NULL OR gpu_hours<?)",
        (run_id, max_calls, max_tokens, max_tokens, max_gpu, max_gpu),
    )
    return cur.rowcount == 1


def _gate_kind(gate: object) -> str:
    if gate == GATE_ISOLATED_PASS:
        return "isolated"
    if gate in ("pass", GATE_NOT_ISOLATED):  # a plain pass in an older record counts as not isolated
        return "not_isolated"
    if gate == GATE_DOGFOOD:
        return "dogfood"
    if gate in NO_GATE_RAN:
        return "none"
    return "fail"  # a failed gate, NULL (never said whether one ran) or anything else blocks: fail closed


def final_end(proof: object, gate: object) -> str:
    """How a run whose final is asked for ends, given its prover's verdict for the current handoff and that
    verdict's test gate. RunEndSpec.FinalEnd: anything but `proved` refuses the final, a failed gate refuses
    it, and only an isolated pass ends done."""
    if proof != PROVED:
        return REFUSED
    return {
        "fail": REFUSED,
        "none": UNGATED,
        "isolated": DONE,
        "dogfood": ACCEPTED_DOGFOOD,
        "not_isolated": AWAITING_END,
    }[_gate_kind(gate)]
