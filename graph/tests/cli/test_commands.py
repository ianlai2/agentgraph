"""5.1 start, ping, pause, resume, cancel: exit codes, --db / AGENTGRAPH_DB, --graph."""

import json
import os
import sys
from typing import Any

import pytest

from tests.runners.test_sandbox import _fake_podman

from .conftest import graph_cli, rows


def test_start_prints_the_run_id(tmp_path):
    db = tmp_path / "m.db"
    p = graph_cli("start", "--goal", "train baseline", "--entry", "planner", db=db)
    assert p.returncode == 0, p.stderr
    run_id = p.stdout.strip()
    assert rows(db, "SELECT id, goal, status FROM runs") == [
        {"id": run_id, "goal": "train baseline", "status": "running"}
    ]


def test_db_flag_beats_the_environment(tmp_path):
    flag, env_db = tmp_path / "flag.db", tmp_path / "env.db"
    p = graph_cli("--db", str(flag), "start", "--goal", "g", "--entry", "planner", db=env_db)
    assert p.returncode == 0 and flag.exists() and not env_db.exists()


def test_unknown_entry_is_refused(tmp_path):
    db = tmp_path / "m.db"
    p = graph_cli("start", "--goal", "g", "--entry", "nobody", db=db)
    assert p.returncode != 0 and "nobody" in p.stderr and len(p.stderr.strip().splitlines()) == 1
    assert not db.exists()


def test_unknown_graph_definition(tmp_path):
    db = tmp_path / "m.db"
    p = graph_cli("start", "--graph", "nosuch.module:nodes", "--goal", "g", "--entry", "coordinator", db=db)
    assert p.returncode != 0 and "nosuch.module" in p.stderr
    assert not db.exists()


def test_ping_pause_resume_cancel(tmp_path):
    db = tmp_path / "m.db"
    run_id = graph_cli("start", "--goal", "g", "--entry", "planner", db=db).stdout.strip()
    assert graph_cli("pause", run_id, db=db).returncode == 0
    assert rows(db, "SELECT status FROM runs")[0]["status"] == "paused"
    assert graph_cli("resume", run_id, db=db).returncode == 0
    p = graph_cli("ping", run_id, "--to", "coder", "--message", "use cifar10", db=db)
    assert p.returncode == 0, p.stderr
    assert rows(db, "SELECT recipient, content FROM messages WHERE sender='human'") == [
        {"recipient": "coder", "content": "use cifar10"}
    ]
    assert graph_cli("cancel", run_id, db=db).returncode == 0
    assert rows(db, "SELECT status FROM runs")[0]["status"] == "cancelled"


def test_steering_an_ended_run_fails(tmp_path):
    db = tmp_path / "m.db"
    run_id = graph_cli("start", "--goal", "g", "--entry", "planner", db=db).stdout.strip()
    graph_cli("cancel", run_id, db=db)
    p = graph_cli("ping", run_id, "--to", "planner", "--message", "x", db=db)
    assert p.returncode != 0 and "ended" in p.stderr and len(p.stderr.strip().splitlines()) == 1
    p = graph_cli("pause", run_id, db=db)
    assert p.returncode != 0


def test_unknown_run(tmp_path):
    db = tmp_path / "m.db"
    graph_cli("start", "--goal", "g", "--entry", "planner", db=db)
    p = graph_cli("cancel", "nope", db=db)
    assert p.returncode != 0 and "nope" in p.stderr


def test_ping_to_an_agent_the_graph_does_not_have(tmp_path):
    """Once a graph has registered its agents (serve does on start), a typo'd recipient is refused."""
    from agentgraph.core import Limits, Orchestrator
    from agentgraph.examples.demo_graph import scripted_graph

    db = tmp_path / "m.db"
    orc = Orchestrator(scripted_graph(), str(db), Limits())
    orc.close()
    run_id = graph_cli("start", "--goal", "g", "--entry", "planner", db=db).stdout.strip()
    p = graph_cli("ping", run_id, "--to", "codr", "--message", "x", db=db)
    assert p.returncode != 0 and "codr" in p.stderr and len(p.stderr.strip().splitlines()) == 1
    assert rows(db, "SELECT COUNT(*) n FROM messages WHERE recipient='codr'") == [{"n": 0}]


def test_start_against_a_database_of_another_graph(tmp_path):
    """The entry is valid for --graph but no worker of the graph registered in this database serves it."""
    from agentgraph.core import Limits, Orchestrator
    from tests.cli.graphs import headless_graph

    db = tmp_path / "m.db"
    orc = Orchestrator(headless_graph(), str(db), Limits())  # registers planner and coder only
    orc.close()
    p = graph_cli("start", "--goal", "g", "--entry", "reviewer", db=db)  # demo graph has a reviewer
    assert p.returncode != 0 and "reviewer" in p.stderr
    assert len(p.stderr.strip().splitlines()) == 1, p.stderr


