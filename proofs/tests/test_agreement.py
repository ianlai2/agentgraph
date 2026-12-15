"""The Python the orchestrator calls agrees with the Dafny functions proofs/dafny proves things of.

proofs/tests/Agreement.dfy prints, through Dafny's Python target, the answers of Budget.MayStart and
HopLands and of RunEnd.FinalEnd over a generated grid; this compares each line with
agentgraph.core.decide, the module the orchestrator imports (not a copy), and runs decide.claim_call, the
budget test made one SQL statement, on the same grid. Run by CI's `proofs` job, which has Dafny (DAFNY);
with no Dafny it fails: it never skips.
"""

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "graph"))

from agentgraph.core import decide  # noqa: E402

INTS = [0, 1, 2]
LIMITS = [None, 1, 2]
GATES = {
    "isolated": decide.GATE_ISOLATED_PASS,
    "not_isolated": decide.GATE_NOT_ISOLATED,
    "dogfood": decide.GATE_DOGFOOD,
    "none": "inconclusive",
    "fail": "fail",
}


@pytest.fixture(scope="module")
def dafny_lines(tmp_path_factory) -> list[list[str]]:
    dafny = os.environ.get("DAFNY")
    assert dafny, "DAFNY names no Dafny: the agreement cannot be checked (it never skips)"
    work = tmp_path_factory.mktemp("agreement")  # Dafny writes beside its input: never in the checkout
    shutil.copytree(ROOT / "proofs" / "dafny", work / "dafny")
    (work / "tests").mkdir()
    shutil.copy(ROOT / "proofs" / "tests" / "Agreement.dfy", work / "tests" / "Agreement.dfy")
    res = subprocess.run(
        [dafny, "run", "--target:py", "--no-verify", "Agreement.dfy"],
        cwd=work / "tests",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
    return [line.split() for line in res.stdout.splitlines() if line.split()[:1] in (["budget"], ["hops"], ["end"])]


def test_the_grid_is_whole(dafny_lines):
    kinds = [x[0] for x in dafny_lines]
    assert (kinds.count("budget"), kinds.count("hops"), kinds.count("end")) == (3**8, 25, 15)


def test_budget_refusal_is_may_start(dafny_lines):
    for x in (x for x in dafny_lines if x[0] == "budget"):
        i = [int(v) for v in x[1:9]]
        got = decide.budget_refusal(
            INTS[i[0]], INTS[i[1]], INTS[i[2]], LIMITS[i[3]], float(INTS[i[4]]), LIMITS[i[5]], float(INTS[i[6]]), LIMITS[i[7]]
        )
        assert (got or "start") == x[9], x


def test_claim_call_counts_exactly_when_may_start_says_start(dafny_lines):
    """The wall clock is the caller's, so the rows with no wall limit are the ones claim_call answers."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("CREATE TABLE runs(id TEXT PRIMARY KEY, calls INT, tokens INT, gpu_hours REAL)")
    for x in (x for x in dafny_lines if x[0] == "budget" and x[8] == "0"):
        i = [int(v) for v in x[1:8]]
        db.execute("DELETE FROM runs")
        db.execute("INSERT INTO runs VALUES('r',?,?,?)", (INTS[i[0]], INTS[i[2]], float(INTS[i[4]])))
        counted = decide.claim_call(db, "r", INTS[i[1]], LIMITS[i[3]], LIMITS[i[5]])
        assert counted == (x[9] == "start"), x
        calls = db.execute("SELECT calls FROM runs").fetchone()[0]
        assert calls == INTS[i[0]] + counted, x


def test_hop_lands_is_hop_lands(dafny_lines):
    for x in (x for x in dafny_lines if x[0] == "hops"):
        assert ("lands" if decide.hop_lands(int(x[1]), int(x[2])) else "refused") == x[3], x


def test_final_end_is_final_end(dafny_lines):
    for x in (x for x in dafny_lines if x[0] == "end"):
        assert decide.final_end(x[1], GATES[x[2]]) == x[3], x
