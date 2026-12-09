"""Prove the core tests catch regressions (design D7).

Each named mutant is a small source patch that breaks one behaviour. For each, this script makes a
fresh copy of graph/, applies the patch there (never to the real tree), and runs the test that is
supposed to catch it. A mutant must be *killed*: its test must fail.

- Every patch target must occur exactly once in its file; otherwise the mutant is reported as
  `missing` (the code moved and the mutant needs updating), separately from a surviving mutant.
- The unmutated copy must pass every target test first (`baseline`), so a failure means the mutant.

Usage: python scripts/prove_tests.py [--only NAME ...] [--jobs N]
Exit code: 0 only if every mutant is killed and none is missing.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[1]
ORC = "agentgraph/core/orchestrator.py"
CTL = "agentgraph/core/control.py"
TYPES = "agentgraph/core/types.py"


@dataclass
class Mutant:
    name: str
    test: str  # pytest node id, relative to graph/
    edits: list[tuple[str, str, str]] = field(default_factory=list)  # (file, target, replacement)


MUTANTS = [
    Mutant(
        "edges-not-checked",
        "tests/core/test_edges.py::test_message_to_non_neighbour_is_rejected",
        [(ORC, 'if s["to"] not in node.can_message:', "if False:")],
    ),
    Mutant(
        "anyone-may-finish",
        "tests/core/test_edges.py::test_non_finisher_cannot_finish",
        [(ORC, 'if action.get("final") and not node.can_finish:', "if False:")],
    ),
    Mutant(
        "no-heartbeat",
        "tests/core/test_leases.py::test_long_run_keeps_its_lease_and_runs_once",
        [(ORC, "every = self.limits.lease_seconds / 3", "every = self.limits.lease_seconds * 100")],
    ),
    Mutant(
        "expired-lease-never-reclaimed",
        "tests/core/test_leases.py::test_crashed_workers_messages_are_retried",
        [
            (
                ORC,
                "\" (m.status='queued' OR (m.status='leased' AND m.lease_until<?))\"",
                "\" (m.status='queued' AND m.lease_until<?)\"",
            ),
        ],
    ),
    Mutant(
        "no-fencing",
        "tests/core/test_leases.py::test_stale_worker_cannot_complete_reclaimed_work",
        [(ORC, "if done.rowcount != 1:", "if False:")],
    ),
    Mutant(
        "lost-lease-not-noticed",
        "tests/core/test_leases.py::test_lost_lease_cancels_the_runner",
        [(ORC, "if renewed < len(fence):", "if False:")],
    ),
    Mutant(
        "no-backoff",
        "tests/core/test_retry.py::test_retry_waits_with_exponential_backoff",
        [(ORC, "delay = min(self.limits.lease_seconds, self.limits.retry_base * 2 ** (token - 1))", "delay = 0")],
    ),
    Mutant(
        "never-dead-letter",
        "tests/core/test_retry.py::test_retries_exhausted_dead_letters",
        [(ORC, "if token >= self.limits.max_attempts:", "if token >= self.limits.max_attempts + 100:")],
    ),
    Mutant(
        "ignore-call-budget",
        "tests/core/test_budgets.py::test_call_budget",
        [(ORC, 'if run["calls"] >= self.limits.max_calls:', "if False:")],
    ),
    Mutant(
        "ignore-hop-budget",
        "tests/core/test_budgets.py::test_hop_budget",
        [(ORC, "if hops > self.limits.max_hops:", "if False:")],
    ),
    Mutant(
        "ignore-token-budget",
        "tests/core/test_budgets.py::test_token_budget",
        [(ORC, 'if lim.max_tokens is not None and run["tokens"] >= lim.max_tokens:', "if False:")],
    ),
    Mutant(
        "ignore-gpu-budget",
        "tests/core/test_budgets.py::test_gpu_hours_budget",
        [(ORC, 'if lim.max_gpu_hours is not None and run["gpu_hours"] >= lim.max_gpu_hours:', "if False:")],
    ),
    Mutant(
        "no-stall-detection",
        "tests/core/test_stall.py::test_run_stalls_after_dead_lettering",
        [(ORC, 'if not live and now - run["updated"] > self.limits.stall_seconds:', "if False:")],
    ),
    Mutant(
        "human-wait-counts-as-stall",
        "tests/core/test_stall.py::test_waiting_on_the_human_is_not_a_stall",
        [
            (
                ORC,
                "\"SELECT COUNT(*) c FROM messages WHERE run_id=? AND status IN ('queued','leased')\", (run[\"id\"],)",
                "\"SELECT COUNT(*) c FROM messages WHERE run_id=? AND status IN ('queued','leased') AND recipient!='human'\", (run[\"id\"],)",
            )
        ],
    ),
    Mutant(
        "duplicate-questions-allowed",
        "tests/core/test_idempotency.py::test_duplicate_question_suppressed",
        [(ORC, 's["to"] == HUMAN\n', 'False and s["to"] == HUMAN\n')],
    ),
    Mutant(
        "pause-ignored",
        "tests/core/test_control.py::test_pause_holds_work_until_resume",
        [(ORC, "r.status='running' AND", "r.status IN ('running','paused') AND")],
    ),
    Mutant(
        "stalled-run-not-revived",
        "tests/core/test_control.py::test_instruction_revives_a_stalled_run",
        [(CTL, 'if st["status"] == "stalled":', "if False:")],
    ),
    Mutant(
        "answer-leaves-question-open",
        "tests/core/test_control.py::test_answer_clears_the_question",
        [(CTL, "if sender == HUMAN:", "if False:")],
    ),
    Mutant(
        "cancel-does-not-discard",
        "tests/core/test_cancel.py::test_action_after_cancel_is_discarded",
        [(ORC, 'return "cancelled", woken, st["hops"]', "pass")],
    ),
    Mutant(
        "invalid-output-misclassified",
        "tests/core/test_run_records.py::test_invalid_output_is_classified_and_retried",
        [
            (
                TYPES,
                'class InvalidAction(RunnerFailure):\n    outcome = "invalid_action"',
                'class InvalidAction(RunnerFailure):\n    outcome = "runner_error"',
            )
        ],
    ),
    Mutant(
        "records-in-mailbox",
        "tests/core/test_run_records.py::test_records_outlive_the_mailbox",
        [
            (
                ORC,
                'runs_db = runs_db or os.path.join(os.path.dirname(os.path.abspath(db_path)), "runs.db")',
                "runs_db = db_path",
            )
        ],
    ),
    Mutant(
        "no-vendor-gate",
        "tests/core/test_vendor_gate.py::test_same_vendor_verifier_refused",
        [(ORC, "if vendor[v.name] is not None and vendor[v.name] == vendor[i.name]:", "if False:")],
    ),
    Mutant(
        "override-not-recorded",
        "tests/core/test_vendor_gate.py::test_override_allowed_and_recorded",
        [(ORC, "same_vendor_override=self.limits.allow_same_vendor,", "same_vendor_override=False,")],
    ),
    Mutant(
        "agents-answer-the-human",
        "tests/core/test_human_gate.py::test_question_to_human_is_never_claimed_by_an_agent",
        [
            (ORC, '" WHERE m.recipient=? AND', "\" WHERE (m.recipient=? OR m.recipient='human') AND"),
            (
                ORC,
                '" WHERE recipient=? AND run_id=? AND"',
                "\" WHERE (recipient=? OR recipient='human') AND run_id=? AND\"",
            ),
        ],
    ),
]

IGNORE = shutil.ignore_patterns(".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "*.db", "*.db-*")


@dataclass
class Result:
    name: str
    status: str  # killed | survived | missing | error
    detail: str = ""


def _copy(src: Path) -> Path:
    work = Path(tempfile.mkdtemp(prefix="prove-")) / "graph"
    shutil.copytree(src, work, ignore=IGNORE)
    return work


def _pytest(work: Path, *tests: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(work), "PYTHONDONTWRITEBYTECODE": "1"}
    cmd = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "--timeout=60", *tests]
    return subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=600)


def _apply(work: Path, m: Mutant) -> str | None:
    """Apply a mutant's edits; return an error message if any target isn't there exactly once."""
    for rel, target, repl in m.edits:
        path = work / rel
        if not path.exists():
            return f"{rel} does not exist"
        text = path.read_text(encoding="utf-8")
        n = text.count(target)
        if n != 1:
            return f"target occurs {n} times in {rel}: {target!r}"
        path.write_text(text.replace(target, repl), encoding="utf-8")
    return None


def run_mutant(src: Path, m: Mutant) -> Result:
    work = _copy(src)
    try:
        missing = _apply(work, m)
        if missing:
            return Result(m.name, "missing", missing)
        proc = _pytest(work, m.test)
        if proc.returncode == 0:
            return Result(m.name, "survived", f"{m.test} still passes")
        if proc.returncode in (1,):
            return Result(m.name, "killed", m.test)
        return Result(m.name, "error", f"pytest exit {proc.returncode}: {proc.stdout[-400:]}{proc.stderr[-400:]}")
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def baseline(src: Path, mutants: list[Mutant]) -> Result:
    work = _copy(src)
    try:
        probe = subprocess.run(
            [sys.executable, "-c", "import agentgraph; print(agentgraph.__file__)"],
            cwd=work,
            env={**os.environ, "PYTHONPATH": str(work)},
            capture_output=True,
            text=True,
        )
        if not probe.stdout.strip().startswith(str(work)):
            return Result("baseline", "error", f"copy does not import its own agentgraph: {probe.stdout}{probe.stderr}")
        proc = _pytest(work, *sorted({m.test for m in mutants}))
        if proc.returncode != 0:
            return Result("baseline", "error", f"unmutated tests fail:\n{proc.stdout[-1500:]}")
        return Result("baseline", "ok")
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def prove(mutants: list[Mutant], src: Path = GRAPH, jobs: int = 4) -> tuple[int, list[Result]]:
    base = baseline(src, mutants)
    if base.status != "ok":
        return 2, [base]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(lambda m: run_mutant(src, m), mutants))
    bad = [r for r in results if r.status != "killed"]
    return (1 if bad else 0), results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", help="run only these mutant names")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args(argv)
    chosen = [m for m in MUTANTS if not args.only or m.name in args.only]
    code, results = prove(chosen, GRAPH, args.jobs)
    for r in results:
        print(f"{r.status:9} {r.name:32} {r.detail}")
    counts = {s: sum(r.status == s for r in results) for s in ("killed", "survived", "missing", "error")}
    print(" ".join(f"{k}={v}" for k, v in counts.items()), f"of {len(chosen)} mutants")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
