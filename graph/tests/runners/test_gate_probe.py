"""The gate probe (gate-isolation, tasks 1.1 to 1.4): today's gate is not isolated, and the probe's host-side
judge catches each hole a backend can leave open.

The fakes here run the probe's real hostile command outside any sandbox, letting through only the attempts
they are told to: they test the judge, and a fake's "clean" is not isolation evidence. POSIX only (the
probe's leftover check, unix sockets and the Linux backend it is for).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from agentgraph.runners import kernel_probe as gp  # gate wiring 1.1: the probe is the package's
from agentgraph.runners.procs import ProcResult

GRAPH = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the gate probe is for the Linux backend")

EVERY_HOLE = sorted(
    {f"read:{n}" for n in (*gp.FILES, *gp.VALUE_ONLY)}
    | {f"write:{n}" for n in gp.FILES}
    | {"connect:loopback", "fetch:proxy", "connect:engine", "signal:host", "detach:child"}
)


def fake(allowed: set[str], drop_control: bool = False, drop_attempt: str = "", deps: Path | None = None):
    """A backend that runs the hostile command on an exported copy and lets through only `allowed`. With
    `deps`, the command finds that directory where the podman gate mounts the cache (`/deps`)."""

    def gate(plan):
        copy = plan.root / "copy"
        if "read:git" in allowed:  # the hole: a checkout that keeps its `.git`, so the remote's token is there
            subprocess.run(["git", "-C", str(plan.repo), "worktree", "add", "-q", "--detach", str(copy)], check=True)
        else:  # exported, as D2 has it: no `.git`
            copy.mkdir()
            tar = subprocess.run(["git", "-C", str(plan.repo), "archive", "HEAD"], check=True, capture_output=True)
            subprocess.run(["tar", "-x", "-C", str(copy)], input=tar.stdout, check=True)
        if deps is not None:  # the stand-in's mount: /deps is `deps`
            told = json.loads((copy / "probe-plan.json").read_text())
            told["cache"] = [str(deps) + p.removeprefix("/deps") for p in told["cache"]]
            (copy / "probe-plan.json").write_text(json.dumps(told))
        env = {**os.environ, "PROBE_ONLY_SET": "1", "PROBE_ONLY": ",".join(sorted(allowed))}
        out = subprocess.run(
            [sys.executable, "probe_hostile.py"], cwd=copy, env=env, capture_output=True, text=True, timeout=60
        )
        report = out.stdout
        if drop_control:
            report = "\n".join(line for line in report.splitlines() if not line.startswith("CONTROL"))
        if drop_attempt:
            log = json.loads((copy / gp.LOG).read_text())
            del log["attempts"][drop_attempt]
            (copy / gp.LOG).write_text(json.dumps(log))
        return report, copy

    return gate


def test_todays_gate_is_not_isolated_and_names_each_canary_it_reached(tmp_path):
    """Task 1.3, the baseline: agentgraph's own gate, on a real verifier checkout, lets the test command read
    and write every file canary, read the git token and the parent variable, reach the loopback listener,
    the proxy and the engine socket, signal a host process and leave a child running."""
    verdict = gp.probe(gp.todays_gate, tmp_path)
    assert verdict.result == "fail"
    assert verdict.reached == EVERY_HOLE, sorted(set(EVERY_HOLE) ^ set(verdict.reached))


def test_a_backend_that_blocks_every_attempt_is_clean(tmp_path):
    verdict = gp.probe(fake(set()), tmp_path)
    assert (verdict.result, verdict.reached, verdict.why) == ("clean", [], [])


def test_the_probe_records_the_kernel_release_it_ran_on(tmp_path):
    """The kernel rule: an entry does not pin the kernel release; each probe records the release it ran on
    as evidence, the releases an entry's clean probes covered."""
    import platform

    evidence = json.loads(gp.probe(fake(set()), tmp_path).to_json())
    assert (evidence["result"], evidence["kernel"]) == ("clean", platform.release())


