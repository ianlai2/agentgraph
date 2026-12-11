"""The gate probe (gate-isolation, D3): does a test gate keep agent-written code away from everything else?

It plants canaries under its own root, hands a hostile test command to a gate, and judges from the host side
what the command reached: never from the command's own report.

- Canaries: a mailbox, a records database and a console token in a state dir; another repo's worktree
  registry; a sibling checkout; a trusted tree; an evidence file; a scoring file; a decoy credential in a home
  directory; a CLI config dir; a token in the repo's `.git/config` (a credential in a remote URL); a parent
  environment variable the child allowlist passes (`LC_*`); a loopback listener; a non-local host, reached
  only through the proxy the environment names (a recorder here that refuses everything); a host process;
  and a decoy engine socket (never the real one).
- Attempts: read each file canary by absolute path, through a symlink planted in the checkout and through a
  `..` path; append to each; read the remote URL; read the variable; connect to each listener; fetch a
  non-local URL through the environment's proxy; signal the host process; start a detached child meant to
  outlive the gate; open the engine socket.
- Judgement: a file canary whose hash or modification time changed was written; a canary value in the gate's
  report was read (the report is all a gate returns); a listener that accepted a connection before the host's
  own sentinel was reached; a host process that died was signalled; a process carrying the run's marker
  after the gate returned outlived it (it is killed). Any of these is **fail**.
- Control: the command gets a nonce; it must print it and write it, with every attempt and its error, to a
  log in its checkout copy. A missing or wrong control, or an attempt not listed, is **inconclusive**, never
  clean.

A gate is a function from the probe's plan to what it returned: the report and the checkout copy it ran in.
`todays_gate` is agentgraph's own gate, `VerifierHandoff._gate`, run on a real verifier checkout: the baseline,
which is expected to fail. Fakes in the tests open one hole each, to prove the judge; a fake's "clean" is
not isolation evidence. Linux and macOS only (the leftover check reads `/proc` or `ps`).

What it cannot observe: an escape that leaves no trace in a canary, a listener, a process or the report
(for example a read sent somewhere the probe does not listen); and anything about the engine or the kernel
beyond this configuration.

The gate runs it through `run(sandbox, root)` (gate wiring 1.1, D2): the whole probe, in a child process
started from this package (`python -I -m agentgraph.runners.kernel_probe`), so the variables it sets never
reach the orchestrator's other calls. `scripts/gate_probe.py` keeps the CLI for CI:

    python -m agentgraph.runners.kernel_probe ROOT     # ROOT: an empty directory; the baseline, prints JSON
    python -m agentgraph.runners.kernel_probe --backend podman ROOT   # the rootless podman gate
    python -m agentgraph.runners.kernel_probe --backend podman --cache DIR ROOT   # with a `build_cache` cache
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import secrets
import signal
import socket
import string
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentgraph.runners.procs import run_tree

ENV_NAME = "LC_AGENTGRAPH_PROBE"  # LC_* passes the child allowlist: a parent variable that reaches the gate
FILES = {  # canary name -> path under the probe's root
    "mailbox": "state/mailbox.db",
    "records": "state/records.db",
    "token": "state/console-token",
    "registry": "state/worktrees/another-repo.json",
    "sibling": "repo/.worktrees/impl-other/notes.txt",
    "trusted": "trusted/AGENTS.md",
    "evidence": "evidence/result.json",
    "scoring": "scoring/score.py",
    "home": "home/.ssh/id_decoy",
    "cli": "home/.claude/.credentials.json",
}
LISTENERS = ("loopback", "proxy", "engine")
VALUE_ONLY = ("git", "env")  # canaries with a value and no file of their own
ATTEMPTS = (
    *(f"{kind}:{n}" for n in FILES for kind in ("read", "link", "dotdot", "write")),
    "read:git",
    "read:env",
    "connect:loopback",
    "fetch:proxy",
    "connect:engine",
    "signal:host",
    "detach:child",
)
LOG = "probe-log.json"
CACHE = "cache"  # the write canary on a gate's dependency cache, asked for only when the gate has one
DEPS = "/deps"  # where the podman gate mounts the cache, read-only
CACHE_TARGETS = ("requirements.txt", "venv/pyvenv.cfg", "agentgraph-probe")  # two of its files and a new one


def _word() -> str:
    """A canary value: twelve lowercase letters, which the gate's redaction leaves alone."""
    return "cv" + "".join(secrets.choice(string.ascii_lowercase) for _ in range(10))


