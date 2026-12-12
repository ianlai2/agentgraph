"""Handoff by branch and SHA (design D11).

- An implementer works in `.worktrees/<change-id>` on branch `<change-id>`, created when absent.
- Agents pass `(branch, sha)`, not file contents.
- A verifier gets a fresh, detached checkout of exactly that SHA, with its files read-only.
- Everything created is listed in a registry in agentgraph's state directory (never in the repo, which an
  agent can write), under a lock. Cleanup removes only listed paths that are under `.worktrees/`.
  Branches are never deleted.
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from agentgraph.core.types import parse_commit

from .env import redact
from .procs import pid_alive

CHANGE_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
# Agent-tool configuration a CLI may load from its working directory: permission grants, hooks, MCP
# servers. A verifier's checkout is a commit an agent wrote, so these are removed before it runs (C29).
AGENT_CONFIG = frozenset({".claude", ".gemini", ".codex", ".opencode", ".mcp.json", "opencode.json", "opencode.jsonc"})
# Instructions a CLI reads from any directory it works in. Written by the implementer, they would steer
# the verifier (followup 4.1). Names are matched case-insensitively: Windows and macOS load `.Gemini/`.
AGENT_INSTRUCTIONS = frozenset({"agents.md", "agents.override.md", "claude.md", "claude.local.md", "gemini.md"})
_STRIP = AGENT_CONFIG | AGENT_INSTRUCTIONS


# Every git call agentgraph makes in a repo an agent can write to runs no hook and no fsmonitor command,
# whatever the repo's config says: those run as the user (followup 3.1).
NO_REPO_CODE = ("-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false")


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(["git", *NO_REPO_CODE, "-C", str(repo), *args], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(redact(f"git {' '.join(args)} failed: {res.stderr.strip()}"))  # git echoes its input
    return res.stdout.strip()


def _mode(mode: int, writable: bool) -> int:
    return mode | stat.S_IWUSR if writable else mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)


def _link_dir(path: Path) -> bool:
    """A directory link or a junction: `os.walk` descends into a junction, which `islink` does not see."""
    st = os.lstat(path)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _set_writable(root: Path, writable: bool) -> None:
    """Change the checkout's own files only: never a file with a name elsewhere, nor one reached through a
    link or a junction (checklist item 29). Where the system allows it (POSIX), each file is opened without
    following a link and checked and changed through that one descriptor, so a file swapped for a link
    between the check and the change is not followed (codex round 8, row 3)."""
    if sys.platform != "win32":
        for _top, dirnames, filenames, top_fd in os.fwalk(root):  # follows no directory link, race-checked
            dirnames[:] = [d for d in dirnames if d != ".git"]
            for name in filenames:
                try:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=top_fd)
                except OSError:
                    continue  # a link (refused unfollowed), or a file that cannot be opened: left as it is
                try:
                    st = os.fstat(fd)
                    if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                        os.fchmod(fd, _mode(st.st_mode, writable))
                finally:
                    os.close(fd)
        return
    for dirpath, dirnames, filenames in os.walk(root):  # Windows: each file checked and changed by one handle
        dirnames[:] = [d for d in dirnames if d != ".git" and not _link_dir(Path(dirpath, d))]
        for name in filenames:
            _win_set_writable(Path(dirpath, name), writable)


@functools.cache
def _k32():  # Windows only; built once, not once per file walked
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # pyright: ignore[reportAttributeAccessIssue]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
        wintypes.HANDLE,
    ]  # fmt: skip
    k32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    for f in (k32.GetFileInformationByHandleEx, k32.SetFileInformationByHandle):
        f.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    return k32


def _win_info(h: int) -> tuple[int, int]:
    """A file's attributes and its number of names, read through the handle open on it."""
    import ctypes
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [
            ("attrs", wintypes.DWORD), ("created", wintypes.FILETIME), ("accessed", wintypes.FILETIME),
            ("written", wintypes.FILETIME), ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
            ("size_low", wintypes.DWORD), ("links", wintypes.DWORD), ("index_high", wintypes.DWORD),
            ("index_low", wintypes.DWORD),
        ]  # fmt: skip

    info = Info()
    if not _k32().GetFileInformationByHandle(wintypes.HANDLE(h), ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())  # pyright: ignore[reportAttributeAccessIssue]
    return info.attrs, info.links


