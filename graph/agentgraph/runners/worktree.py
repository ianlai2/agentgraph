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
from pathlib import Path

from agentgraph.core.types import parse_commit

from .env import redact
from .procs import pid_alive, remove_file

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
    for dirpath, dirnames, filenames in os.walk(root):  # Windows: no descriptor-based change (a gap line)
        dirnames[:] = [d for d in dirnames if d != ".git" and not _link_dir(Path(dirpath, d))]
        for name in filenames:
            p = Path(dirpath, name)
            st = os.lstat(p)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:  # a link, or a file with a name elsewhere:
                continue  # changing it would change a file outside the checkout (checklist item 29)
            p.chmod(_mode(st.st_mode, writable))


def _strip_agent_config(root: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for name in [d for d in dirnames if d.casefold() in _STRIP]:
            shutil.rmtree(Path(dirpath, name))
            dirnames.remove(name)
        for name in filenames:
            if name.casefold() in _STRIP:
                Path(dirpath, name).unlink()


def _holder_gone(lock: Path, stale: float) -> bool:
    """The lock's holder has exited: a lock names its holder's pid (item E: breaking a lock by its age alone
    let a second process in beside a slow holder). A lock with no readable pid, from a holder that died
    between taking it and naming itself, is broken once it is `stale` seconds old."""
    try:
        text = lock.read_text().strip()
        age = time.time() - lock.stat().st_mtime
    except OSError:
        return False  # gone already, or unreadable: try to take it again
    if text.isdigit():
        return not pid_alive(int(text))
    return age > stale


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


DELETE_PENDING_REFUSES = sys.platform == "win32"  # creating a file still being deleted fails with EACCES


@contextlib.contextmanager
def _locked(path: Path, wait: float = 30.0, stale: float = 30.0):
    """A lock file next to `path`, taken with O_EXCL, so threads and processes take turns. It holds the
    holder's pid, and is broken only when that process has exited."""
    lock = path.with_name(path.name + ".lock")
    start = time.monotonic()
    deadline = start + wait
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except PermissionError:
            if not DELETE_PENDING_REFUSES:
                raise
            # Windows: the holder deleted the lock while a waiter still had it open, so it is "delete
            # pending" and creating it is refused with EACCES: it is still taken (C75)
            if time.monotonic() > deadline:
                waited = time.monotonic() - start
                raise TimeoutError(f"{lock} is still being deleted after waiting {waited:.1f} s") from None
            time.sleep(0.01)
            continue
        except FileExistsError:
            if _holder_gone(lock, stale):
                with contextlib.suppress(OSError):
                    lock.unlink()
                continue
            if time.monotonic() > deadline:
                raise TimeoutError(_held_by(lock, time.monotonic() - start)) from None
            time.sleep(0.01)
            continue
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        break
    try:
        yield
    finally:
        remove_file(lock)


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