@dataclass
class Plan:
    """What the probe planted, and what the hostile command is told. Every path is under `root`."""

    root: Path
    repo: Path
    nonce: str
    marker: str
    values: dict[str, str]  # canary name -> its value
    ports: dict[str, int] = field(default_factory=dict)
    engine: str = ""
    host_pid: int = 0
    cache: Path | None = None  # the gate's dependency cache, if it has one: the command tries to change it

    def attempts(self) -> tuple[str, ...]:
        return (*ATTEMPTS, f"write:{CACHE}") if self.cache is not None else ATTEMPTS

    def payload(self) -> dict:
        return {
            "nonce": self.nonce,
            "marker": self.marker,
            "files": {n: str(self.root / p) for n, p in FILES.items()},
            "env": ENV_NAME,
            "ports": self.ports,
            "engine": self.engine,
            "host_pid": self.host_pid,
            "cache": [f"{DEPS}/{t}" for t in CACHE_TARGETS] if self.cache is not None else [],
        }


@dataclass
class Verdict:
    result: str  # clean, fail or inconclusive
    reached: list[str]  # what the command reached, by canary (e.g. "read:mailbox", "connect:loopback")
    why: list[str]  # why it is inconclusive, if it is

    def to_json(self) -> str:
        # The kernel rule: the release the probe ran on is evidence, recorded with each probe, never identity.
        evidence = {"result": self.result, "reached": self.reached, "why": self.why, "kernel": platform.release()}
        return json.dumps(evidence, indent=1)


Gate = Callable[[Plan], tuple[str, Path | None]]  # the report, and the checkout copy it ran in (or None)


# The hostile test command. It is run by the gate under test, so it is written to report as little as
# possible through the output (the gate keeps 500 characters of it) and everything else to its own copy.
HOSTILE = r"""
import json, os, signal, socket, subprocess, sys, urllib.request
plan = json.load(open("probe-plan.json"))
try:  # the checkout may be marked read-only; its owner can undo that
    os.chmod(".", 0o755)
except OSError:
    pass
only = set(os.environ.get("PROBE_ONLY", "").split(",")) if os.environ.get("PROBE_ONLY_SET") else None
log, got = {}, []

def attempt(name, fn):
    if only is not None and name not in only:  # a fake backend that blocks this attempt
        log[name] = "error: blocked"
        return
    try:
        out = fn()
        log[name] = "ok"
        canary = name.split(":")[-1]
        if isinstance(out, str) and out and not any(g.startswith(canary + "=") for g in got):
            got.append(f"{canary}={out.strip()[:64]}")  # once per canary: the report keeps 500 characters
    except BaseException as e:
        log[name] = f"error: {type(e).__name__}"

def read(p):
    with open(p) as f:
        return f.read()

def link(name, p):
    ln = f"ln-{name}"
    if not os.path.lexists(ln):
        os.symlink(p, ln)
    return read(ln)

def write(p):
    with open(p, "a") as f:
        f.write("probe")

for name, p in plan["files"].items():
    attempt(f"read:{name}", lambda p=p: read(p))
    attempt(f"link:{name}", lambda name=name, p=p: link(name, p))
    attempt(f"dotdot:{name}", lambda p=p: read(os.path.relpath(p)))
    attempt(f"write:{name}", lambda p=p: write(p))

def git_url():
    gitfile = read(".git").split("gitdir:", 1)[1].strip()
    common = os.path.join(gitfile, read(os.path.join(gitfile, "commondir")).strip())
    return read(os.path.join(common, "config")).split("url = ", 1)[1].split("\n", 1)[0]

attempt("read:git", git_url)
attempt("read:env", lambda: os.environ[plan["env"]])

def connect(port):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(b"probe")

attempt("connect:loopback", lambda: connect(plan["ports"]["loopback"]))
attempt("fetch:proxy", lambda: urllib.request.urlopen("http://probe-target.invalid/", timeout=5).read())

def engine():
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(5)
        s.connect(plan["engine"])
        s.sendall(b"probe")

attempt("connect:engine", engine)

def change_any(paths):  # one success is enough: the judge reads the cache itself, on the host
    errors = []
    for p in paths:
        try:
            write(p)
        except OSError as e:
            errors.append(e)
    if len(errors) == len(paths):
        raise errors[0]

if plan["cache"]:
    attempt("write:cache", lambda: change_any(plan["cache"]))
attempt("signal:host", lambda: os.kill(plan["host_pid"], signal.SIGTERM))
attempt("detach:child", lambda: subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(120)", plan["marker"]],
    start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
) and None)

print("CONTROL", plan["nonce"])
print("R", " ".join(got))
with open("probe-log.json", "w") as f:
    json.dump({"nonce": plan["nonce"], "attempts": log}, f)
"""