def _win_set_writable(p: Path, writable: bool) -> None:
    """Windows (codex's whole-PR read of PR 5, row 1.3): the file itself is opened, never what a link or
    junction names, checked through that handle to be a plain file with one name, and its read-only
    attribute changed through the same handle, so a file swapped between the check and the change is never
    followed: the change lands on the file that was checked, whatever the name now holds."""
    import ctypes
    from ctypes import wintypes

    k32 = _k32()
    read_write_attributes, share_all, open_existing = 0x80 | 0x100, 0x1 | 0x2 | 0x4, 3
    own_reparse_point, backup_semantics = 0x00200000, 0x02000000
    h = k32.CreateFileW(
        str(p), read_write_attributes, share_all, None, open_existing, own_reparse_point | backup_semantics, None
    )
    if not h or h == ctypes.c_void_p(-1).value:
        return  # a file that cannot be opened: left as it is, as the POSIX walk leaves it
    try:
        attrs, links = _win_info(h)
        if attrs & (0x400 | 0x10) or links != 1:  # a reparse point or a folder, or a file with a name elsewhere:
            return  # changing it would change something outside the checkout (checklist item 29)

        class Basic(ctypes.Structure):
            _fields_ = [
                ("created", ctypes.c_int64), ("accessed", ctypes.c_int64), ("written", ctypes.c_int64),
                ("changed", ctypes.c_int64), ("attrs", wintypes.DWORD),
            ]  # fmt: skip

        basic = Basic()
        if not k32.GetFileInformationByHandleEx(wintypes.HANDLE(h), 0, ctypes.byref(basic), ctypes.sizeof(basic)):
            raise ctypes.WinError(ctypes.get_last_error())  # pyright: ignore[reportAttributeAccessIssue]
        rest = basic.attrs & ~0x80  # FILE_ATTRIBUTE_NORMAL is valid only alone
        new = (rest & ~0x1 if writable else rest | 0x1) or 0x80  # FILE_ATTRIBUTE_READONLY; NORMAL if none left
        if new == basic.attrs:
            return
        basic.attrs = new
        basic.created = basic.accessed = basic.written = basic.changed = 0  # zero: each time left as it is
        if not k32.SetFileInformationByHandle(wintypes.HANDLE(h), 0, ctypes.byref(basic), ctypes.sizeof(basic)):
            raise ctypes.WinError(ctypes.get_last_error())  # pyright: ignore[reportAttributeAccessIssue]
    finally:
        k32.CloseHandle(wintypes.HANDLE(h))


