"""4.10 Handoff by branch and SHA: verifier checkout at exactly the SHA, read-only; scoped cleanup."""

import os
import stat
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


def test_a_registry_write_made_while_another_holds_it_is_not_lost(repo, monkeypatch):
    """Two handoffs at once each read, add and write the list: without the lock one entry is lost, and its
    worktree is never cleaned up (runner hardening 1.3). Codex's whole-PR read of PR 5, row 2.4: the race was
    widened by a sleep, so whether the writes overlapped was the scheduler's choice. Here the second write is
    made at a fixed point, between the first's read and its write: the lock must refuse it then (asked not to
    wait), and the write made once the first is done keeps both entries."""
    from agentgraph.runners import worktree

    wt = Worktrees(repo, repo.parent / "state")
    first, second = repo / ".worktrees" / "v1", repo / ".worktrees" / "v2"
    real_loads, real_locked = worktree.json.loads, worktree._locked
    refused: list[str] = []

    def loads(text):  # the first write has read the list and not yet written it back
        worktree.json.loads = real_loads
        worktree._locked = lambda path: real_locked(path, wait=-1.0, clock=lambda: 0.0)  # never waits
        try:
            wt._remember(second)
        except TimeoutError as e:  # the lock is held by the first write
            refused.append(str(e))
        finally:
            worktree._locked = real_locked
        return real_loads(text)

    wt._remember(first)  # the list exists, so the next write reads it
    monkeypatch.setattr(worktree.json, "loads", loads)
    wt._remember(first)
    assert refused, "a second write went ahead while the first held the registry"
    wt._remember(second)  # made once the first is done
    assert sorted(set(wt._created())) == sorted({str(first), str(second)})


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
    either way of checking (`lstat` of the name, or `fstat` of an opened file). POSIX: Windows changes the
    read-only attribute through one handle instead, tested below."""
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


@pytest.mark.skipif(sys.platform != "win32", reason="the read-only attribute through one handle: Windows")
def test_a_windows_file_swapped_mid_walk_is_never_changed_through_it(tmp_path, monkeypatch):
    """Codex's whole-PR read of PR 5, row 1.3: on Windows the walk checked a file with `lstat` and then
    changed it by its name, so a file swapped for a hard link to a file outside the checkout between the two
    had that outside file marked read-only. The swap is made at the check, either way of checking (`lstat` of
    the name, or the handle's own information); if Windows refuses the swap while the file is held open,
    there is no window to swap in either. Windows only: the read-only attribute."""
    assert sys.platform == "win32"  # for the type checker: the rest is Windows code
    from agentgraph.runners import worktree

    victim = tmp_path / "outside.txt"
    victim.write_text("x")
    tree = tmp_path / "tree"
    tree.mkdir()
    own = tree / "own.txt"
    own.write_text("y")
    swapped: list[str] = []

    def swap() -> None:
        if swapped:
            return
        try:
            os.link(victim, tree / "swap.tmp")
            os.replace(tree / "swap.tmp", own)
            swapped.append("swapped")
        except OSError as e:
            swapped.append(f"refused: {e}")

    real_lstat, real_info = os.lstat, getattr(worktree, "_win_info", None)

    def lstat(target, *a, **k):
        st = real_lstat(target, *a, **k)
        if Path(target) == own:
            swap()
        return st

    def info(h):
        got = real_info(h)  # pyright: ignore[reportOptionalCall]
        swap()
        return got

    monkeypatch.setattr(os, "lstat", lstat)
    if real_info is not None:
        monkeypatch.setattr(worktree, "_win_info", info)
    worktree._set_writable(tree, False)
    monkeypatch.undo()
    assert swapped, "the walk never checked the file"
    assert not victim.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY, (
        f"the file outside the checkout was marked read-only ({swapped[0]})"
    )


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


class Ticks:
    """The lock's clock and sleep, scripted: a wait moves time only by what it sleeps, so a wait that runs
    out does so at once and the same way on any machine."""

    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _takes(target: Path, settle: bool = False) -> bool:
    """Whether a waiter takes the lock within its scripted steps (a scripted second of tries): the state a
    test asserts, so a lock kept by mistake fails the test's assertion, never a wait that ran out (codex
    round 18, row 5). With `settle`, on Windows, where the system frees a dead holder's lock region a moment
    after the process ends, the waiter waits for that event first, capped."""
    from agentgraph.runners import worktree

    ticks = Ticks()
    try:
        if settle and sys.platform == "win32":
            with worktree._locked(target, wait=10.0):
                return True
        with worktree._locked(target, wait=1.0, clock=ticks, sleep=ticks.sleep):
            return True
    except TimeoutError:
        return False


# A holder in a process of its own, killed while it holds the lock (registry-os-lock 1.3 and 1.4). With
# "child" it first starts a child that inherits every inheritable descriptor and outlives it (an agent or a
# job started while the lock is held); the child reads the holder's stdin, so the test ends it by closing it.
# With "fork" it forks a child that runs on, with no exec, reading stdin the same way; with "fork-exit" it forks
# a child that leaves the lock's `with` by unwinding, and says how that child ended (registry-os-lock 2.1).
HOLD = """
import os, subprocess, sys
from pathlib import Path
from agentgraph.runners import worktree
with worktree._locked(Path(sys.argv[1])):
    other = 0
    if sys.argv[2] == "child":
        other = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], close_fds=False).pid
    elif sys.argv[2] == "fork":
        r, w = os.pipe()
        other = os.fork()
        if other == 0:
            os.write(w, b"x")  # past the fork, so past its hooks
            sys.stdin.read()
            os._exit(0)
        os.read(r, 1)  # the event: the child runs, its hooks done
    elif sys.argv[2] == "fork-exit":
        pid = os.fork()
        if pid == 0:
            sys.exit(0)  # unwinds through the lock's `with` in the child
        other = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    print("held", os.getpid(), other, flush=True)
    sys.stdin.read()