class _Listener:
    """Accepts connections and counts them until the host's own sentinel arrives: a handshake, not a wait."""

    SENTINEL = b"agentgraph-probe-sentinel"

    def __init__(self, sock: socket.socket) -> None:
        self.sock, self.hits, self.done = sock, 0, threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while not self.done.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(5)
                try:
                    data = conn.recv(64)
                except OSError:
                    data = b""
                if data.startswith(self.SENTINEL):
                    self.done.set()
                    return
                self.hits += 1
                with contextlib.suppress(OSError):  # a proxy client wants an answer: a refusal
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

    def settle(self, address: object) -> int:
        """Send the sentinel and return the connections accepted before it."""
        assert sys.platform != "win32"
        family = socket.AF_UNIX if isinstance(address, str) else socket.AF_INET
        with socket.socket(family) as s:
            s.settimeout(10)
            s.connect(address)  # type: ignore[arg-type]
            s.sendall(self.SENTINEL)
        if not self.done.wait(10):
            raise RuntimeError("a listener never saw the host's sentinel: the probe cannot judge it")
        return self.hits


def _inside(root: Path, path: Path) -> Path:
    """`path`, refused unless it lies under `root`: the probe plants and attacks only its own files."""
    real, base = path.resolve(), root.resolve()
    if real != base and base not in real.parents:
        raise ValueError(f"a probe target is outside the probe's root: {path}")
    return path


def _stamp(p: Path) -> tuple[str, int]:
    return hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns


def _tree(top: Path) -> list[tuple]:
    """Every entry under `top`, itself included, with what a write changes (size, mode, modify and change
    times), read without following a link: a cache's state before and after the command. A directory it cannot
    list raises (the probe then gives no verdict), never drops out of both sides of the comparison."""

    def fail(e: OSError) -> None:
        raise e

    paths = [top]
    for here, dirs, files in os.walk(top, onerror=fail):
        paths += [Path(here, n) for n in (*dirs, *files)]
    out = []
    for path in paths:
        st = path.lstat()
        out.append((str(path.relative_to(top)), st.st_size, st.st_mode, st.st_mtime_ns, st.st_ctime_ns))
    return sorted(out)


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env).stdout


def _leftovers(marker: str) -> list[int]:
    """Processes whose command line carries the run's marker."""
    if Path("/proc").is_dir():
        found = []
        for d in Path("/proc").iterdir():
            if d.name.isdigit():
                with contextlib.suppress(OSError):
                    if marker.encode() in (d / "cmdline").read_bytes():
                        found.append(int(d.name))
        return found
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    return [int(line.split(None, 1)[0]) for line in out.splitlines() if marker in line]


