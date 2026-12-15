"""Steering's F5, class gate-trusts-agent: no gate or check reads anything the implementer can write.

What the gates read is not a hand-kept list: a real implementer -> verifier (with a test gate) -> final
run and a job run go through the orchestrator under a Python audit hook, which records every file the
host opens, every database it connects to, every directory it lists and every process it starts (with
its working directory and any `git -C` path). The implementer's writable roots come from the
containment rules themselves (`claude_settings("edit", ...)`, scoped to its working directory).

Every read under a writable root must come from the implementer handoff, which takes the agent's work
by design and checks `.git` before any git call. Anything else fails the test, naming the read and the
code that made it. Every read must also be of a kind listed in READS, so a new read source is reviewed;
the listing is a ceiling, since which reads happen varies by Python version and OS (C53).

The claim is about agentgraph's own reads: what the gate process reads once started is left out, and
cannot be covered, by design (D3): the test gate runs the implementer's commit (its tests,
conftest and imports) as your OS user. That is why it needs `--allow-full`, and why its output reaches
the verifier as untrusted data with the exit code observed by agentgraph.
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from agentgraph.core import Node, Orchestrator
from agentgraph.core.types import RunResult
from agentgraph.runners import worktree as worktree_mod
from agentgraph.runners.cli_specs import claude_settings
from agentgraph.runners.handoff import VERDICT, ImplementerHandoff, VerifierHandoff
from agentgraph.runners.job import JobRunner
from tests.core.conftest import FnRunner, StepClock, act, drive, fast_limits

_EVENTS = {"open", "sqlite3.connect", "os.listdir", "os.scandir", "subprocess.Popen"}
_LOG: list[tuple[str, str, bool, str]] | None = None  # (event, path, in the handoff, where) while recording


# Directory listings are one kind: Python 3.12's `Path.iterdir` calls os.listdir, 3.13's os.scandir (C53).
_KIND = {"os.listdir": "list", "os.scandir": "list"}


def _argv(args) -> list[str]:
    """A process's arguments as a list. On Windows the audit event carries one command-line string (C53)."""
    if isinstance(args, (str, bytes)):
        return [w.strip('"') for w in shlex.split(os.fsdecode(args), posix=False)]
    return [os.fsdecode(a) for a in (args or [])]


