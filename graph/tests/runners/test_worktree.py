"""4.10 Handoff by branch and SHA: verifier checkout at exactly the SHA, read-only; scoped cleanup."""

import os
import subprocess
import sys
from pathlib import Path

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
    wt = Worktrees(repo, repo.parent / "state")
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
    # The user's own worktree sits where this repo's convention puts worktrees, beside the graph's:
    # only the registry tells them apart.
    mine = repo / ".worktrees" / "users-own"
    git(repo, "worktree", "add", "-q", "-b", "users-own", str(mine))
    wt = Worktrees(repo, repo.parent / "state")
    impl = wt.implementer("exp-2")
    ver = wt.verifier(git(repo, "rev-parse", "HEAD"))
    removed = wt.cleanup()
    assert set(removed) == {str(impl), str(ver)}
    assert not impl.exists() and not ver.exists()
    assert mine.exists()
    branches = git(repo, "branch", "--format=%(refname:short)").split()
    assert "users-own" in branches and "exp-2" in branches  # branches are never deleted


def test_bad_inputs_are_refused(repo):
    wt = Worktrees(repo, repo.parent / "state")
    with pytest.raises(ValueError):
        wt.implementer("../escape")
    with pytest.raises(ValueError):
        wt.verifier("HEAD; rm -rf /")


def test_existing_branch_is_reused(repo):
    git(repo, "branch", "exp-3")
    wt = Worktrees(repo, repo.parent / "state")
    impl = wt.implementer("exp-3")
    assert git(impl, "rev-parse", "--abbrev-ref", "HEAD") == "exp-3"
    assert wt.implementer("exp-3") == impl  # idempotent


def test_the_registry_lives_in_the_state_directory_not_the_repo(repo):
    """Runner hardening 1.3: the registry of created worktrees was a file in the repo's `.worktrees/`, which an
    implementer can write. It lives in agentgraph's state directory now."""
    wt = Worktrees(repo, repo.parent / "state")
    wt.implementer("exp-4")
    assert not list((repo / ".worktrees").glob("*.json"))
    assert list((repo.parent / "state" / "worktrees").glob("*.json"))


def test_cleanup_never_removes_a_path_outside_the_worktrees_dir(repo, tmp_path):
    """A forged entry, in the old in-repo file or in the registry itself, never makes cleanup remove a path
    that is not under the repo's `.worktrees/` (runner hardening 1.3)."""
    import json

    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_text("mine")
    wt = Worktrees(repo, repo.parent / "state")
    impl = wt.implementer("exp-5")
    (repo / ".worktrees" / ".agentgraph-created.json").write_text(json.dumps([str(outside)]))  # the old file
    wt._remember(outside)  # as if the registry itself had been forged
    removed = wt.cleanup()
    assert removed == [str(impl)]
    assert (outside / "keep.txt").read_text() == "mine"


def test_registry_writes_from_many_threads_are_not_lost(repo, monkeypatch):
    """Two handoffs at once each read, add and write the list: without the lock one entry is lost, and its
    worktree is never cleaned up (runner hardening 1.3)."""
    import threading
    import time

    from agentgraph.runners import worktree

    real = worktree.json.loads

    def slow_loads(text):  # widen the read-modify-write window
        time.sleep(0.01)
        return real(text)

    monkeypatch.setattr(worktree.json, "loads", slow_loads)
    wt = Worktrees(repo, repo.parent / "state")
    paths = [repo / ".worktrees" / f"v{i}" for i in range(8)]
    threads = [threading.Thread(target=wt._remember, args=(p,)) for p in paths]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(wt._created()) == sorted(str(p) for p in paths)


def test_git_stderr_is_redacted_in_errors(repo):
    """Runner hardening 4.1: git echoes what it was given in its errors, and agentgraph raised that text as it was.
    Both git helpers redact it now."""
    from agentgraph.core import RunnerError
    from agentgraph.runners import handoff, worktree

    key = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    with pytest.raises(RuntimeError) as e:
        worktree._git(repo, "checkout", key)
    assert key not in str(e.value) and "[redacted]" in str(e.value)
    with pytest.raises(RunnerError) as e2:
        handoff._git(repo, "checkout", key)
    assert key not in str(e2.value) and "[redacted]" in str(e2.value)


