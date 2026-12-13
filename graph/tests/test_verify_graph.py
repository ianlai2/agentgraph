"""7.3: scripts/verify_graph.py writes evidence JSON and never answers the graph's questions."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[1]


def verify(tmp_path: Path, *args: str) -> tuple[int, dict, str]:
    out = tmp_path / "evidence.json"
    env = {k: v for k, v in os.environ.items() if k != "AGENTGRAPH_ALLOW_SAME_VENDOR"}
    p = subprocess.run(
        [sys.executable, str(GRAPH / "scripts" / "verify_graph.py"), "--out", str(out), *args],
        capture_output=True, text=True, timeout=120, cwd=tmp_path, env=env,
    )  # fmt: skip
    return p.returncode, json.loads(out.read_text(encoding="utf-8")), p.stdout + p.stderr


def test_scripted_run_writes_the_evidence_fields(tmp_path):
    fake_tests = f'"{sys.executable}" -c "print(\'== 3 passed, 1 skipped in 0.1s ==\')"'
    code, ev, out = verify(tmp_path, "--tests", fake_tests)
    assert code == 1, out  # the scripted graph has no verifier, so its run ends ungated, never done (row 1.2)
    assert ev["schema"] == 1 and ev["mode"] == "scripted"
    assert ev["git_sha"] is None or len(ev["git_sha"]) == 40
    assert {c["cli"] for c in ev["clis"]} == {"claude-cli", "codex-cli", "gemini-cli", "opencode-cli"}
    assert all({"exe", "version", "pinned", "matches_pin"} <= c.keys() for c in ev["clis"])
    run = ev["run"]
    assert run["outcome"] == "ungated" and run["calls"] >= 4 and run["asks"] == []
    assert run["trace"][0]["kind"] == "start" and any(e["kind"] == "ungated" for e in run["trace"])
    assert len(run["records"]) == run["calls"]
    assert {r["outcome"] for r in run["records"]} <= {"ok", "timeout", "cancelled"}
    assert ev["tests"]["passed"] == 3 and ev["tests"]["failed"] == 0 and ev["tests"]["exit_code"] == 0
    assert [c["name"] for c in ev["checks"]] == [
        "run_done", "one_record_per_call", "nobody_answered_for_the_human", "tests_pass"
    ]  # fmt: skip
    assert [c["name"] for c in ev["checks"] if not c["ok"]] == ["run_done"]


def test_a_question_for_the_human_stops_the_drive_unanswered(tmp_path):
    code, ev, out = verify(tmp_path, "--goal", "Build a rate limiter [approve]", "--timeout", "20")
    run = ev["run"]
    assert run["seconds"] < 15, "the drive should stop as soon as the question arrives"
    assert code == 1
    assert run["outcome"] == "needs_human" and run["status"] == "running"
    assert [a["content"] for a in run["asks"]] == ["Reviewer approved `code`. Ship it?"]
    assert not any(e["agent"] == "human" for e in run["trace"]), "verify_graph must never answer for the human"
    assert "needs a human answer" in out


def test_failing_tests_fail_the_verification(tmp_path):
    code, ev, _ = verify(
        tmp_path, "--tests", f'"{sys.executable}" -c "import sys; print(\'2 passed, 1 failed\'); sys.exit(1)"'
    )
    assert code == 1 and ev["run"]["outcome"] == "ungated"
    assert ev["tests"]["failed"] == 1 and ev["tests"]["exit_code"] == 1
    assert [c["name"] for c in ev["checks"] if not c["ok"]] == ["run_done", "tests_pass"]


def test_the_mailbox_is_removed_unless_kept(tmp_path):
    _, _, out = verify(tmp_path)
    removed = Path(out.split("mailbox removed: ", 1)[1].split()[0])
    assert not removed.exists()
    code, _, out = verify(tmp_path, "--keep")
    kept = Path(out.split("mailbox kept: ", 1)[1].split()[0])
    assert kept.is_dir() and (kept / "agentgraph.db").exists()
    import shutil

    shutil.rmtree(kept)