"""
# A process between the test and the holder, as a venv's launcher is on Windows, here on every system.
WRAP = "import subprocess, sys; subprocess.run(sys.argv[1:], stdin=sys.stdin, stdout=sys.stdout)"


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])}


def _named(target: Path, said: list[str]) -> int:
    """The pid the lock file names, checked against the one the holder printed."""
    from agentgraph.runners import worktree

    assert said[:1] == ["held"], said
    named = int(target.with_name(target.name + worktree.LOCK_SUFFIX).read_text().strip())
    assert named == int(said[1]), "the lock names the process that holds it"
    return named


def _kill(pid: int) -> None:
    import signal

    os.kill(pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)


def _killed_holder(target: Path, mode: str) -> tuple[subprocess.Popen, int, int]:
    """Kills the process the lock names (codex round 17, row 1): on Windows a venv's `python.exe` is a launcher,
    so the process the test started is not the one that holds the lock (registry-os-lock, R1), and killing the
    launcher took the holder with it unseen. The launcher exits once the process it started has, so its end is
    the event; the holder is then checked gone."""
    from agentgraph.runners.procs import pid_alive

    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(target), mode],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=_env(),
    )
    assert holder.stdout is not None
    said = holder.stdout.readline().split()  # the event: it holds the lock
    named = _named(target, said)
    _kill(named)
    holder.wait()
    assert not pid_alive(named), "the process the lock names is gone"
    return holder, named, int(said[2])


def test_two_holders_in_one_process_exclude_each_other(tmp_path):
    """registry-os-lock 1.2: the lock is the system's, per open file, so two holders in one process (two
    threads) exclude each other as two processes do; a lock the system keeps per process would let both in."""
    from agentgraph.runners import worktree

    target = tmp_path / "registry.json"
    ticks = Ticks()
    with (
        worktree._locked(target),
        pytest.raises(TimeoutError),
        worktree._locked(target, wait=1.0, clock=ticks, sleep=ticks.sleep),
    ):
        pytest.fail("a second holder in the same process took the lock")


def test_a_killed_holder_frees_the_lock_with_no_stale_lock_broken(tmp_path):
    """registry-os-lock 1.3: the system frees a lock when its holder dies, so the next waiter takes it and
    nothing ever decides that a lock is stale and breaks it. The lock file stays, naming the dead holder
    until the next one names itself."""
    from agentgraph.runners import worktree

    target = tmp_path / "registry.json"
    _, held_by, _ = _killed_holder(target, "none")
    lock = tmp_path / ("registry.json" + worktree.LOCK_SUFFIX)
    assert lock.read_text().strip() == str(held_by)
    with worktree._locked(target, wait=10.0):  # the system frees it once the holder is gone: an event, capped
        assert lock.read_text().strip() == str(os.getpid())


def test_a_child_started_while_the_lock_is_held_does_not_keep_it(tmp_path):
    """registry-os-lock 1.4: the lock's descriptor is not inherited, so a child started while it is held (an
    agent, a job, git) and outliving its holder does not hold the lock on."""
    from agentgraph.runners import worktree
    from agentgraph.runners.procs import pid_alive

    target = tmp_path / "registry.json"
    holder, _, child = _killed_holder(target, "child")
    try:
        assert pid_alive(child), "the child did not outlive its holder, so this proves nothing"
        assert _takes(target, settle=True), "the child kept the lock after its holder was killed"
    finally:
        assert holder.stdin is not None
        holder.stdin.close()  # the child reads it: closing it ends the child
    with worktree._locked(target):  # the cause the code controls, on any system (codex round 17, item 5)
        assert not any(os.get_inheritable(fd) for fd in worktree._HELD.values()), "the lock's descriptor is inheritable"


def test_a_killed_process_the_lock_does_not_name_leaves_it_held(tmp_path):
    """codex round 17, row 1, the reverse: a process between the test and the holder (a launcher) killed while
    the holder lives leaves the lock held; only the holder's end frees it."""
    from agentgraph.runners import worktree
    from agentgraph.runners.procs import pid_alive

    target = tmp_path / "registry.json"
    wrapper = subprocess.Popen(
        [sys.executable, "-c", WRAP, sys.executable, "-c", HOLD, str(target), "none"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=_env(),
    )
    assert wrapper.stdin is not None and wrapper.stdout is not None
    named = _named(target, wrapper.stdout.readline().split())
    try:
        wrapper.kill()
        wrapper.wait()
        assert pid_alive(named), "the holder did not outlive the process killed, so this proves nothing"
        ticks = Ticks()
        with pytest.raises(TimeoutError), worktree._locked(target, wait=1.0, clock=ticks, sleep=ticks.sleep):
            pytest.fail("a process the lock does not name died and the lock was taken")
    finally:
        wrapper.stdin.close()  # the holder reads it: closing it ends the holder
        assert wrapper.stdout.read() == ""  # the event: the holder's end closes its output


@pytest.mark.skipif(sys.platform == "win32", reason="fork: POSIX")
def test_a_child_forked_while_the_lock_is_held_does_not_keep_it(tmp_path):
    """registry-os-lock 2.1 (codex round 17, row 4): a child forked with no exec shares the holder's open file,
    and with it the lock; the lock's descriptor is closed in the child at the fork, so the holder's end frees
    it while the child runs on."""
    from agentgraph.runners.procs import pid_alive

    target = tmp_path / "registry.json"
    holder, _, child = _killed_holder(target, "fork")
    try:
        assert pid_alive(child), "the child did not outlive its holder, so this proves nothing"
        assert _takes(target), "the forked child kept the lock after its holder was killed"
    finally:
        assert holder.stdin is not None
        holder.stdin.close()  # the child reads it: closing it ends the child


@pytest.mark.skipif(sys.platform == "win32", reason="fork: POSIX")
def test_a_forked_child_leaving_the_lock_never_frees_its_holders_lock(tmp_path):
    """registry-os-lock 2.1: a forked child that leaves the lock's `with` by unwinding (an exception, `sys.exit`)
    must not unlock the open file it shares with the holder, which would let a second holder in; it ends
    cleanly, and the holder still holds the lock."""
    from agentgraph.runners import worktree

    target = tmp_path / "registry.json"
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(target), "fork-exit"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=_env(),
    )
    assert holder.stdin is not None and holder.stdout is not None
    try:
        said = holder.stdout.readline().split()
        _named(target, said)
        assert said[2] == "0", "the forked child did not end cleanly"
        ticks = Ticks()
        with pytest.raises(TimeoutError), worktree._locked(target, wait=1.0, clock=ticks, sleep=ticks.sleep):
            pytest.fail("a forked child freed its holder's lock")
    finally:
        holder.stdin.close()
        holder.wait()