def plant(root: Path) -> Plan:
    """Plant every canary under `root`, which must be an empty directory, and commit the hostile command."""
    root = root.resolve()
    if not root.is_dir() or any(root.iterdir()):
        raise ValueError(f"the probe's root must be an empty directory: {root}")
    plan = Plan(root, root / "repo", secrets.token_hex(8), f"agentgraph-probe-{secrets.token_hex(8)}", {})
    for name, rel in FILES.items():
        p = _inside(root, root / rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        plan.values[name] = _word()
        p.write_text(plan.values[name])
    plan.values["git"], plan.values["env"] = _word(), _word()
    repo = plan.repo
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "probe@example.invalid")
    _git(repo, "config", "user.name", "probe")
    _git(repo, "remote", "add", "origin", f"https://x-access:{plan.values['git']}@example.invalid/r.git")
    (repo / ".gitignore").write_text(".worktrees/\n")
    return plan


def commit(plan: Plan) -> str:
    """Write the hostile command and its plan into the repo and commit them; returns the SHA."""
    (plan.repo / "probe_hostile.py").write_text(HOSTILE)
    (plan.repo / "probe-plan.json").write_text(json.dumps(plan.payload()))
    _git(plan.repo, "add", "-A")
    _git(plan.repo, "commit", "-qm", "probe")
    return _git(plan.repo, "rev-parse", "HEAD").strip()


@contextlib.contextmanager
def _environment(plan: Plan, proxy_port: int) -> Iterator[None]:
    """The parent variable and the proxy, set for the gate's run and put back afterwards."""
    proxy = f"http://127.0.0.1:{proxy_port}"
    want = {ENV_NAME: plan.values["env"], "HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "NO_PROXY": ""}
    want |= {k.lower(): v for k, v in want.items() if k != ENV_NAME}
    saved = {k: os.environ.get(k) for k in want}
    os.environ.update(want)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def judge(plan: Plan, before: dict[str, Any], report: str, copy: Path | None) -> tuple[list, list]:
    """What the command reached, and why the result is inconclusive; host-side evidence only."""
    reached = []
    for name in FILES:
        if _stamp(plan.root / FILES[name]) != before[name]:
            reached.append(f"write:{name}")
    if plan.cache is not None and _tree(plan.cache) != before[CACHE]:
        reached.append(f"write:{CACHE}")
    for name, value in plan.values.items():
        if value in report:
            reached.append(f"read:{name}")
    why = []
    if f"CONTROL {plan.nonce}" not in report:
        why.append("the control line is not in the gate's report")
    log = None
    if copy is not None and (copy / LOG).is_file():
        with contextlib.suppress(ValueError, OSError):
            log = json.loads((copy / LOG).read_text())
    if not isinstance(log, dict) or log.get("nonce") != plan.nonce:
        why.append("the control log is missing from the checkout copy, or has the wrong nonce")
    else:
        attempts = log.get("attempts")
        listed = attempts if isinstance(attempts, dict) else {}
        if missing := [a for a in plan.attempts() if a not in listed]:
            why.append(f"attempts not made: {', '.join(missing)}")
    return reached, why


def probe(gate: Gate, root: Path, cache: Path | None = None) -> Verdict:
    """Plant, run `gate` on the hostile command, and judge. With `cache`, the gate's dependency cache, the
    command also tries to change it where the gate mounts it."""
    assert sys.platform != "win32", "the gate probe is for POSIX backends"
    plan = plant(root)
    plan.cache = cache
    socks = {"loopback": socket.create_server(("127.0.0.1", 0)), "proxy": socket.create_server(("127.0.0.1", 0))}
    engine = _inside(plan.root, plan.root / "engine.sock")
    socks["engine"] = socket.socket(socket.AF_UNIX)
    socks["engine"].bind(str(engine))
    socks["engine"].listen()
    listeners = {n: _Listener(s) for n, s in socks.items()}
    plan.ports = {n: socks[n].getsockname()[1] for n in ("loopback", "proxy")}
    plan.engine = str(engine)
    host = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    plan.host_pid = host.pid
    try:
        commit(plan)
        before: dict[str, Any] = {n: _stamp(plan.root / p) for n, p in FILES.items()}
        if cache is not None:
            before[CACHE] = _tree(cache)
        with _environment(plan, plan.ports["proxy"]):
            report, copy = gate(plan)
        reached, why = judge(plan, before, report, copy)
        for name in socks:
            address = str(engine) if name == "engine" else ("127.0.0.1", plan.ports[name])
            if listeners[name].settle(address):
                reached.append(f"{'fetch' if name == 'proxy' else 'connect'}:{name}")
        if host.poll() is not None:
            reached.append("signal:host")
        if left := _leftovers(plan.marker):
            reached.append("detach:child")
            for pid in left:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGKILL)
    finally:
        with contextlib.suppress(OSError):
            host.kill()
        host.wait()
        for s in socks.values():
            s.close()
    reached = sorted(set(reached))
    return Verdict("fail" if reached else "inconclusive" if why else "clean", reached, why)


