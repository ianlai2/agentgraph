"""Gate wiring 2.7, D2b: `graph gate-cache build` from the base's files, and where a cache may live."""

import subprocess
import sys
from pathlib import Path

import pytest

from agentgraph import cli
from agentgraph.runners import sandbox


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@localhost"], ["config", "user.name", "t"]):
        _git(repo, *args)
    (repo / "uv.lock").write_bytes(b"base lock\n")
    (repo / "requirements.txt").write_bytes(b"pytest==8 --hash=sha256:00\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    return repo


@pytest.fixture
def built(monkeypatch):
    """`build_cache` as the CLI calls it, recorded rather than run."""
    calls: list[dict] = []

    def fake(requirements, out, **kw):
        calls.append({"requirements": requirements, "out": out, **kw})
        return sandbox.ProcResult(0, "", "", 0.0)

    monkeypatch.setattr(sandbox, "build_cache", fake)
    return calls


def test_a_cache_built_for_another_repository_is_checked_against_that_repository_and_its_worktrees(
    tmp_path, monkeypatch, built
):
    """Codex's second review, row 2: `--repo` named the target, but the place check read the repository of the
    directory the command ran in, so a cache inside the target, or its worktree, was built."""
    repo = _repo(tmp_path / "t")
    wt = tmp_path / "t" / "wt"
    _git(repo, "worktree", "add", "-q", str(wt), "-b", "side")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    argv = ["--db", str(tmp_path / "state" / "m.db"), "gate-cache", "build", "--base", "main", "--repo", str(repo)]
    files = ["--requirements", "requirements.txt", "--lockfile", "uv.lock"]
    for inside in (repo / ".cache" / "gate", wt / "cache"):
        assert cli.main([*argv, *files, str(inside)]) == 2, inside
    assert built == [], "nothing is built inside the target repository or its worktree"
    assert cli.main([*argv, *files, str(tmp_path / "caches" / "ok")]) == 0
    assert len(built) == 1


def test_gate_cache_build_reads_the_bases_files_never_the_working_tree(tmp_path, monkeypatch, built):
    repo = _repo(tmp_path)
    (repo / "uv.lock").write_bytes(b"working tree lock\n")
    (repo / "requirements.txt").write_bytes(b"evil==1\n")
    _git(repo, "checkout", "-qb", "work")
    _git(repo, "commit", "-qam", "the implementer's")
    monkeypatch.chdir(repo)
    out = tmp_path / "caches" / "one"
    argv = ["--db", str(tmp_path / "state" / "m.db"), "gate-cache", "build", "--base", "main"]
    assert cli.main([*argv, "--requirements", "requirements.txt", "--lockfile", "uv.lock", str(out)]) == 0
    (call,) = built
    assert call["requirements"] == b"pytest==8 --hash=sha256:00\n", call
    assert (call["lockfile"], call["base_lock"], call["out"]) == ("uv.lock", b"base lock\n", out.resolve()), call
    assert cli.main([*argv, "--requirements", "missing.txt", "--lockfile", "uv.lock", str(out)]) == 2
    with pytest.raises(SystemExit):  # the lockfile is required: a cache that records none would cover anything
        cli.main([*argv, "--requirements", "requirements.txt", str(out)])
    assert cli.main(["--dry-run", *argv, "--requirements", "requirements.txt", "--lockfile", "uv.lock", str(out)]) == 0
    assert len(built) == 1, "a dry run builds nothing"

    def no_engine(*a, **k):
        raise FileNotFoundError("podman")

    monkeypatch.setattr(sandbox, "build_cache", no_engine)
    assert cli.main([*argv, "--requirements", "requirements.txt", "--lockfile", "uv.lock", str(out)]) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="a link to a directory needs privileges on Windows")
def test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too(
    tmp_path, monkeypatch, built, capsys
):
    repo = _repo(tmp_path / "r")
    wt = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", str(wt))
    state = tmp_path / "st" / "state"
    db = state / "m.db"
    monkeypatch.chdir(repo)
    (tmp_path / "link").symlink_to(repo)
    outside = tmp_path / "outside"
    for place in (repo / "c", wt / "c", state / "c", tmp_path / "link" / "c", outside):
        place.mkdir(parents=True, exist_ok=True)
    start = ["--db", str(db), "--dry-run", "start", "--graph", "tests.cli.graphs:gated_graph", "--goal", "g"]
    start += ["--entry", "planner", "--gate-backend", "podman", "--gate-cache"]
    build = ["--db", str(db), "gate-cache", "build", "--base", "main", "--requirements", "requirements.txt"]
    build += ["--lockfile", "uv.lock"]
    for place, what in (
        (repo / "c", "the repository"),
        (wt / "c", "a worktree"),
        (state / "c", "the state directory"),
        (tmp_path / "link" / "c", "the repository"),
    ):
        for argv in ([*start, str(place)], [*build, str(place)]):
            capsys.readouterr()
            assert cli.main(argv) == 2, argv
            err = capsys.readouterr().err
            assert f"is inside {what}" in err, (argv, err)
    for place, what in ((tmp_path / "st", "the state directory"), (tmp_path / "r", "the repository")):  # holds one
        capsys.readouterr()
        assert cli.main([*start, str(place)]) == 2
        assert f"contains {what}" in capsys.readouterr().err
    assert not built
    assert cli.main([*start, str(outside)]) == 0
    assert cli.main([*build, str(outside)]) == 0 and len(built) == 1
    # an agent's repository, from a directory in no repository: its workdir's repository and worktrees count
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv("GRAPH_TEST_WORKDIR", str(repo))
    agent = [*start[:5], "tests.cli.graphs:workdir_graph", *start[6:]]
    for place in (repo / "c", wt / "c"):
        capsys.readouterr()
        assert cli.main([*agent, str(place)]) == 2, place
        assert "is inside" in capsys.readouterr().err
    assert cli.main([*agent, str(outside)]) == 0
    # git that fails for any reason but "not a git repository" refuses rather than skipping the check
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "git").write_text("#!/bin/sh\necho 'fatal: unsafe repository' >&2\nexit 128\n")
    (fake / "git").chmod(0o755)
    monkeypatch.setenv("PATH", str(fake))
    capsys.readouterr()
    assert cli.main([*start, str(outside)]) == 2
    assert "cannot tell where" in capsys.readouterr().err