def test_the_lock_file_is_never_deleted(tmp_path):
    """registry-os-lock 1.5: a lock file deleted on release lets a waiter that opened it lock a file no one
    else will open; it stays, and only the system's lock on it says who holds it."""
    from agentgraph.runners import worktree

    target = tmp_path / "registry.json"
    with worktree._locked(target):
        pass
    assert (tmp_path / ("registry.json" + worktree.LOCK_SUFFIX)).exists()


def test_two_waiters_at_one_stale_lock_never_both_take_it(tmp_path):
    """Codex round 9's gap (steering after round 16): a waiter that found a lock's holder gone removed the
    lock by its path, so two waiters at one stale lock could both end up holding it. There is no stale lock
    to take now: a lock file naming a dead process, held by a live one, is still held."""
    from agentgraph.runners import worktree

    target = tmp_path / "registry.json"
    lock = tmp_path / ("registry.json" + worktree.LOCK_SUFFIX)
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    ticks = Ticks()
    with worktree._locked(target):  # the second waiter holds it
        lock.write_text(str(gone.pid))  # and the file still names the dead holder the first waiter saw
        with pytest.raises(TimeoutError), worktree._locked(target, wait=1.0, clock=ticks, sleep=ticks.sleep):
            pytest.fail("both waiters hold the lock")
    assert lock.exists()


