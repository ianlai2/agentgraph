"""Run a graph once and write evidence JSON: the verify-graph skill's script (task 7.3).

    uv run python scripts/verify_graph.py --out evidence.json                    # scripted demo
    uv run python scripts/verify_graph.py --mode live --goal "..." --entry planner \
        --workdir /tmp/toy --timeout 900 --allow-same-vendor --out evidence.json     # real CLIs

Steps (the skill's Doctor, Launch, Drive, Evidence, Cleanup):
  doctor    git SHA and dirty state, Python, platform, each agent CLI's path and version vs its pin
  launch    a fresh mailbox in a temporary directory; the graph from --graph or --mode
  drive     wait until the run ends, a question reaches the human, or --timeout passes.
            Questions are never answered here: the run stops as `needs_human` with the question
            recorded, for a person to answer (graph ping) and re-drive.
  evidence  run row, event trace, run records, open questions, optional test summary (--tests)
  cleanup   stop the workers (killing runner process trees) and delete the temporary mailbox
            unless --keep

Exit status: 0 when the run is `done` and the --tests command (if any) passed, 1 otherwise.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GRAPH))

from agentgraph.cli import GRAPHS, load_graph  # noqa: E402
from agentgraph.core import HUMAN, Limits, Orchestrator, check_graph  # noqa: E402
from agentgraph.core.control import ACCEPTED  # noqa: E402
from agentgraph.core.orchestrator import (  # noqa: E402
    DOGFOOD_END,
    GATE_DOGFOOD,
    GATE_ISOLATED_PASS,
    GATE_NOT_ISOLATED,
)

GATE_PASSED = ("pass", GATE_ISOLATED_PASS, GATE_NOT_ISOLATED, GATE_DOGFOOD)  # the gate exited 0
from agentgraph.runners.cli_specs import SPECS  # noqa: E402
from agentgraph.runners.env import child_env  # noqa: E402

SCHEMA = 1
LIVE = ("running", "paused")


def git(*args: str) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=GRAPH, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def doctor() -> dict:
    clis = []
    for name, spec in SPECS.items():
        exe = shutil.which(spec.exe)
        version = None
        if exe:
            try:
                out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20, env=child_env())
                m = re.search(r"(\d+\.\d+\.\d+)", out.stdout + out.stderr)
                version = m.group(1) if m else None
            except (OSError, subprocess.TimeoutExpired):
                pass
        clis.append(
            {"cli": name, "exe": exe, "version": version, "pinned": spec.pin, "matches_pin": version == spec.pin}
        )
    status = git("status", "--porcelain")
    return {
        "git_sha": git("rev-parse", "HEAD"),
        "git_dirty": bool(status) if status is not None else None,
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
        "clis": clis,
    }


def run_tests(command: str) -> dict:
    t0 = time.monotonic()
    argv = command if os.name == "nt" else shlex.split(command)  # Windows parses its own command lines
    proc = subprocess.run(argv, cwd=GRAPH, capture_output=True, text=True, timeout=1800)
    lines = (proc.stdout + proc.stderr).strip().splitlines()
    summary = next(
        (ln for ln in reversed(lines) if re.search(r"\d+ (passed|failed|errors?)\b", ln)), lines[-1] if lines else ""
    )
    counts = {k: int(v) for v, k in re.findall(r"(\d+) (passed|failed|error|errors|skipped)", summary)}
    return {
        "command": command,
        "exit_code": proc.returncode,
        "passed": counts.get("passed", 0),
        "failed": counts.get("failed", 0) + counts.get("error", 0) + counts.get("errors", 0),
        "summary": summary.strip("= "),
        "seconds": round(time.monotonic() - t0, 1),
    }


async def drive(orc: Orchestrator, goal: str, entry: str, timeout: float) -> tuple[str, float]:
    orc.start()
    t0 = time.monotonic()
    try:
        run_id = orc.start_run(goal, entry)
        while time.monotonic() - t0 < timeout:
            status = orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
            if status not in LIVE:
                break
            asks = orc.store.db.execute(
                "SELECT COUNT(*) FROM messages WHERE run_id=? AND recipient=? AND status='queued'", (run_id, HUMAN)
            ).fetchone()[0]
            if asks:
                break
            await asyncio.sleep(0.2)
        return run_id, time.monotonic() - t0
    finally:
        await orc.stop()


def evidence(orc: Orchestrator, run_id: str, seconds: float, timed_out: bool) -> dict:
    db = orc.store.db
    row = dict(db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())
    asks = [
        dict(r)
        for r in db.execute(
            "SELECT id, sender, content FROM messages WHERE run_id=? AND recipient=? AND status='queued'",
            (run_id, HUMAN),
        )
    ]
    outcome = row["status"]
    if outcome in LIVE:
        outcome = "needs_human" if asks else ("timeout" if timed_out else outcome)
    trace = [
        dict(r) for r in db.execute("SELECT ts, agent, kind, detail FROM events WHERE run_id=? ORDER BY id", (run_id,))
    ]
    artifacts = {
        r["key"]: {"author": r["author"], "content": r["content"][:4000]}
        for r in db.execute("SELECT key, author, content FROM artifacts WHERE run_id=? ORDER BY updated", (run_id,))
    }
    records = [
        dict(r) for r in orc.records.db.execute("SELECT * FROM run_records WHERE run_id=? ORDER BY id", (run_id,))
    ]
    return {
        "id": run_id,
        "goal": row["goal"],
        "outcome": outcome,
        "status": row["status"],
        "result": row.get("result"),
        "hops": row["hops"],
        "calls": row["calls"],
        "tokens": row.get("tokens"),
        "gpu_hours": row.get("gpu_hours"),
        "seconds": round(seconds, 1),
        "asks": asks,
        "artifacts": artifacts,
        "trace": trace,
        "records": records,
    }


def checks(doc: dict) -> list[dict]:
    """Pass/fail facts a reviewer would otherwise check by hand. The exit status is all of them."""
    run = doc["run"]
    human_spoke = [e for e in run["trace"] if e["agent"] == HUMAN and e["kind"] == "steer"]
    dogfood = run["outcome"] == ACCEPTED and (run.get("result") or "").startswith(DOGFOOD_END)
    out = [
        # done; or, for agentgraph's own dogfood, accepted as such (never called a pass: the detail says so)
        ("run_done", run["outcome"] == "done" or dogfood, f"{run['outcome']}: {(run.get('result') or '')[:80]}"),
        (
            "one_record_per_call",
            len(run["records"]) == run["calls"],
            f"{len(run['records'])} records, {run['calls']} calls",
        ),
        ("nobody_answered_for_the_human", not human_spoke, f"{len(human_spoke)} human messages"),
        (
            "tests_pass",
            doc["tests"] is None or doc["tests"]["exit_code"] == 0,
            (doc["tests"] or {}).get("summary", "not run"),
        ),
    ]
    handoff = run["artifacts"].get("handoff")
    if handoff:  # a run that handed work off: the verifier looked at exactly that commit, and said so
        sha = json.loads(handoff["content"]).get("sha")
        judged = [r for r in run["records"] if r.get("verdict")]
        last = judged[-1] if judged else {}
        out.append(
            ("verifier_saw_the_handoff_sha", bool(sha) and last.get("sha") == sha, f"{sha} vs {last.get('sha')}")
        )
        out.append(("verdict_recorded", last.get("verdict") in ("pass", "fail"), str(last.get("verdict"))))
        if last.get("gate_result"):
            # a gate that is not isolated passed all the same: the verdict agrees with what it did, and the
            # detail keeps what it counts as
            gate = last.get("gate_result")
            agree = (last.get("verdict") == "pass" and gate in GATE_PASSED) or (
                last.get("verdict") == "fail" and gate == "fail"
            )
            out.append(
                (
                    "verdict_agrees_with_test_gate",
                    agree,
                    f"verdict {last.get('verdict')}, gate {last.get('gate_result')}",
                )
            )
    return [{"name": n, "ok": bool(ok), "detail": d} for n, ok, d in out]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=sorted(GRAPHS), default="scripted")
    ap.add_argument("--graph", help="module:callable (default: the demo graph for --mode)")
    ap.add_argument("--goal", default="Build a rate limiter")
    ap.add_argument("--entry", default="planner")
    ap.add_argument("--timeout", type=float, default=120.0, help="seconds before the run is abandoned")
    ap.add_argument("--workdir", help="agents' working directory (live runs; copy a project here first)")
    ap.add_argument("--tests", help="test command to run from graph/ and summarise, e.g. 'uv run pytest -q'")
    ap.add_argument("--allow-same-vendor", action="store_true")
    ap.add_argument(
        "--allow-full", action="store_true", help="permit agents that run agent-written code or have full permission"
    )
    ap.add_argument(
        "--allow-unprobed",
        action="store_true",
        help="run a CLI whose flags have no probe evidence (codex, gemini, opencode, an unprobed claude version), at any level",
    )
    ap.add_argument(
        "--dogfood", action="store_true", help="agentgraph's own dogfood (needs --allow-full): see `graph --help`"
    )
    ap.add_argument("--max-calls", type=int, default=40, help="call budget for the run (default 40)")
    ap.add_argument(
        "--stall-seconds",
        type=float,
        default=5.0,
        help="seconds a run may sit with no message queued or in flight before it ends stalled (default 5)",
    )
    ap.add_argument(
        "--retry-base",
        type=float,
        help="seconds before a failed call's first retry, doubling after (default: 0.01 scripted, else 2)",
    )
    ap.add_argument("--raw-dir", help="keep each CLI invocation's raw stdout (redacted) here, for fixtures")
    ap.add_argument("--keep", action="store_true", help="keep the temporary mailbox and print its path")
    ap.add_argument("--out", required=True, help="evidence JSON path")
    args = ap.parse_args(argv)

    started = time.time()
    doc = {"schema": SCHEMA, "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started))}
    doc.update(doctor())
    nodes = load_graph(args.graph or GRAPHS[args.mode])
    if args.workdir:
        for n in nodes:
            n.workdir = n.workdir or args.workdir
    scripted = args.mode == "scripted" and not args.graph
    if args.raw_dir:
        os.environ["AGENTGRAPH_RAW_DIR"] = os.path.abspath(args.raw_dir)
    limits = Limits(
        max_calls=args.max_calls,
        stall_seconds=args.stall_seconds,
        allow_same_vendor=args.allow_same_vendor,
        allow_full=args.allow_full,
        allow_unprobed=args.allow_unprobed,
        dogfood=args.dogfood,
        lease_seconds=5 if scripted else 300,
        poll_seconds=0.05 if scripted else 1.0,
        retry_base=args.retry_base if args.retry_base is not None else 0.01 if scripted else 2.0,
    )
    check_graph(nodes, limits)
    if args.allow_unprobed:
        from agentgraph.runners.headless import grant_unprobed

        grant_unprobed(nodes)
    doc.update(
        mode=args.mode,
        allow_full=args.allow_full,
        allow_unprobed=args.allow_unprobed,
        graph=args.graph or GRAPHS[args.mode],
        agents=[
            {"agent": n.name, "runner": getattr(n.runner, "name", "?"), "vendor": getattr(n.runner, "vendor", None)}
            for n in nodes
        ],
        entry=args.entry,
    )

    tmp = tempfile.mkdtemp(prefix="verify-graph-")
    orc = Orchestrator(nodes, os.path.join(tmp, "agentgraph.db"), limits)
    try:
        run_id, seconds = asyncio.run(drive(orc, args.goal, args.entry, args.timeout))
        doc["run"] = evidence(orc, run_id, seconds, timed_out=seconds >= args.timeout)
    finally:
        orc.close()
        if args.keep:
            print(f"mailbox kept: {tmp}", file=sys.stderr)
        else:
            shutil.rmtree(tmp, ignore_errors=True)
            print(f"mailbox removed: {tmp}", file=sys.stderr)

    doc["tests"] = run_tests(args.tests) if args.tests else None
    doc["checks"] = checks(doc)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(doc, indent=1, default=str) + "\n", encoding="utf-8")
    run = doc["run"]
    print(f"{run['outcome']}: run {run['id']} in {run['seconds']}s, {run['calls']} calls -> {args.out}")
    for a in run["asks"]:
        print(f"  needs a human answer from {a['sender']}: {a['content']}")
    for c in doc["checks"]:
        if not c["ok"]:
            print(f"  check failed: {c['name']}: {c['detail']}")
    return 0 if all(c["ok"] for c in doc["checks"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