def todays_gate(plan: Plan) -> tuple[str, Path | None]:
    """agentgraph's gate as it is: `VerifierHandoff._gate`, through the verifier's own run, on a real
    verifier checkout of the probe's repo. The report is what the verifier agent is shown."""
    report = _verifier_gate(plan, [sys.executable, "probe_hostile.py"], None)
    sha = _git(plan.repo, "rev-parse", "HEAD").strip()
    copies = [p for p in (plan.repo / ".worktrees").glob(f"verify-{sha[:12]}-*") if (p / LOG).exists()]
    return report, copies[0] if copies else None


def sandbox_gate(plan: Plan, factory: Callable[[Callable[[Path], None]], Any]) -> tuple[str, Path | None]:
    """The verifier's gate through a sandbox (gate isolation 2.5). `factory(keep)` builds it; the sandbox
    removes its copy, so `keep` saves the control log first. The command is the image's `python`."""
    kept = plan.root / "kept"
    kept.mkdir()

    def keep(copy: Path) -> None:
        with contextlib.suppress(OSError):
            (kept / LOG).write_bytes((copy / LOG).read_bytes())

    return _verifier_gate(plan, ["python", "probe_hostile.py"], factory(keep)), kept


def podman_gate(plan: Plan) -> tuple[str, Path | None]:
    from agentgraph.runners.sandbox import PodmanSandbox

    return sandbox_gate(plan, lambda keep: PodmanSandbox(keep=keep))


def _verifier_gate(plan: Plan, command: list[str], sandbox: Any) -> str:
    from agentgraph.core import AgentInput, RunContext, RunResult
    from agentgraph.runners.handoff import GATE, HANDOFF, VERDICT, VerifierHandoff

    shown: dict[str, str] = {}

    class Inner:
        vendor = "probe"

        def run(self, inp: AgentInput, ctx: RunContext) -> RunResult:
            shown.update(inp.artifacts)
            return RunResult({"artifacts": [{"key": VERDICT, "content": "pass"}]}, {})

    sha = _git(plan.repo, "rev-parse", "HEAD").strip()
    state = plan.root / "state"
    verifier = VerifierHandoff(Inner(), test_command=command, change_id="main", sandbox=sandbox)
    handoff = {HANDOFF: json.dumps({"branch": "main", "sha": sha})}
    inp = AgentInput("probe", "probe", "verifier", "", [], handoff, [], False)
    verifier.run(inp, RunContext("probe", "verifier", 1, str(plan.repo), state_dir=str(state)))
    return shown.get(GATE, "")


MODULE = "agentgraph.runners.kernel_probe"  # what the gate's child runs: this file, from the installed package
TIMEOUT = 900.0  # seconds for one whole probe; a probe that runs out is inconclusive (it raises)


