"""4.10 Handoff by branch and SHA: verifier checkout at exactly the SHA, read-only; scoped cleanup."""

import os
import subprocess

import pytest

from agentgraph.runners.worktree import Worktrees


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@example.invalid")
    git(r, "config", "user.name", "t")
    (r / "train.py").write_text("print('v1')\n")
    git(r, "add", ".")
    git(r, "commit", "-qm", "v1")
    return r


def test_verifier_sees_exactly_the_handed_off_sha(repo):
    wt = Worktrees(repo)
    impl = wt.implementer("baseline-exp")
    (impl / "train.py").write_text("print('v2')\n")
    git(impl, "commit", "-qam", "v2")
    branch, sha = Worktrees.handoff(impl)
    assert branch == "baseline-exp"
    (impl / "train.py").write_text("print('uncommitted')\n")  # later edits must not leak to the verifier
    ver = wt.verifier(sha)
    assert git(ver, "rev-parse", "HEAD") == sha
    assert (ver / "train.py").read_text() == "print('v2')\n"
    assert not (os.stat(ver / "train.py").st_mode & 0o222)  # mode bits: root ignores them, so os.access can't tell


def test_cleanup_removes_only_what_the_graph_created(repo, tmp_path):
    mine = tmp_path / "mine"
    git(repo, "worktree", "add", "-q", "-b", "users-own", str(mine))
    wt = Worktrees(repo)
    impl = wt.implementer("exp-2")
    ver = wt.verifier(git(repo, "rev-parse", "HEAD"))
    removed = wt.cleanup()
    assert set(removed) == {str(impl), str(ver)}
    assert not impl.exists() and not ver.exists()
    assert mine.exists()
    branches = git(repo, "branch", "--format=%(refname:short)").split()
    assert "users-own" in branches and "exp-2" in branches  # branches are never deleted


def test_bad_inputs_are_refused(repo):
    wt = Worktrees(repo)
    with pytest.raises(ValueError):
        wt.implementer("../escape")
    with pytest.raises(ValueError):
        wt.verifier("HEAD; rm -rf /")


def test_existing_branch_is_reused(repo):
    git(repo, "branch", "exp-3")
    wt = Worktrees(repo)
    impl = wt.implementer("exp-3")
    assert git(impl, "rev-parse", "--abbrev-ref", "HEAD") == "exp-3"
    assert wt.implementer("exp-3") == impl  # idempotent
