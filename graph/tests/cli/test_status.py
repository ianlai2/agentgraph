"""5.3 status --json, for all runs and one run."""

from .conftest import as_json, graph_cli


def test_status_lists_runs(tmp_path):
    db = tmp_path / "m.db"
    a = graph_cli("start", "--goal", "first", "--entry", "planner", db=db).stdout.strip()
    b = graph_cli("start", "--goal", "second", "--entry", "planner", db=db).stdout.strip()
    runs = as_json(graph_cli("status", "--json", db=db))
    assert {r["id"] for r in runs} == {a, b}
    keys = {"id", "goal", "status", "hops", "calls", "tokens", "gpu_hours", "asks", "dead"}
    assert all(keys <= set(r) for r in runs)


def test_status_of_one_run_shows_open_questions(tmp_path):
    db = tmp_path / "m.db"
    run_id = graph_cli("start", "--goal", "g", "--entry", "planner", db=db).stdout.strip()
    import sqlite3

    con = sqlite3.connect(db)
    con.execute(
        "INSERT INTO messages(run_id,sender,recipient,content,status,idem,created) VALUES(?,?,?,?,?,?,0)",
        (run_id, "planner", "human", "which dataset?", "queued", "q1"),
    )
    con.commit()
    con.close()
    one = as_json(graph_cli("status", run_id, "--json", db=db))
    assert one["run"]["id"] == run_id
    assert one["asks"] == [{"id": one["asks"][0]["id"], "sender": "planner", "content": "which dataset?"}]
    assert "events" in one and "records" in one


def test_status_without_a_database(tmp_path):
    assert as_json(graph_cli("status", "--json", db=tmp_path / "none.db")) == []
    assert not (tmp_path / "none.db").exists()


def test_status_text_mode(tmp_path):
    db = tmp_path / "m.db"
    graph_cli("start", "--goal", "train baseline", "--entry", "planner", db=db)
    p = graph_cli("status", db=db)
    assert p.returncode == 0 and "train baseline" in p.stdout and "running" in p.stdout