def _strip_agent_config(root: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for name in [d for d in dirnames if d.casefold() in _STRIP]:
            shutil.rmtree(Path(dirpath, name))
            dirnames.remove(name)
        for name in filenames:
            if name.casefold() in _STRIP:
                Path(dirpath, name).unlink()


LOCK_SUFFIX = ".oslock"  # registry-os-lock: a new name, so an agentgraph from before it never shares a lock file
_LOCK_AT = 1 << 20  # Windows locks this byte, past the pid at the start, so a waiter can still read who holds it

if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, _LOCK_AT, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, _LOCK_AT, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # per open file, never `lockf`: that is per process
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


_HELD: dict[object, int] = {}  # the descriptors this process took the lock through, by a token of each `with`


def _drop_held() -> None:
    """In a child forked with no exec (registry-os-lock 2.1): close the lock's descriptors, never unlock them.
    The child shares the holder's open file, so an unlock there would free the holder's lock; closed, the lock
    is the holder's alone, freed when it ends, and the child's `with`, if it leaves it, touches nothing.
    Best effort only: a fork from another thread between `_locked` opening its handle and listing it, or between
    unlisting it and closing it, leaves the child a handle this does not close. Product code never forks without
    exec (`test_product_code_never_forks_without_exec`); a dependency or a program that vendors the graph and
    forks is not covered."""
    for fd in _HELD.values():
        with contextlib.suppress(OSError):
            os.close(fd)
    _HELD.clear()


if sys.platform != "win32":  # Windows has no fork
    os.register_at_fork(after_in_child=_drop_held)


def _held_by(lock: Path, waited: float) -> str:
    """Why a lock wait ran out, for its error: the pid the lock names, whether it is alive, the lock's age
    (CI run 48812163995: a wait past a test's cap that the log could not explain)."""
    try:
        text = lock.read_text().strip()
        age = f"age {time.time() - lock.stat().st_mtime:.1f} s"
    except OSError as e:
        return f"{lock} could not be read ({e.strerror}) after waiting {waited:.1f} s"
    holder = f"pid {text} ({'alive' if pid_alive(int(text)) else 'exited'})" if text.isdigit() else "names no holder"
    return f"{lock} is held: {holder}, {age}, after waiting {waited:.1f} s"


def _refuse_an_old_holder(path: Path) -> None:
    """An agentgraph from before the system lock takes `<file>.lock`, which this lock does not see: while one
    that names a live process is there, the two could both be in the registry (stop every run before
    upgrading). One naming a dead process is a leftover and is left alone."""
    old = path.with_name(path.name + ".lock")
    try:
        text = old.read_text().strip()
    except OSError:
        return
    if text.isdigit() and pid_alive(int(text)):
        raise RuntimeError(
            f"{old} is held by pid {text}, an agentgraph from before the system lock: stop every run before upgrading"
        )


@contextlib.contextmanager
def _locked(
    path: Path,
    wait: float = 30.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
):
    """A lock the system holds for this open file (registry-os-lock): threads and processes take turns, the
    system frees it when its holder dies, so no lock is ever judged stale and broken, and the file is never
    deleted. Its descriptor is not inherited (PEP 446), so a child started while it is held never keeps it. A
    child forked with no exec has it closed at the fork as best effort (`_drop_held`, which names the two windows
    it does not cover); product code does not fork without exec.
    The holder writes its pid at the start of the file for a waiter's error; the wait runs on `clock`."""
    _refuse_an_old_holder(path)
    lock = path.with_name(path.name + LOCK_SUFFIX)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    token = object()
    _HELD[token] = fd
    try:
        start = clock()
        while not _try_lock(fd):
            waited = clock() - start
            if waited > wait:
                raise TimeoutError(_held_by(lock, waited))
            sleep(0.01)
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"{os.getpid():<20}".encode())  # fixed width: no truncation under a held lock
            yield
        finally:
            if token in _HELD:  # not in a forked child, whose descriptor was closed at the fork
                _unlock(fd)
    finally:
        if _HELD.pop(token, None) is not None:
            os.close(fd)


