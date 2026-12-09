"""5.1 start, ping, pause, resume, cancel: exit codes, --db / AGENTGRAPH_DB, --graph."""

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
    orc.store.close()
    orc.records.close()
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
    orc.store.close()
    orc.records.close()
    p = graph_cli("start", "--goal", "g", "--entry", "reviewer", db=db)  # demo graph has a reviewer
    assert p.returncode != 0 and "reviewer" in p.stderr
    assert len(p.stderr.strip().splitlines()) == 1, p.stderr