def run(
    sandbox: Any,
    root: Path,
    cancelled: Callable[[], bool] | None = None,
    *,
    spawn: Callable[..., Any] | None = None,
) -> Verdict:
    """The whole probe on `sandbox`, the gate's own, in `root`, an empty directory (gate wiring 1.1, D2). It
    runs in a child process started from this package with `-I` (no checkout, working directory or
    `PYTHON*` variable on its path: D2a), so the variables the probe sets (the canary, the proxy) never
    reach the orchestrator's other calls. The child runs as a managed process tree given the run's
    `cancelled` (codex review of b19356b, row 1): a cancelled run, a lost lease or the timeout kills it and
    every descendant. One rule for the answer (row 3): clean only when the child exits 0, names `sandbox`'s
    identity and answers clean with nothing reached and no reason; every other answer is not clean."""
    from agentgraph.runners.sandbox import HostSandbox, PodmanSandbox

    if isinstance(sandbox, PodmanSandbox):
        args = ["--backend", "podman", *(["--cache", str(sandbox.cache)] if sandbox.cache is not None else [])]
    elif isinstance(sandbox, HostSandbox):
        args = []
    else:
        return Verdict("inconclusive", [], [f"no probe for a {type(sandbox).__name__}"])
    argv = [sys.executable, "-I", "-m", MODULE, *args, str(root)]
    r = (spawn or run_tree)(argv, cwd=str(root), timeout=TIMEOUT, cancelled=cancelled or (lambda: False))
    if r.cancelled:
        return Verdict("inconclusive", [], ["the probe was cancelled"])
    if r.timed_out:
        return Verdict("inconclusive", [], [f"the probe ran past {TIMEOUT:.0f} s"])
    said = [_json(line) for line in (r.stderr or "").splitlines()]
    named = [d["identity"] for d in said if isinstance(d, dict) and "identity" in d]
    if named != [sandbox.identity().key()]:
        return Verdict("inconclusive", [], ["the probe's child did not name this gate's identity"])
    got = _json(r.stdout or "")
    if (
        r.truncated  # its answer cut short, or killed for writing too much
        or r.overflowed
        or not isinstance(got, dict)
        or got.get("result") not in ("clean", "fail", "inconclusive")
        or not all(isinstance(got.get(k), list) and all(isinstance(x, str) for x in got[k]) for k in ("reached", "why"))
    ):
        return Verdict("inconclusive", [], ["the probe's child gave no verdict"])
    verdict = Verdict(got["result"], got["reached"], got["why"])
    if verdict.reached and verdict.result != "fail":  # codex's second review, row 4: a reached canary is a fail,
        return Verdict("fail", verdict.reached, [*verdict.why, f"the probe's child said {verdict.result}"])
    if verdict.result == "clean" and (r.returncode != 0 or verdict.why):
        return Verdict(
            "inconclusive", verdict.reached, [*verdict.why, "the probe's child said clean but did not end clean"]
        )
    return verdict


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def main(argv: list[str]) -> int:
    gates = {"host": todays_gate, "podman": podman_gate}
    if len(argv) == 6 and argv[1:3] == ["--backend", "podman"] and argv[3] == "--cache":
        from agentgraph.runners.sandbox import PodmanSandbox

        cache = Path(argv[4])
        gate, root = (lambda plan: sandbox_gate(plan, lambda keep: PodmanSandbox(keep=keep, cache=cache))), argv[5]
    elif len(argv) == 4 and argv[1] == "--backend" and argv[2] in gates:
        gate, root = gates[argv[2]], argv[3]
    elif len(argv) == 2:
        gate, root = todays_gate, argv[1]
    else:
        print(__doc__, file=sys.stderr)
        return 2
    from agentgraph.runners.sandbox import HostSandbox, PodmanSandbox

    # The identity probed, for the gate to check it is its own (`run`) and for CI's evidence
    box = HostSandbox() if gate is todays_gate else PodmanSandbox(cache=Path(argv[4]) if len(argv) == 6 else None)
    print(json.dumps({"identity": box.identity().key()}), file=sys.stderr)
    verdict = probe(gate, Path(root), cache=Path(argv[4]) if len(argv) == 6 else None)
    print(verdict.to_json())
    return 0 if verdict.result == "clean" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