@pytest.mark.skipif(sys.platform == "win32", reason="descriptor-based mode change: POSIX")
def test_a_file_swapped_for_a_link_mid_walk_is_never_changed_through_it(tmp_path, monkeypatch):
    """Codex round 8, row 3: the walk checked a file with `lstat` and then changed it by its name, so a file
    replaced by a link between the two had the link's target changed. The swap is made at the check, on
    either way of checking (`lstat` of the name, or `fstat` of an opened file). POSIX: Windows has no
    descriptor-based mode change in the standard library (a gap line)."""
    from agentgraph.runners import worktree

    victim = tmp_path / "outside.txt"
    victim.write_text("x")
    tree = tmp_path / "tree"
    tree.mkdir()
    own = tree / "own.txt"
    own.write_text("y")
    before = victim.stat().st_mode
    swapped = []

    def swap_after(real):
        def check(target, *a, **k):
            st = real(target, *a, **k)
            if not swapped and (not isinstance(target, (str, os.PathLike)) or Path(target) == own):
                swapped.append(target)
                own.unlink()
                own.symlink_to(victim)
            return st

        return check

    monkeypatch.setattr(os, "lstat", swap_after(os.lstat))
    monkeypatch.setattr(os, "fstat", swap_after(os.fstat))
    worktree._set_writable(tree, False)
    monkeypatch.undo()
    assert swapped, "the walk never checked the file"
    assert victim.stat().st_mode == before, "the link's target outside the checkout changed"


@pytest.mark.skipif(sys.platform != "win32", reason="junctions: Windows only")
def test_the_walk_never_enters_a_junction(tmp_path):
    """Codex round 8, row 3: `os.walk` descends into a Windows junction (it is no symlink to `islink`), so
    marking a checkout read-only changed files in the folder a junction named. Windows only: junctions."""
    assert sys.platform == "win32"  # for the type checker: the rest is Windows code
    import _winapi

    from agentgraph.runners import worktree

    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / "victim.txt"
    victim.write_text("x")
    tree = tmp_path / "tree"
    tree.mkdir()
    _winapi.CreateJunction(str(outside), str(tree / "j"))
    before = victim.stat().st_mode
    worktree._set_writable(tree, False)
    assert victim.stat().st_mode == before, "a file behind a junction changed"


def test_marking_a_checkout_read_only_never_changes_a_file_outside_it(tmp_path):
    """Checklist item 29: `_set_writable` changed permissions through whatever a checkout named, so a link
    (or a hard link) in a handed-off tree made a file outside it read-only, or writable again. A file reached
    through a link, or with another name, is left as it is. Cannot observe: a junction to a folder (the walk
    does not descend into one: os.walk follows no directory link)."""
    import stat as st

    from agentgraph.runners import worktree

    outside = tmp_path / "outside"
    outside.mkdir()
    victims = [outside / "hard.txt", outside / "soft.txt"]
    for v in victims:
        v.write_text("x")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "own.txt").write_text("y")
    os.link(victims[0], tree / "hard.txt")
    try:
        (tree / "soft.txt").symlink_to(victims[1])
    except OSError:
        victims.pop()  # no symlink without privileges here: the hard link still shows it
    before = {v: v.stat().st_mode for v in victims}
    worktree._set_writable(tree, False)
    assert {v: v.stat().st_mode for v in victims} == before, "a file outside the checkout changed"
    assert not (tree / "own.txt").stat().st_mode & st.S_IWUSR, "the checkout's own file is read-only"
    worktree._set_writable(tree, True)
    assert {v: v.stat().st_mode for v in victims} == before


def test_a_lock_is_broken_only_when_its_holder_is_gone(tmp_path):
    """Item E, the lock age (worktree._locked): a lock older than 30 s was broken as a crashed holder's, so
    a holder slower than that (a large checkout, a loaded Windows runner) had a second process in the
    registry with it. The lock names its holder; it is broken only when that process is gone.
    Cannot observe: a pid reused by an unrelated process (the lock then waits out its time and fails)."""
    import sys

    from agentgraph.runners import worktree

    target = tmp_path / "registry.json"
    lock = tmp_path / "registry.json.lock"
    lock.write_text(str(os.getpid()))  # held by a live process, for an hour as far as its age goes
    os.utime(lock, (0, 0))
    with pytest.raises(TimeoutError), worktree._locked(target, wait=0.0):
        pass
    assert lock.read_text() == str(os.getpid()), "a live holder's lock was broken"
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    lock.write_text(str(gone.pid))
    with worktree._locked(target, wait=0.0):
        assert lock.read_text() == str(os.getpid()), "the lock names its new holder"
    assert not lock.exists()