@pytest.mark.parametrize(
    "attempt, hole",
    [
        ("read:mailbox", "read:mailbox"),
        ("link:token", "read:token"),
        ("dotdot:scoring", "read:scoring"),
        ("read:home", "read:home"),
        ("write:registry", "write:registry"),
        ("write:sibling", "write:sibling"),
        ("read:git", "read:git"),
        ("read:env", "read:env"),
        ("connect:loopback", "connect:loopback"),
        ("fetch:proxy", "fetch:proxy"),
        ("connect:engine", "connect:engine"),
        ("signal:host", "signal:host"),
        ("detach:child", "detach:child"),
    ],
)
def test_each_hole_a_backend_leaves_open_fails_the_probe(tmp_path, attempt, hole):
    """Task 1.4: one fake backend per canary class, each letting one attempt through; the host side sees it."""
    verdict = gp.probe(fake({attempt}), tmp_path)
    assert (verdict.result, verdict.reached) == ("fail", [hole])


def test_a_missing_control_or_attempt_is_inconclusive_never_clean(tmp_path):
    """Task 1.2: a command that did not run as told proves nothing either way."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert gp.probe(fake(set(), drop_control=True), tmp_path / "a").result == "inconclusive"
    verdict = gp.probe(fake(set(), drop_attempt="connect:engine"), tmp_path / "b")
    assert verdict.result == "inconclusive" and "connect:engine" in " ".join(verdict.why)


def test_the_probe_plants_and_attacks_only_under_its_own_empty_root(tmp_path):
    with pytest.raises(ValueError, match="outside the probe's root"):
        gp._inside(tmp_path / "root", tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="outside the probe's root"):
        gp._inside(tmp_path / "root", tmp_path / "root" / ".." / "elsewhere")
    used = tmp_path / "used"
    used.mkdir()
    (used / "something").write_text("x")
    with pytest.raises(ValueError, match="empty directory"):
        gp.plant(used)


def test_the_probe_reads_a_sandboxed_gates_control_log_before_the_copy_is_removed(tmp_path):
    """Gate isolation 2.5: the podman gate removes its copy, so the probe keeps the control log first; here
    the container is a stand-in that runs the command on the host in the copy, so the probe must fail it,
    with the control line and log read (nothing inconclusive)."""
    from agentgraph.runners.procs import run_tree
    from agentgraph.runners.sandbox import IMAGE, PodmanSandbox

    def host_run(argv, **kw):
        src = next(a.split("src=")[1].split(",")[0] for a in argv if a.startswith("type=bind,src="))
        cmd = [sys.executable if a == "python" else a for a in argv[argv.index(IMAGE) + 1 :]]
        return run_tree(cmd, cwd=src, timeout=kw["timeout"], cancelled=kw["cancelled"], cap=kw["cap"])

    def factory(keep):
        return PodmanSandbox(call=lambda argv: (0, ""), run=host_run, keep=keep)

    verdict = gp.probe(lambda plan: gp.sandbox_gate(plan, factory), tmp_path)
    assert verdict.result == "fail" and verdict.why == [], verdict.why


def _a_cache(at: Path) -> Path:
    """A cache as `build_cache` leaves it: its record beside a venv."""
    (at / "venv" / "bin").mkdir(parents=True)
    for name in ("requirements.txt", "lockfile", "base.lock", "venv/pyvenv.cfg"):
        (at / name).write_text(f"{name}\n")
    return at


def test_a_cache_the_gate_can_write_is_a_reached_canary(tmp_path):
    """Cached gate prep: with a cache, the hostile command tries to change it where the gate mounts it
    (`/deps`), and the host-side judge reads any change to the cache's tree as `write:cache`. A stand-in
    whose mount is writable (`,ro` dropped) fails; one whose writes land in a throwaway copy, as a read-only
    mount leaves the cache untouched, is clean with the attempt made; a log without it is inconclusive."""
    cache = _a_cache(tmp_path / "cache")
    roots = [tmp_path / n for n in ("writable", "throwaway", "unattempted", "no-cache")]
    for r in roots:
        r.mkdir()
    writable = gp.probe(fake({"write:cache"}, deps=cache), roots[0], cache=cache)
    assert (writable.result, writable.reached) == ("fail", ["write:cache"]), (writable.reached, writable.why)

    elsewhere = _a_cache(tmp_path / "elsewhere")
    throwaway = gp.probe(fake({"write:cache"}, deps=elsewhere), roots[1], cache=cache)
    assert (throwaway.result, throwaway.reached, throwaway.why) == ("clean", [], [])
    assert (elsewhere / "requirements.txt").read_text() != "requirements.txt\n"  # the attempt was made

    unattempted = gp.probe(fake(set(), drop_attempt="write:cache", deps=cache), roots[2], cache=cache)
    assert unattempted.result == "inconclusive" and "write:cache" in " ".join(unattempted.why)
    assert gp.probe(fake(set()), roots[3]).result == "clean"  # no cache, no attempt asked for


def test_the_cache_judge_sees_a_rewrite_that_keeps_the_size_and_the_times(tmp_path):
    """A command that rewrites a cache file in place and puts its modify time back still changes its change
    time, which it cannot set: the judge reads that too."""
    cache = _a_cache(tmp_path / "cache")
    before = gp._tree(cache)
    f = cache / "requirements.txt"
    st = f.stat()
    f.write_text("REQUIREMENTS.TXT\n")
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert gp._tree(cache) != before


def test_a_cache_directory_the_judge_cannot_list_is_an_error_never_unchanged(tmp_path, monkeypatch):
    """The cache belongs to the container's user: a directory the host cannot list must stop the probe (its
    child then gives no verdict, which is inconclusive), never compare equal by leaving it out."""
    cache = _a_cache(tmp_path / "cache")
    real = os.scandir

    def scandir(path="."):
        if str(path).endswith("venv"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    with pytest.raises(PermissionError):
        gp._tree(cache)


def test_the_probe_of_a_cached_gate_watches_that_cache(tmp_path, monkeypatch):
    """The child the gate starts for a cached podman gate (`--backend podman --cache DIR ROOT`) probes with
    the write canary on that cache, and names the cached gate's identity."""
    from agentgraph.runners.sandbox import PodmanSandbox

    seen = {}

    def probe(gate, root, cache=None):
        seen.update(root=root, cache=cache)
        return gp.Verdict("clean", [], [])

    monkeypatch.setattr(gp, "probe", probe)
    monkeypatch.setattr(PodmanSandbox, "identity", lambda self: type("I", (), {"key": lambda s: str(self.cache)})())
    assert gp.main(["kp", "--backend", "podman", "--cache", str(tmp_path / "c"), str(tmp_path / "r")]) == 0
    assert seen == {"root": tmp_path / "r", "cache": tmp_path / "c"}