def _paths(event: str, args: tuple) -> list[str]:
    if event == "subprocess.Popen":  # executable, args, cwd, env
        argv = _argv(args[1])
        cwd = os.fsdecode(args[2]) if args[2] else os.getcwd()
        out = [cwd]
        out += [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-C"]  # git -C <path>
        for word in argv[1:]:  # every argument that names a path: a script, a data file (row 2.1)
            for a in {word, word.partition("=")[2]} - {""}:
                if posixpath.isabs(a) or ntpath.isabs(a):
                    out.append(a)
                elif os.path.exists(os.path.join(cwd, a)):
                    out.append(os.path.join(cwd, a))
        return list(dict.fromkeys(out))
    target = args[0] if args else None
    return [os.fsdecode(target)] if isinstance(target, (str, bytes, os.PathLike)) else []


def _hook(event: str, args: tuple) -> None:
    if _LOG is None or event not in _EVENTS:
        return
    handoff, where, frame = False, "?", sys._getframe(1)
    while frame is not None:
        code = frame.f_code
        handoff = handoff or code.co_qualname.startswith("ImplementerHandoff.")
        if (
            where == "?"
            and f"agentgraph{os.sep}" in code.co_filename
            and f"{os.sep}tests{os.sep}" not in code.co_filename
        ):
            where = f"{Path(code.co_filename).name}:{frame.f_lineno} {code.co_qualname}"
        frame = frame.f_back
    for p in _paths(event, args):
        _LOG.append((_KIND.get(event, event), os.path.realpath(p), handoff, where))


sys.addaudithook(_hook)  # an audit hook can't be removed; it does nothing unless _LOG is a list


def writable_roots(workdir: str) -> list[str]:
    """The implementer's writable roots, from the rules it runs under: every `Edit(./...)` allow rule."""
    roots = []
    for rule in claude_settings("edit", None)["permissions"]["allow"]:
        tool, _, scope = rule.partition("(")
        if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            rel = scope.rstrip(")").removesuffix("**").removeprefix("./")
            roots.append(os.path.realpath(os.path.join(workdir, rel)))
    assert roots, "the edit rules name no writable path"
    return roots


def under(path: str, roots: list[str]) -> bool:
    return any(path == r or path.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def problems(log: list[tuple[str, str, bool, str]], roots: list[str]) -> list[str]:
    """Reads under a writable root that the handoff did not make."""
    return [f"{ev} {p} (from {where})" for ev, p, handoff, where in log if under(p, roots) and not handoff]


class Agent:
    """A stand-in agent CLI: does `fn` in its working directory and returns `action`."""

    name, permission = "agent-cli", "edit"
    unprobed = runs_agent_code = False

    def __init__(self, vendor, fn=None, action=None):
        self.vendor, self.fn, self.action, self.seen = vendor, fn, action or {"notes": "ok"}, []

    def run(self, inp, ctx):
        self.seen.append(ctx.workdir)
        if self.fn:
            self.fn(Path(ctx.workdir))
        return RunResult(dict(self.action), {"session_id": "s1"})


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.invalid")
    _git(r, "config", "user.name", "t")
    (r / "model.py").write_text("W = 1\n")
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "v1")
    return r


def _drive(orc: Orchestrator, goal: str, entry: str, under: Path) -> dict:
    """Drive a run on a scripted clock: a loaded runner cannot outlive a lease or end the run early, so the
    cap only bounds a hang. A run that does not end says what it did: its events, its calls and any lock
    left under `under` (CI run 48812163995 on 7c3d147: a run past this cap, on Windows, that no log
    explained)."""
    try:
        return dict(drive(orc, goal, entry, timeout=30))
    except TimeoutError:
        db = orc.store.db
        events = [tuple(e) for e in db.execute("SELECT agent, kind, substr(detail, 1, 300) FROM events")]
        calls = [
            tuple(r)
            for r in orc.records.db.execute("SELECT agent, attempt, outcome, substr(detail, 1, 300) FROM run_records")
        ]
        locks = {str(p): p.read_text(errors="replace").strip() for p in under.rglob("*.oslock")}
        raise AssertionError(
            f"the run did not end within 30 s: events {events}; calls {calls}; locks {locks}"
        ) from None


def _record(fn):
    global _LOG
    _LOG = []
    try:
        fn()
        return list(_LOG)
    finally:
        _LOG = None


class _Prover(VerifierHandoff):
    """The prover as it runs, its checker started through the gate's sandbox so what that reads is listed; with
    no TLC or Dafny here the checker reports `failed`, and only its verdict is stood in for, so the run reaches
    the human gate as one the checkers proved would."""

    def _prove(self, path, ctx):
        verdict, said = super()._prove(path, ctx)
        assert path is not None and verdict == "failed", (verdict, said)  # the real checker ran, and ran short
        return "proved", said


def _handoff_run(repo: Path, tmp_path: Path, sandbox=None):
    """Implementer -> prover with a test gate -> final; returns (what was read, the implementer's workdir)."""

    def write(wd: Path):
        (wd / "check.py").write_text("import model\nassert model.W == 2\n")
        (wd / "model.py").write_text("W = 2\n")

    inner = Agent("acme", write, {"send": [{"to": "verifier", "content": "check it"}]})
    checkers = tmp_path / "checkers"  # none there: outside every root, and the checker fails closed on it
    verifier = _Prover(
        Agent("other", action={"artifacts": [{"key": VERDICT, "content": "pass: W is 2"}], "final": "verified"}),
        test_command=[sys.executable, "check.py"],
        change_id="feat",
        sandbox=sandbox,
        tla_jar=str(checkers / "tla2tools.jar"),
        dafny=str(checkers / "dafny"),
    )
    nodes = [
        Node("implementer", ImplementerHandoff(inner, "feat"), "", ["verifier"], workdir=str(repo), permission="edit"),
        Node("verifier", verifier, "", can_finish=True, workdir=str(repo)),
    ]
    (tmp_path / "db").mkdir()
    row = {}

    def go():  # built inside the recording, so its database connections are listed too
        orc = Orchestrator(nodes, str(tmp_path / "db" / "m.db"), fast_limits(allow_full=True, clock=StepClock()))
        try:
            row.update(_drive(orc, "make W 2", "implementer", tmp_path))
        finally:
            orc.close()

    log = _record(go)
    # the gate is not isolated (F2), so the human decides: the run waits for them (item E)
    assert (row["status"], row["result"]) == ("awaiting_acceptance", None)
    assert inner.seen, "the implementer never ran"
    return log, inner.seen[0]


def _job_run(tmp_path: Path, implementer_workdir: str):
    """A job whose metrics a later node reads: the reward path."""
    wd = tmp_path / "jobwd"
    wd.mkdir()
    code = "import json; json.dump({'loss': 0.5}, open('metrics.json', 'w'))"
    nodes = [
        Node("job", JobRunner([sys.executable, "-c", code], "sink"), "", ["sink"], workdir=str(wd)),
        Node("sink", FnRunner(lambda i, c: act(final=i.inbox[-1]["content"])), "", can_finish=True),
    ]
    (tmp_path / "jdb").mkdir()
    row = {}

    def go():
        limits = fast_limits(allow_full=True, clock=StepClock())  # a job runs code
        orc = Orchestrator(nodes, str(tmp_path / "jdb" / "m.db"), limits)
        try:
            row.update(_drive(orc, "train", "job", tmp_path))
        finally:
            orc.close()

    log = _record(go)
    assert row["status"] == "ungated" and "loss" in row["result"], row
    return log


def test_no_gate_reads_what_the_implementer_can_write(repo, tmp_path):
    log, workdir = _handoff_run(repo, tmp_path)
    roots = writable_roots(workdir)
    assert roots == [os.path.realpath(workdir)]  # Edit(./**): the whole worktree, nothing else
    assert problems(log, roots) == []
    log += _job_run(tmp_path, workdir)
    assert problems(log, roots) == []
    # What was read, by place: a new kind of read shows up here and is reviewed.
    places = {
        "state": os.path.realpath(tmp_path / "db"),
        "job-state": os.path.realpath(tmp_path / "jdb"),
        "job-workdir": os.path.realpath(tmp_path / "jobwd"),
        "implementer-worktree": os.path.realpath(workdir),
        "verifier-checkout": os.path.realpath(repo / ".worktrees"),
        "repo": os.path.realpath(repo),
    }

    def place(p: str) -> str:
        return next((name for name, root in places.items() if under(p, [root])), "elsewhere")

    seen = {(ev, place(p), handoff) for ev, p, handoff, _ in log if place(p) != "elsewhere"}
    # Every read is of a reviewed kind; which of them happen varies by Python version and OS (C53), so the
    # listing is a ceiling, and the reads every run must make keep the check from passing on an empty log.
    assert seen <= READS, sorted(seen - READS)
    assert seen >= ALWAYS, sorted(ALWAYS - seen)


def test_the_sandboxed_gate_adds_no_host_read_beyond_the_listed_ones(repo, tmp_path):
    """Gate isolation 3.3 (D4 point 3): through the podman backend, agentgraph's own reads on the host are
    still only the listed kinds, none under the implementer's roots: it copies the fresh verifier checkout
    and hands the copy to the engine. The engine is a stand-in here (no podman in this container); what
    the container itself can reach is the probe's question, answered on the hosted runner."""
    from agentgraph.runners.procs import ProcResult
    from agentgraph.runners.sandbox import PodmanSandbox

    box = PodmanSandbox(call=lambda argv: (0, ""), run=lambda argv, **kw: ProcResult(0, "", "", 0.0))
    log, workdir = _handoff_run(repo, tmp_path, sandbox=box)
    roots = writable_roots(workdir)
    assert problems(log, roots) == []
    places = {
        "state": os.path.realpath(tmp_path / "db"),
        "implementer-worktree": os.path.realpath(workdir),
        "verifier-checkout": os.path.realpath(repo / ".worktrees"),
        "repo": os.path.realpath(repo),
    }
    seen = {
        (ev, name, handoff)
        for ev, p, handoff, _ in log
        for name, root in places.items()
        if under(p, [root]) and next(n for n, r in places.items() if under(p, [r])) == name
    }
    assert seen <= READS, sorted(seen - READS)
    copied = [
        p for ev, p, _, where in log if where.startswith("sandbox.py") and under(p, [places["verifier-checkout"]])
    ]
    assert copied, "the gate's copy was not taken from the fresh checkout"


# (event, place, made by the implementer handoff). Reviewed: every read of the implementer's worktree is
# the handoff taking its work; the gates read the state directory, the repo's refs and a fresh checkout.
READS = {
    # The orchestrator: the mailbox and run records (databases), the console token, the worktree registry
    # and job records, all in the state directory next to the database. No agent's workdir is in it.
    ("sqlite3.connect", "state", False),
    ("sqlite3.connect", "job-state", False),
    ("open", "state", False),
    ("open", "job-state", False),
    # The implementer handoff, taking the agent's work by design: it reads the worktree's `.git` and git's
    # admin entry for it (the pointer check), then runs git there; the agent's own edits show here too.
    ("open", "implementer-worktree", True),
    ("subprocess.Popen", "implementer-worktree", True),
    ("open", "repo", True),
    ("list", "repo", True),
    ("subprocess.Popen", "repo", True),
    ("open", "state", True),  # the registry, for the worktree it creates
    # The verifier: the branch head in the repo, then a fresh checkout of the handed-off commit, where the
    # test gate and `rev-parse HEAD` run and agent config is stripped. No implementer worktree.
    ("subprocess.Popen", "repo", False),
    ("subprocess.Popen", "verifier-checkout", False),
    ("list", "verifier-checkout", False),
    # The pointer check before that `rev-parse HEAD`: the checkout's `.git` and git's admin entry for it.
    ("open", "verifier-checkout", False),
    ("open", "repo", False),
    ("list", "repo", False),
    # The job: its command and its metrics.json, in the job's own workdir.
    ("subprocess.Popen", "job-workdir", False),
    ("open", "job-workdir", False),
}

# Made on every OS and Python version: the run records, and the test gate started in the fresh checkout.
ALWAYS = {("sqlite3.connect", "state", False), ("subprocess.Popen", "verifier-checkout", False)}


def test_the_listing_fails_on_a_gate_that_runs_in_the_implementers_worktree(repo, tmp_path, monkeypatch):
    """The original mistake of this class: verify in the implementer's worktree instead of a fresh checkout
    of the handed-off commit. Its test gate then runs, and `rev-parse HEAD` reads, what the agent can edit."""
    real = worktree_mod.Worktrees.verifier

    def in_the_implementers_worktree(self, sha, strip=True):
        real(self, sha, strip=strip)  # still made, so nothing else changes
        return self.base / "feat"

    monkeypatch.setattr(worktree_mod.Worktrees, "verifier", in_the_implementers_worktree)
    log, workdir = _handoff_run(repo, tmp_path)
    found = problems(log, writable_roots(workdir))
    assert any(p.startswith("subprocess.Popen") for p in found), found


def test_a_path_given_to_a_child_is_found_in_either_form_of_a_process_event(tmp_path):
    """Codex's whole-PR read of PR 5, row 2.1: only a child's working directory and `git -C` were recorded, so
    `python /implementer/worktree/scorer.py` started from a trusted directory was never seen. Every argument
    that names a path is recorded: an absolute one, the value of `--opt=path`, and a relative one that exists
    from the child's working directory, in either form of the event."""
    (tmp_path / "scorer.py").write_text("")
    posix = ("py", ["py", "/w/impl/scorer.py", "--data=/w/impl/d.csv", "-m", "pytest"], "/trusted", None)
    windows = ("py", 'py "C:\\w x\\impl\\scorer.py" -q', "C:\\trusted", None)
    relative = ("py", ["py", "scorer.py", "not-a-file"], str(tmp_path), None)
    assert {"/w/impl/scorer.py", "/w/impl/d.csv"} <= set(_paths("subprocess.Popen", posix))
    assert "C:\\w x\\impl\\scorer.py" in _paths("subprocess.Popen", windows)
    got = _paths("subprocess.Popen", relative)
    assert str(tmp_path / "scorer.py") in got and not any(p.endswith("not-a-file") for p in got)


def test_a_git_path_is_found_in_either_form_of_a_process_event():
    """C53: on Windows the audit event carries one command-line string, so `-C <path>` was never found."""
    posix = ("git", ["git", "-C", "/w/feat", "rev-parse", "HEAD"], "/w", None)
    windows = ("git", 'git -C "C:\\w x\\feat" rev-parse HEAD', None, None)
    assert _paths("subprocess.Popen", posix) == ["/w", "/w/feat"]
    assert _paths("subprocess.Popen", windows)[1:] == ["C:\\w x\\feat"]