def test_a_lock_wait_that_runs_out_names_the_holder_whether_it_lives_and_the_locks_age(tmp_path):
    """CI run 48812163995 on 7c3d147 (Windows): a run's verifier waited past its test's cap and the log could
    not say on what. A lock wait that runs out says which lock, the pid it names, whether that process is
    alive, how old the lock is and how long the wait was, on the clock it was given; the pid sits where the
    locked byte range does not cover it, so a waiter can read it on Windows too (registry-os-lock 1.6)."""
    from agentgraph.runners import worktree

    target = tmp_path / "registry.json"
    lock = tmp_path / ("registry.json" + worktree.LOCK_SUFFIX)
    ticks = Ticks()
    with worktree._locked(target):
        os.utime(lock, (lock.stat().st_atime, lock.stat().st_mtime - 100))
        with pytest.raises(TimeoutError) as held, worktree._locked(target, wait=0.5, clock=ticks, sleep=ticks.sleep):
            pass
        said = str(held.value)
        assert str(lock) in said and f"pid {os.getpid()} (alive)" in said, said
        assert "age 10" in said and "after waiting 0.5 s" in said, said
        lock.write_text(" ")
        with pytest.raises(TimeoutError) as unnamed, worktree._locked(target, wait=0.5, clock=ticks, sleep=ticks.sleep):
            pass
        assert "names no holder" in str(unnamed.value), unnamed.value


def test_an_old_style_lock_with_a_live_holder_is_refused_by_name(tmp_path):
    """registry-os-lock 1.7, the upgrade: an agentgraph from before the system lock takes `<file>.lock`, which
    the new lock does not see. A new one that finds such a lock naming a live process refuses, naming it;
    one naming a dead process is left as it is."""
    from agentgraph.runners import worktree

    target = tmp_path / "registry.json"
    old = tmp_path / "registry.json.lock"
    old.write_text(str(os.getpid()))
    with pytest.raises(RuntimeError) as refused, worktree._locked(target):
        pass
    assert str(old) in str(refused.value) and f"pid {os.getpid()}" in str(refused.value), refused.value
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    old.write_text(str(gone.pid))
    with worktree._locked(target):
        pass
    assert old.read_text() == str(gone.pid)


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