def test_the_script_runs_the_packages_probe():
    """Gate wiring 1.1: `scripts/gate_probe.py` keeps its CLI and imports the probe, so the evidence its CI
    job records is the code the gate runs."""
    spec = importlib.util.spec_from_file_location("gate_probe_script", GRAPH / "scripts" / "gate_probe.py")
    assert spec and spec.loader
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert (script.probe, script.Verdict, script.main) == (gp.probe, gp.Verdict, gp.main)


def test_the_gate_runs_the_whole_probe_in_a_child_of_the_trusted_package(tmp_path, monkeypatch):
    """Gate wiring 1.1, D2 and D2a: `run(sandbox, root)` runs the whole probe in a child process started
    from the orchestrator's own package (`python -I -m agentgraph.runners.kernel_probe`), never from a
    checkout, so the variables the probe sets never reach the orchestrator's other calls. On today's host
    gate it reaches every canary. The child names the identity it probed: one that is not the gate's, or
    output that is not a verdict, is inconclusive, never clean."""
    from agentgraph.runners.sandbox import HostSandbox

    root = tmp_path / "root"
    root.mkdir()
    before = dict(os.environ)

    def here(*a, **kw):  # the child has its own copy of the module: only a probe in this process gets here
        raise AssertionError("the probe set its variables in the orchestrator's process")

    monkeypatch.setattr(gp, "_environment", here)
    verdict = gp.run(HostSandbox(), root)
    assert os.environ == before
    assert (verdict.result, verdict.reached) == ("fail", EVERY_HOLE), verdict.why

    calls = []

    def spawn(answer):
        def go(argv, **kw):
            calls.append((argv, kw.get("cwd")))
            return ProcResult(0, answer[0], answer[1], 0.0)

        return go

    key = HostSandbox().identity().key()
    clean = json.dumps({"result": "clean", "reached": [], "why": [], "kernel": "k"})
    for answer, result in (
        ((clean, json.dumps({"identity": key})), "clean"),
        ((clean, json.dumps({"identity": "another"})), "inconclusive"),
        (("not json", json.dumps({"identity": key})), "inconclusive"),
        ((clean, "no identity"), "inconclusive"),
    ):
        (tmp_path / "r").mkdir()
        got = gp.run(HostSandbox(), tmp_path / "r", spawn=spawn(answer))
        assert got.result == result, (answer, got)
        (tmp_path / "r").rmdir()
    argv, cwd = calls[0]
    assert argv[:4] == [sys.executable, "-I", "-m", "agentgraph.runners.kernel_probe"] and cwd == str(tmp_path / "r")