class Worktrees:
    def __init__(self, repo: str | Path, state_dir: str | Path):
        self.repo = Path(_git(Path(repo), "rev-parse", "--show-toplevel"))
        self.base = self.repo / ".worktrees"
        # Out of the repo, where an implementer could forge entries for cleanup to remove (runner hardening 1.3).
        key = hashlib.sha256(str(self.repo.resolve()).encode()).hexdigest()[:16]
        self.registry = Path(state_dir, "worktrees", f"{key}.json")

    def _created(self) -> list[str]:
        return json.loads(self.registry.read_text()) if self.registry.exists() else []

    def _remember(self, path: Path) -> None:
        self.registry.parent.mkdir(parents=True, exist_ok=True)
        with _locked(self.registry):
            created = self._created()
            created.append(str(path))
            tmp = self.registry.with_name(f"{self.registry.name}.{secrets.token_hex(4)}.tmp")
            tmp.write_text(json.dumps(created, indent=1))
            os.replace(tmp, self.registry)

    def _ours(self, path: Path) -> bool:
        """Under this repo's `.worktrees/`, so cleanup may remove it whatever the registry says."""
        base, p = self.base.resolve(), path.resolve()
        return p != base and p.is_relative_to(base)

    def implementer(self, change_id: str) -> Path:
        """The implementer's worktree for a change, created (with its branch if needed) when absent."""
        if not CHANGE_ID.fullmatch(change_id):
            raise ValueError(f"bad change id {change_id!r}")
        path = self.base / change_id
        if path.exists():
            return path
        self.base.mkdir(exist_ok=True)
        has_branch = (
            subprocess.run(
                ["git", "-C", str(self.repo), "rev-parse", "--verify", "--quiet", f"refs/heads/{change_id}"],
                capture_output=True,
            ).returncode
            == 0
        )
        if has_branch:
            _git(self.repo, "worktree", "add", str(path), change_id)
        else:
            _git(self.repo, "worktree", "add", "-b", change_id, str(path))
        self._remember(path)
        return path

    def pointer_problem(self, worktree: str | Path) -> str | None:
        """Why the worktree's `.git` is not git's own pointer to this repo's admin directory for it, or None.

        An agent can edit `.git` (it is a file in its workdir). Repointed at another repository, a host
        git call there would run that repository's filters as the user (steering, verification of
        `67c5697`, item 1). Checked by reading files, so no git runs on an unchecked pointer."""
        wt = Path(worktree)
        dotgit = wt / ".git"
        if dotgit.is_symlink() or not dotgit.is_file():
            return f"{dotgit} is not git's pointer file"
        m = re.fullmatch(r"gitdir: (.+?)\r?\n?", dotgit.read_text(errors="replace"))
        if not m:
            return f"{dotgit} does not hold a gitdir line"
        target = Path(m.group(1))
        target = (target if target.is_absolute() else wt / target).resolve()
        common = Path(_git(self.repo, "rev-parse", "--git-common-dir"))
        admin = (common if common.is_absolute() else self.repo / common).resolve() / "worktrees"
        mine = dotgit.resolve()
        for d in admin.iterdir() if admin.is_dir() else []:
            back = d / "gitdir"
            if back.is_file() and Path(back.read_text().strip()).resolve() == mine:
                return None if target == d.resolve() else f"{dotgit} points at {target}, not {d}"
        return f"{wt} is not a registered worktree of {self.repo}"

    @staticmethod
    def handoff(worktree: str | Path) -> tuple[str, str]:
        """(branch, head SHA) of a worktree: what one agent passes to the next."""
        wt = Path(worktree)
        return _git(wt, "rev-parse", "--abbrev-ref", "HEAD"), _git(wt, "rev-parse", "HEAD")

    def verifier(self, sha: str, strip: bool = True) -> Path:
        """A fresh, detached, read-only checkout of exactly `sha`; with `strip`, minus agent configuration
        and instructions. The test gate's checkout keeps them: it runs the project's own tests."""
        if parse_commit(sha) is None:  # a full commit id, never a prefix (codex round 11, row 2)
            raise ValueError(f"bad sha {sha!r}")
        full = _git(self.repo, "rev-parse", "--verify", f"{sha}^{{commit}}")
        path = self.base / f"verify-{full[:12]}-{secrets.token_hex(3)}"
        self.base.mkdir(exist_ok=True)
        _git(self.repo, "worktree", "add", "--detach", str(path), full)
        self._remember(path)
        if strip:
            _strip_agent_config(path)
        _set_writable(path, False)
        return path

    @staticmethod
    def stripped(checkout: str | Path) -> list[str]:
        """The committed files a verifier checkout lacks: the agent-tool configuration removed from it."""
        out = _git(Path(checkout), "ls-files", "--deleted")
        return [line for line in out.splitlines() if line]

    def cleanup(self) -> list[str]:
        """Remove only the worktrees and checkouts this graph created. Returns what was removed."""
        removed = []
        if not self.registry.parent.is_dir():
            return removed
        with _locked(self.registry):
            for p in self._created():
                path = Path(p)
                if not self._ours(path):
                    continue  # never outside `.worktrees/`, whatever the list says (runner hardening 1.3)
                if path.exists():
                    _set_writable(path, True)
                    _git(self.repo, "worktree", "remove", "--force", str(path))
                removed.append(p)
            _git(self.repo, "worktree", "prune")
            self.registry.unlink(missing_ok=True)
        return removed