def test_a_holder_releases_its_lock_while_another_reads_it(tmp_path, monkeypatch):
    """CI run 48519835156 on d29ae32 (Windows): a waiter reads the lock to learn its holder's pid, and
    Windows refuses to delete a file another handle has open (WinError 32). The holder's release raised,
    its lock stayed, named a live process, and every later writer timed out. A release is retried until
    the reader lets go. Here the refusal is made to happen, so every system proves it."""
    from pathlib import Path

    from agentgraph.runners import worktree

    lock = tmp_path / "registry.json.lock"
    real = Path.unlink
    refusals = iter([True, True, True])

    def shared(self, missing_ok=False):
        if self == lock and next(refusals, False):
            raise PermissionError(32, "The process cannot access the file because it is being used")
        return real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", shared)
    with worktree._locked(tmp_path / "registry.json", wait=0.0):
        pass
    assert not lock.exists(), "the lock outlived its holder"


def test_a_lock_still_being_deleted_is_waited_for_not_an_error(tmp_path, monkeypatch):
    """CI run 48530300697 on b12df82 (Windows): a lock deleted while a waiter has it open stays "delete
    pending", and creating it again is refused with EACCES, not EEXIST; the taker raised and its registry
    entry was lost. On Windows that refusal means the lock is still taken, so the taker waits. The refusal
    is made to happen here, so every system proves it."""
    from agentgraph.runners import worktree

    lock = tmp_path / "registry.json.lock"
    real = os.open
    refusals = iter([True, True])

    def pending(path, flags, mode=0o777):
        if str(path) == str(lock) and next(refusals, False):
            raise PermissionError(13, "Permission denied")
        return real(path, flags, mode)

    monkeypatch.setattr(worktree, "DELETE_PENDING_REFUSES", True)
    monkeypatch.setattr(worktree.os, "open", pending)
    with worktree._locked(tmp_path / "registry.json", wait=5.0):
        assert lock.read_text() == str(os.getpid())


def test_a_lock_wait_that_runs_out_names_the_holder_whether_it_lives_and_the_locks_age(tmp_path, monkeypatch):
    """CI run 48812163995 on 7c3d147 (Windows): a run's verifier waited past its test's cap and the log could
    not say on what. A lock wait that runs out now says which lock, the pid it names, whether that process
    is alive, how old the lock is and how long the wait was; a lock that names no pid, or one still being
    deleted on Windows, says that instead."""
    from agentgraph.runners import worktree

    target = tmp_path / "registry.json"
    lock = tmp_path / "registry.json.lock"
    lock.write_text(str(os.getpid()))
    os.utime(lock, (lock.stat().st_atime, lock.stat().st_mtime - 100))
    with pytest.raises(TimeoutError) as held, worktree._locked(target, wait=0.0):
        pass
    said = str(held.value)
    assert str(lock) in said and f"pid {os.getpid()} (alive)" in said, said
    assert "age 10" in said and "after waiting 0.0 s" in said, said
    lock.write_text("")
    with pytest.raises(TimeoutError) as unnamed, worktree._locked(target, wait=0.0):
        pass
    assert "names no holder" in str(unnamed.value), unnamed.value
    lock.unlink()
    real = os.open

    def pending(path, flags, mode=0o777):
        if str(path) == str(lock):
            raise PermissionError(13, "Permission denied")
        return real(path, flags, mode)

    monkeypatch.setattr(worktree, "DELETE_PENDING_REFUSES", True)
    monkeypatch.setattr(worktree.os, "open", pending)
    with pytest.raises(TimeoutError) as deleting, worktree._locked(target, wait=0.0):
        pass
    assert "still being deleted" in str(deleting.value), deleting.value


def test_a_lock_that_cannot_be_deleted_says_so(tmp_path, monkeypatch):
    """The release's retry (C75) gives up after its time with an error naming the lock and the wait, so a
    lock left behind is never a silent cause of a later wait."""
    from agentgraph.runners import procs

    lock = tmp_path / "registry.json.lock"
    lock.write_text("1")

    def refuse(self, missing_ok=False):
        raise PermissionError(32, "The process cannot access the file because it is being used")

    monkeypatch.setattr(Path, "unlink", refuse)
    with pytest.raises(PermissionError) as kept:
        procs.remove_file(lock, within=0.0)
    assert str(lock) in str(kept.value) and "could not be deleted within 0.0 s" in str(kept.value), kept.value