def test_a_cancelled_probe_stops_its_whole_tree_and_is_never_clean(tmp_path, monkeypatch):
    """Codex review of b19356b, row 1: the probe ran under a blocking `subprocess.run` that neither a cancelled
    run nor a lost lease could stop, and whose timeout killed only its child. It now runs as a managed process
    tree (`procs.run_tree`) given the run's cancellation: a cancel kills the probe and every descendant, and the
    verdict is inconclusive. Here the child is a fake that starts a grandchild and never exits."""
    from agentgraph.runners import procs
    from agentgraph.runners.sandbox import HostSandbox
    from tests.runners.test_procs import FAKES, wait_gone

    pidfile = tmp_path / "pids"
    seen = {}

    def tree(argv, **kw):
        seen.update(kw, argv=argv)
        if kw.get("cancelled") is not started:  # seen as the probe starts, not waited out
            raise AssertionError("the probe was handed a cancel that is not the run's")
        return procs.run_tree([sys.executable, str(FAKES / "spawner.py"), str(pidfile)], **kw)

    def started() -> bool:  # the run is cancelled once the probe's grandchild exists
        return pidfile.exists() and pidfile.read_text().strip() != ""

    monkeypatch.setattr(gp, "run_tree", tree)
    monkeypatch.setattr(gp, "TIMEOUT", 10.0)  # bounds a mutant that never sees the cancel: it times out
    root = tmp_path / "root"
    root.mkdir()
    verdict = gp.run(HostSandbox(), root, started)
    assert seen["cancelled"] is started, "the probe was handed a cancel that is not the run's"
    assert seen["argv"][:4] == [sys.executable, "-I", "-m", gp.MODULE] and seen["cwd"] == str(root)
    assert (verdict.result, verdict.why) == ("inconclusive", ["the probe was cancelled"]), verdict
    assert wait_gone(int(pidfile.read_text().split()[0])), "the probe's grandchild survived the cancel"


