"""5.4 --dry-run validates and prints what would run, and writes nothing."""

import json

from agentgraph.core import RunContext
from tests.runners.conftest import FIX, REPLAY

from .conftest import graph_cli

GRAPH_MOD = "tests.cli.graphs:headless_graph"


def test_dry_run_start_writes_nothing(tmp_path):
    db = tmp_path / "m.db"
    p = graph_cli("--dry-run", "start", "--goal", "g", "--entry", "planner", db=db)
    assert p.returncode == 0, p.stderr
    assert not db.exists()
    assert "planner" in p.stdout and "scripted" in p.stdout


def test_dry_run_prints_the_same_argv_the_worker_uses(tmp_path):
    db = tmp_path / "m.db"
    p = graph_cli("--dry-run", "start", "--graph", GRAPH_MOD, "--goal", "g", "--entry", "planner", "--json", db=db)
    assert p.returncode == 0, p.stderr
    plan = {a["agent"]: a for a in json.loads(p.stdout)["agents"]}
    from tests.cli.graphs import headless_graph

    node = next(n for n in headless_graph() if n.name == "planner")
    expected = node.runner.command(RunContext("<dry-run>", "planner", workdir=node.workdir), "<scratch>").argv  # type: ignore[attr-defined]
    assert plan["planner"]["argv"] == expected
    assert plan["planner"]["runner"] == "claude-cli" and plan["planner"]["permission"] == "edit"
    assert "--permission-mode" in plan["planner"]["argv"] and not db.exists()


def test_dry_run_steering_writes_nothing(tmp_path):
    db = tmp_path / "m.db"
    run_id = graph_cli("start", "--goal", "g", "--entry", "planner", db=db).stdout.strip()
    before = db.read_bytes()
    for args in (["pause", run_id], ["cancel", run_id], ["ping", run_id, "--to", "coder", "--message", "x"]):
        p = graph_cli("--dry-run", *args, db=db)
        assert p.returncode == 0, p.stderr
        assert "would" in p.stdout
    assert db.read_bytes() == before


def test_dry_run_still_validates(tmp_path):
    p = graph_cli("--dry-run", "start", "--goal", "g", "--entry", "ghost", db=tmp_path / "m.db")
    assert p.returncode != 0 and "ghost" in p.stderr


_ = (FIX, REPLAY)


def test_dry_run_json_is_pure_json_and_the_flag_works_after_the_command(tmp_path):
    db = tmp_path / "m.db"
    p = graph_cli(
        "start",
        "--dry-run",
        "--graph",
        "tests.cli.graphs:chatty_graph",
        "--json",
        "--goal",
        "g",
        "--entry",
        "planner",
        db=db,
    )
    assert p.returncode == 0, p.stderr
    assert [a["agent"] for a in json.loads(p.stdout)["agents"]] == ["planner", "coder"]
    assert "live runners" in p.stderr
    assert not db.exists()