def test_the_gate_backend_is_chosen_by_flag_or_environment_and_handed_to_a_graph_that_takes_it(tmp_path):
    """Gate wiring 2.2 and 2.3: `--gate-backend` and `--gate-cache` on `start` and `serve`, the variable
    `AGENTGRAPH_GATE_BACKEND` with the flag winning; a graph whose callable takes `gate` gets the choice,
    and a graph that takes none is called as before when nothing was chosen. A bad combination is refused
    before anything runs."""
    cache = tmp_path / "cache"
    cache.mkdir()
    db = tmp_path / "state" / "m.db"  # the cache lives outside the state directory (2.7)
    gated = ("--graph", "tests.cli.graphs:gated_graph", "--goal", "g", "--entry", "planner")

    def said(*extra, env=None):
        p = graph_cli("--dry-run", "start", *gated, *extra, db=db, env=env)
        assert p.returncode == 0, p.stderr
        return next(line for line in p.stderr.splitlines() if line.startswith("gate choice:"))

    assert said() == "gate choice: host None"
    assert said("--gate-backend", "podman") == "gate choice: podman None"
    assert said("--gate-backend", "podman", "--gate-cache", str(cache)) == f"gate choice: podman {cache}"
    assert said(env={"AGENTGRAPH_GATE_BACKEND": "podman"}) == "gate choice: podman None"
    assert said("--gate-backend", "host", env={"AGENTGRAPH_GATE_BACKEND": "podman"}) == "gate choice: host None"
    p = graph_cli("--dry-run", "serve", "--graph", "tests.cli.graphs:gated_graph", "--gate-backend", "podman", db=db)
    assert "gate choice: podman None" in p.stderr, p.stderr
    for bad, why in (
        (("--gate-cache", str(cache)), "--gate-cache needs --gate-backend podman"),
        (("--gate-backend", "podman", "--gate-cache", str(tmp_path / "none")), "not a directory"),
    ):
        p = graph_cli("start", *gated, *bad, db=db)
        assert p.returncode != 0 and why in p.stderr, p.stderr
    p = graph_cli("start", *gated, db=db, env={"AGENTGRAPH_GATE_BACKEND": "docker"})
    assert p.returncode != 0 and "unknown gate backend 'docker'" in p.stderr, p.stderr
    assert not db.exists()
    p = graph_cli("--dry-run", "start", "--graph", "tests.cli.graphs:headless_graph", *gated[2:], db=db)
    assert p.returncode == 0, p.stderr


def test_an_explicit_podman_choice_with_a_graph_that_takes_no_gate_is_refused(tmp_path):
    """Gate wiring 2.5, D1: a podman choice, by the flag or the variable, with a graph whose callable does not
    take `gate` is refused by `start` and `serve` before anything runs, instead of a silent host gate."""
    db = tmp_path / "m.db"
    plain = ("--graph", "tests.cli.graphs:headless_graph")
    why = "--gate-backend podman was chosen, but graph tests.cli.graphs:headless_graph does not take a `gate`"
    for cmd, extra in (("start", ("--goal", "g", "--entry", "planner")), ("serve", ("--port", "0"))):
        for flag, env in ((("--gate-backend", "podman"), None), ((), {"AGENTGRAPH_GATE_BACKEND": "podman"})):
            p = graph_cli(cmd, *plain, *extra, *flag, db=db, env=env)
            assert p.returncode != 0 and why in p.stderr, (cmd, p.stderr)
    assert not db.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="the scripted podman is a POSIX shell script")
def test_the_dry_run_and_gate_status_say_why_each_gate_is_not_isolated_and_start_no_container(tmp_path):
    """Gate wiring 3.2: `--dry-run start` gives each verifier's gate readiness (text and `--json`), and
    `graph gate-status` this machine's; neither starts a container (the scripted podman logs every call). The
    CLI runs in a child, with the entries this branch records: with none, the reason is that none is recorded;
    with any (the scripted podman's identity is never one), it names the nearest entry's differing fields."""
    from agentgraph.core.orchestrator import ISOLATED_GATES

    log = _fake_podman(tmp_path)
    env = {"PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"}
    db = tmp_path / "m.db"
    toy = ("--graph", "tests.cli.graphs:verified_graph", "--goal", "g", "--entry", "coordinator")
    flags = ("--allow-full", "--allow-same-vendor")

    def dry(*extra, as_json=False) -> Any:
        p = graph_cli("--dry-run", "start", *toy, *flags, *extra, *(("--json",) if as_json else ()), db=db, env=env)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout) if as_json else p.stdout

    assert "  verifier: " in dry() and "    gate: not isolated (host sandbox)\n" in dry(), dry()
    none = dry("--gate-backend", "podman", as_json=True)["agents"]
    (none,) = [a["gate"]["reason"] for a in none if a["agent"] == "verifier"]
    if ISOLATED_GATES:
        assert none.startswith("no entry for this identity (the nearest entry differs in "), none
    else:
        assert none == "no entry for this identity: none is recorded", none
    text = dry("--gate-backend", "podman")
    assert f"    gate: not isolated ({none})\n" in text, text
    assert text.count("    gate:") == 1, text  # only the verifier runs a gate
    agents = {a["agent"]: a for a in dry("--gate-backend", "podman", as_json=True)["agents"]}
    gate = agents["verifier"]["gate"]
    assert (gate["reason"], gate["entry"], gate["probe_wired"]) == (none, False, True), gate
    assert gate["identity"].startswith("podman-rootless | "), gate
    assert "gate" not in agents["coordinator"], agents
    for argv, said in ((("gate-status",), "host sandbox"), (("gate-status", "--gate-backend", "podman"), none)):
        p = graph_cli(*argv, db=db, env=env)
        assert p.returncode == 0 and f"gate: not isolated ({said})\n" in p.stdout, (p.stdout, p.stderr)
    p = graph_cli("gate-status", "--gate-backend", "podman", "--json", db=db, env=env)
    assert p.returncode == 0 and json.loads(p.stdout)["reason"] == none, p.stdout
    asked = {line.split()[0] for line in log.read_text().splitlines()}
    assert asked <= {"version", "info", "image"}, asked  # the identity's questions, never a container
    assert not db.exists()