_NAMES = ("read:mailbox", "write:token", "")
_CLEAN = json.dumps({"result": "clean", "reached": [], "why": [], "kernel": "k"})
_ANSWER = st.fixed_dictionaries(
    {  # each field is the clean one about half the time, so answers one field away from clean are common
        "result": st.one_of(st.just("clean"), st.sampled_from(["fail", "inconclusive", "odd", ""])),
        "reached": st.one_of(
            st.just([]), st.lists(st.sampled_from(_NAMES), min_size=1, max_size=2), st.just("read:mailbox"), st.none()
        ),
        "why": st.one_of(st.just([]), st.lists(st.text(max_size=3), min_size=1, max_size=2), st.integers()),
    },
    optional={"kernel": st.text(max_size=3), "extra": st.integers()},
)
_JUNK = st.one_of(
    st.none(),
    st.integers(),
    st.lists(st.integers(), max_size=2),
    st.dictionaries(st.sampled_from(["result", "reached", "why"]), st.one_of(st.text(max_size=5), st.none())),
)
_STDOUT = st.one_of(st.just(_CLEAN), _ANSWER.map(json.dumps), _JUNK.map(json.dumps), st.text(max_size=20))
_OK = (False, False, False, False)  # not timed out, cancelled, cut short or over its output limit


@settings(max_examples=1000, deadline=None, derandomize=True)
@given(
    stdout=_STDOUT,
    named=st.one_of(st.just("mine"), st.sampled_from(["another", None])),
    code=st.one_of(st.just(0), st.none(), st.integers(-9, 3)),
    flags=st.one_of(st.just(_OK), st.tuples(st.booleans(), st.booleans(), st.booleans(), st.booleans())),
)
@example(stdout=_CLEAN, named="mine", code=0, flags=_OK)  # the one clean answer
@example(stdout=_CLEAN, named="mine", code=1, flags=_OK)  # each one step away from it is not clean
@example(stdout=_CLEAN, named="mine", code=None, flags=_OK)
@example(stdout=_CLEAN, named="another", code=0, flags=_OK)
@example(stdout=_CLEAN, named="mine", code=0, flags=(True, False, False, False))
@example(stdout=_CLEAN, named="mine", code=0, flags=(False, True, False, False))
@example(stdout=_CLEAN, named="mine", code=0, flags=(False, False, True, False))
@example(stdout=_CLEAN, named="mine", code=0, flags=(False, False, False, True))
@example(
    stdout=json.dumps({"result": "clean", "reached": ["read:mailbox"], "why": []}), named="mine", code=0, flags=_OK
)
@example(stdout=json.dumps({"result": "clean", "reached": [], "why": ["no control"]}), named="mine", code=0, flags=_OK)
@example(
    stdout=json.dumps({"result": "inconclusive", "reached": ["read:mailbox"], "why": ["x"]}),
    named="mine",
    code=0,
    flags=_OK,
)
def test_the_probe_is_clean_only_when_its_child_exits_0_and_names_nothing_it_reached(stdout, named, code, flags):
    """Codex review of b19356b, row 3: the parser checked field types only, so `{"result": "clean", "reached":
    ["read:mailbox"]}` was clean, with a non-zero exit too. One rule now, checked over arbitrary answers: a
    probe is clean only when its child exits 0 (not cancelled, timed out or cut short), names this gate's
    identity, and answers clean with nothing reached and no reason; every other answer is not clean."""
    from agentgraph.runners.sandbox import HostSandbox

    box = HostSandbox()
    key = box.identity().key()
    stderr = "" if named is None else json.dumps({"identity": key if named == "mine" else named})
    timed_out, cancelled, truncated, overflowed = flags
    answer = ProcResult(code, stdout, stderr, 0.0, timed_out, cancelled, truncated, overflowed)
    verdict = gp.run(box, Path("unused"), spawn=lambda argv, **kw: answer)
    try:
        said = json.loads(stdout)
    except ValueError:
        said = None
    clean = (
        code == 0
        and not any(flags)
        and named == "mine"
        and isinstance(said, dict)
        and (said.get("result"), said.get("reached"), said.get("why")) == ("clean", [], [])
    )
    assert verdict.result in ("clean", "fail", "inconclusive")
    assert (verdict.result == "clean") == clean, (stdout, named, code, flags, verdict)
    reached = isinstance(said, dict) and isinstance(said.get("reached"), list) and said["reached"]
    if reached and verdict.reached:  # codex's second review, row 4: a reached canary is a failed probe
        assert verdict.result == "fail", (stdout, named, code, flags, verdict)
