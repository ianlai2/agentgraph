"""Gate isolation 2.2: the sandbox a test gate runs agent-written code in, behind one interface."""

from __future__ import annotations

import json
import platform
import subprocess
import sys
from pathlib import Path

import pytest

from agentgraph.core.orchestrator import ISOLATED_GATES
from agentgraph.core.types import RunContext, RunnerError
from agentgraph.runners.handoff import VerifierHandoff
from agentgraph.runners.job import JOB_OUTPUT_LABEL
from agentgraph.runners.procs import ProcResult
from agentgraph.runners.sandbox import (
    FIXED_ENV,
    GATE_USER,
    IMAGE,
    GateSandbox,
    HostSandbox,
    Identity,
    PodmanSandbox,
    base_file,
    build_cache,
)

PY = sys.executable


class _Inner:
    vendor = "openai"


class _Recording:
    """A sandbox that records what it was asked to run and answers with a fixed result."""

    def __init__(self, result: ProcResult):
        self.result, self.calls = result, []

    def identity(self) -> Identity:
        return Identity("recording", "1", "test")

    def covers(self, checkout) -> bool:
        return True

    def run(self, command, checkout_copy, *, timeout, cap, cancelled, collect=None):
        self.calls.append((list(command), Path(checkout_copy), timeout, cap))
        return self.result


def _report(content: str) -> dict:
    """A job's report, after the label that marks its metrics as untrusted data (row 1.7)."""
    assert content.startswith(JOB_OUTPUT_LABEL + "\n"), content[:80]
    return json.loads(content[len(JOB_OUTPUT_LABEL) + 1 :])


def test_the_host_sandbox_runs_in_the_copy_with_a_throwaway_home(tmp_path):
    """Today's gate, behind the interface: the command runs in the checkout copy, with a home that is not
    yours and is gone once it ends."""
    copy = tmp_path / "copy"
    copy.mkdir()
    code = "import os, pathlib; pathlib.Path('out').write_text(os.environ['HOME']); print('ran')"
    box: GateSandbox = HostSandbox()
    r = box.run([PY, "-c", code], copy, timeout=60, cap=64 * 1024, cancelled=lambda: False)
    assert r.returncode == 0 and "ran" in r.stdout
    home = Path((copy / "out").read_text())
    assert home != Path.home() and not home.exists(), "the gate's home was not a throwaway"


def test_the_host_sandbox_names_itself_and_is_never_isolated():
    """D4: an entry names a backend's identity; the host backend's identity is never one."""
    ident = HostSandbox().identity()
    assert ident.backend == "host" and (ident.os, ident.kernel) == (platform.system(), platform.release())
    assert ident.key() not in ISOLATED_GATES


def test_the_verifier_runs_its_gate_through_its_sandbox(tmp_path):
    """D5: the gate's code runs only through the sandbox the verifier was given, with the gate's limits."""
    box = _Recording(ProcResult(0, "all passed\n", "", 0.1))
    ver = VerifierHandoff(_Inner(), [PY, "-m", "pytest"], 120.0, change_id="gate-isolation", sandbox=box)
    ctx = RunContext("r", "verifier", 1, str(tmp_path), state_dir=str(tmp_path / "state"))
    verdict, code, report, isolation = ver._gate(tmp_path, ctx)
    assert box.calls == [([PY, "-m", "pytest"], tmp_path, 120.0, 64 * 1024)]
    assert (verdict, code) == ("pass", "0") and "all passed" in report
    assert isolation["gate_isolation"] == Identity("recording", "1", "test").key()


def test_a_verifier_given_no_sandbox_uses_the_host():
    ver = VerifierHandoff(_Inner(), ["true"], change_id="gate-isolation")
    assert isinstance(ver.sandbox, HostSandbox)


# --- 2.3: the rootless podman backend, checked on its command lines here and for real by the probe in CI (2.5)


class _Podman:
    """Stands in for the podman client: answers its queries and records every command it was given."""

    def __init__(self, rootless: str = "true", image_there: bool = True, run_raises: bool = False, rm: str = "ok"):
        self.rootless, self.image_there, self.run_raises, self.rm = rootless, image_there, run_raises, rm
        self.calls: list[list[str]] = []
        self.ran: list[list[str]] = []
        self.work_at_run: list[set[str]] = []
        self.calls_before_run = -1
        self.in_modes = (0, 0)
        self.in_files: dict[str, bytes] = {}

    def call(self, argv: list[str]) -> tuple[int, str]:
        self.calls.append(list(argv))
        tail = argv[1:]
        if tail[:1] == ["version"]:
            return 0, "5.7.0\n"
        if tail[:1] == ["info"]:
            return 0, self.rootless + "\n"
        if tail[:2] == ["image", "exists"]:
            return (0 if self.image_there else 1), ""
        if tail[:2] == ["rm", "-f"] and self.rm == "raises":
            raise subprocess.TimeoutExpired(argv, 120)
        if tail[:2] == ["rm", "-f"] and self.rm == "fails":
            return 125, ""
        return 0, ""

    def run(self, argv, *, cwd=None, env=None, timeout=None, cancelled=None, cap=0, **_):
        self.ran.append(list(argv))
        self.calls_before_run = len(self.calls)
        for a in argv:
            if a.startswith("type=bind,src=") and ",dst=/in," in a + ",":
                d = Path(a.split("src=")[1].split(",")[0])
                self.in_modes = (d.stat().st_mode & 0o777, (d / "requirements.txt").stat().st_mode & 0o777)
                self.in_files = {f.name: f.read_bytes() for f in d.iterdir()}
        src = next(a.split("src=")[1].split(",")[0] for a in argv if a.startswith("type=bind,src="))
        self.work_at_run.append({p.name for p in Path(src).iterdir()})
        if self.run_raises:
            raise OSError("the engine went away")
        return ProcResult(0, "ok\n", "", 0.1)


def _flags(argv: list[str]) -> list[str]:
    return argv[: argv.index(IMAGE)]


def _checkout(tmp_path: Path) -> Path:
    co = tmp_path / "checkout"
    (co / ".git").mkdir(parents=True)
    (co / "tests").mkdir()
    (co / "tests" / "test_x.py").write_text("def test_x(): pass\n")
    return co


def test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable(tmp_path):
    """D1, each flag: no network, no host proxy settings, a read-only root, no capabilities, no new
    privileges, an unprivileged user, private namespaces, memory and process limits, scratch only in tmpfs,
    the copy the only writable mount, the image by digest and never pulled at gate time."""
    pm = _Podman()
    box = PodmanSandbox(call=pm.call, run=pm.run)
    box.run(["python", "-m", "pytest"], _checkout(tmp_path), timeout=60, cap=64 * 1024, cancelled=lambda: False)
    (argv,) = pm.ran
    flags = _flags(argv)
    for pair in (
        ["--network", "none"],
        ["--cap-drop", "ALL"],
        ["--security-opt", "no-new-privileges"],
        ["--user", "65534:65534"],
        ["--pid", "private"],
        ["--ipc", "private"],
        ["--uts", "private"],
        ["--pids-limit", "512"],
        ["--memory", "2g"],
        ["--tmpfs", "/tmp:rw,size=512m,mode=1777"],
        ["--workdir", "/work"],
        ["--pull", "never"],
    ):
        assert pair[0] in flags, pair
        i = flags.index(pair[0])
        assert flags[i : i + 2] == pair, pair
    for flag in ("--rm", "--read-only", "--http-proxy=false", "--no-hosts"):
        assert flag in flags, flag
    mounts = [flags[i + 1] for i, f in enumerate(flags) if f in ("--mount", "--volume", "-v")]
    assert len(mounts) == 1 and mounts[0].endswith(",dst=/work"), mounts
    assert argv[len(flags)] == IMAGE and "@sha256:" in IMAGE
    assert argv[len(flags) + 1 :] == ["python", "-m", "pytest"]


def test_the_podman_gate_passes_only_the_fixed_environment(tmp_path):
    """D1: PATH, LANG, HOME, CI and TMPDIR, and nothing from the host, so no credential can pass."""
    pm = _Podman()
    PodmanSandbox(call=pm.call, run=pm.run).run(
        ["true"], _checkout(tmp_path), timeout=60, cap=1024, cancelled=lambda: False
    )
    flags = _flags(pm.ran[0])
    env = dict(flags[i + 1].split("=", 1) for i, f in enumerate(flags) if f == "--env")
    assert env == FIXED_ENV
    assert set(env) == {"PATH", "LANG", "HOME", "CI", "TMPDIR"} and env["HOME"].startswith("/tmp/")
    assert not any(f.startswith(("--env-host", "--env-file", "--env-merge")) for f in flags)


def test_the_podman_gate_runs_in_a_copy_without_git_and_cleans_up_however_it_ends(tmp_path):
    """The container gets a copy, not the verifier's checkout (whose `.git` names the repo); the copy is
    handed to the container's user first, and the container and the copy are removed whatever happens."""
    co = _checkout(tmp_path)
    for raises in (False, True):
        pm = _Podman(run_raises=raises)
        box = PodmanSandbox(call=pm.call, run=pm.run)
        try:
            box.run(["true"], co, timeout=60, cap=1024, cancelled=lambda: False)
        except OSError:
            assert raises
        assert pm.work_at_run == [{"tests"}], "the gate saw the checkout's .git or not its files"
        name = pm.ran[0][pm.ran[0].index("--name") + 1]
        chown = [c for c in pm.calls if c[1:3] == ["unshare", "chown"]]
        assert chown and chown[0][3:5] == ["-R", "65534:65534"]
        assert pm.calls.index(chown[0]) < pm.calls_before_run, "the copy was not handed over before the run"
        assert ["podman", "rm", "-f", "-i", name] in pm.calls, "the container was not removed"
        assert any(c[1:4] == ["unshare", "rm", "-rf"] for c in pm.calls), "the copy was not removed"
        assert (co / ".git").is_dir() and (co / "tests" / "test_x.py").is_file(), "the checkout was changed"


def test_the_podman_identity_names_mode_version_os_and_image(tmp_path):
    """D4: the identity pins the engine's mode and version, the OS (its name, the kernel release beside it as
    evidence) and the image digest; a rootful engine or
    a missing image is named as such, so it can never match an entry made for the rootless one."""
    ident = PodmanSandbox(call=_Podman().call).identity()
    assert (ident.backend, ident.version, ident.os, ident.image) == (
        "podman-rootless",
        "5.7.0",
        platform.system(),
        IMAGE,
    )
    # the kernel rule: the release is evidence beside the identity, never part of the key an entry matches
    assert ident.kernel == platform.release() and "| " + platform.release() not in ident.key()
    assert PodmanSandbox(call=_Podman(rootless="false").call).identity().backend == "podman-rootful"
    assert PodmanSandbox(call=_Podman(image_there=False).call).identity().image == ""


# --- 2.4: the dependency cache, built from the base's lockfile in a container of its own


def test_the_cache_is_built_from_wheels_only_with_hashes_and_no_host_mounts_but_its_output(tmp_path):
    """D2's cache build: the base's pinned requirements read-only, the cache directory the only writable
    mount, no capabilities, no host proxy variables, no environment from the host, and pip installs only
    hash-pinned wheels, so no package's install script runs."""
    pm = _Podman()
    out = tmp_path / "cache"
    build_cache(b"pytest==8.3.4 --hash=sha256:" + b"0" * 64 + b"\n", out, call=pm.call, run=pm.run)
    (argv,) = pm.ran
    flags = argv[: argv.index(IMAGE)]
    mounts = [flags[i + 1] for i, f in enumerate(flags) if f == "--mount"]
    assert len(mounts) == 2 and mounts[0].endswith(",dst=/in,ro") and mounts[1] == f"type=bind,src={out},dst=/deps"
    for flag in ("--rm", "--read-only", "--http-proxy=false", "--pull"):
        assert flag in flags, flag
    assert flags[flags.index("--cap-drop") + 1] == "ALL" and flags[flags.index("--user") + 1] == GATE_USER
    assert "--network" not in flags, "the build needs the registries; it is the gate that has no network"
    env = dict(flags[i + 1].split("=", 1) for i, f in enumerate(flags) if f == "--env")
    assert env == FIXED_ENV
    dir_mode, file_mode = pm.in_modes
    # the container's user owns nothing on the host, so it reads the requirements as "other" (G4)
    assert dir_mode & 0o005 == 0o005 and file_mode & 0o004, (oct(dir_mode), oct(file_mode))
    script = argv[-1]
    for part in ("--require-hashes", "--no-deps", "--only-binary=:all:", "-r /in/requirements.txt"):
        assert part in script, part


def test_each_cache_build_names_its_own_container_and_removes_only_that_one(tmp_path):
    """Codex's second review, row 1: the build's container name was overwritten by a loop over the scratch
    files, so every build ran as `base.lock` and its cleanup removed that name, whoever's it was."""
    pm = _Podman()
    build_cache(b"", tmp_path / "c1", call=pm.call, run=pm.run)
    build_cache(b"", tmp_path / "c2", call=pm.call, run=pm.run)
    names = [argv[argv.index("--name") + 1] for argv in pm.ran]
    assert all(n.startswith("agentgraph-cache-") for n in names), names
    assert len(set(names)) == 2, names
    removed = [c[-1] for c in pm.calls if c[1:3] == ["rm", "-f"]]
    assert removed == names, (removed, names)


def test_a_gate_with_a_cache_mounts_it_read_only_and_finds_its_tools_first(tmp_path):
    pm = _Podman()
    cache = tmp_path / "cache"
    cache.mkdir()
    PodmanSandbox(call=pm.call, run=pm.run, cache=cache).run(
        ["python", "-m", "pytest"], _checkout(tmp_path), timeout=60, cap=1024, cancelled=lambda: False
    )
    flags = _flags(pm.ran[0])
    mounts = [flags[i + 1] for i, f in enumerate(flags) if f == "--mount"]
    assert mounts[1:] == [f"type=bind,src={cache},dst=/deps,ro"]
    env = dict(flags[i + 1].split("=", 1) for i, f in enumerate(flags) if f == "--env")
    assert env == {**FIXED_ENV, "PATH": "/deps/venv/bin:" + FIXED_ENV["PATH"]}


def test_a_handed_off_lockfile_that_differs_from_the_bases_makes_the_gate_not_isolated(tmp_path):
    """D2: the cache holds what the base's lockfile names; a run whose lockfile differs would need packages
    the cache does not hold, installed with the network, so that run's gate is not isolated."""
    co = _checkout(tmp_path)
    (co / "uv.lock").write_bytes(b"version = 1\n")
    box = PodmanSandbox(call=_Podman().call, lockfile="uv.lock", base_lock=b"version = 1\n")  # no cache
    assert box.covers(co)
    (co / "uv.lock").write_bytes(b"version = 1\n# one more package\n")
    assert not box.covers(co)
    (co / "uv.lock").unlink()
    assert not box.covers(co)
    assert PodmanSandbox(call=_Podman().call).covers(co), "a gate with no lockfile to match is not limited"


def test_a_container_that_is_not_removed_is_an_error_and_the_copy_is_still_removed(tmp_path):
    """C88's class in the podman gate: a removal that raised skipped the copy's removal, and a failed one
    was silent, so a container could outlive its gate unseen. Both steps run, and a failure is an error."""
    co = _checkout(tmp_path)
    for rm, error in (("raises", subprocess.TimeoutExpired), ("fails", RunnerError)):
        pm = _Podman(rm=rm)
        with pytest.raises(error):
            PodmanSandbox(call=pm.call, run=pm.run).run(["true"], co, timeout=60, cap=1024, cancelled=lambda: False)
        assert any(c[1:4] == ["unshare", "rm", "-rf"] for c in pm.calls), f"rm {rm}: the copy was not removed"
    pm = _Podman(rm="fails")
    with pytest.raises(RunnerError):
        build_cache(b"", tmp_path / "cache", call=pm.call, run=pm.run)


def test_the_identity_pins_the_command_line_and_a_substituted_engine_never_matches(tmp_path):
    """D4's last line: a change to the flags makes an old entry stop matching; the per-run paths do not
    count. An engine or runner swapped in (as the tests and the probe's stand-in do) is named as such."""
    fake = _Podman().call
    a = PodmanSandbox(call=fake, cache=tmp_path / "x").identity()
    assert a.flags and a.flags == PodmanSandbox(call=fake, cache=tmp_path / "y").identity().flags
    assert a.flags != PodmanSandbox(call=fake, memory="64g").identity().flags
    assert a.flags != PodmanSandbox(call=fake).identity().flags, "a gate with a cache runs another command line"
    assert a.substituted and a.key().endswith(" | substituted")
    assert (
        not PodmanSandbox()._substituted()
        and PodmanSandbox(run=lambda *a, **k: ProcResult(0, "", "", 0.0))._substituted()
    )


def test_a_cache_counts_only_if_it_holds_the_bases_requirements(tmp_path):
    """A cache directory that `build_cache` did not fill from the base's requirements (any host directory,
    `/` included) covers nothing, so the gate is not isolated."""
    co = _checkout(tmp_path)
    cache = tmp_path / "cache"
    cache.mkdir()
    box = PodmanSandbox(call=_Podman().call, cache=cache, requirements=b"pytest==8 --hash=sha256:00\n")
    assert not box.covers(co)
    (cache / "requirements.txt").write_bytes(b"pytest==8 --hash=sha256:00\n")
    assert box.covers(co)
    assert not PodmanSandbox(call=_Podman().call, cache=cache).covers(co), "no requirements to match"
    pm = _Podman()
    build_cache(b"", tmp_path / "c2", call=pm.call, run=pm.run)
    assert "cp /in/requirements.txt /in/lockfile /in/base.lock /deps/" in pm.ran[0][-1]


def test_the_bases_files_are_read_from_the_ref_never_from_a_working_tree(tmp_path):
    """D2 and the advisor's point 5: the lockfile the cache is built from, and the one a checkout is matched
    against, come from the base branch's commit through git, never from a tree an implementer can write."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@localhost"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    (repo / "uv.lock").write_bytes(b"base\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True)
    (repo / "uv.lock").write_bytes(b"written by an implementer\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)  # staged, so the index differs too
    assert base_file(repo, "main", "uv.lock") == b"base\n"
    with pytest.raises(RunnerError):
        base_file(repo, "main", "missing.lock")


# --- 3.5: a job node through the same backends


class _WritingPodman(_Podman):
    """A container whose job writes its metrics into the copy it was given, as a real one would."""

    def run(self, argv, **kw):
        res = super().run(argv, **kw)
        src = next(a.split("src=")[1].split(",")[0] for a in argv if a.startswith("type=bind,src="))
        self.copy_mode = Path(src).stat().st_mode & 0o777
        Path(src, "metrics.json").write_text('{"acc": 0.5}')
        return res


def test_a_job_reads_what_it_wrote_where_the_backend_ran_it(tmp_path):
    """Gate isolation 3.5: a job through the podman backend gets the metrics it wrote in the copy, read before
    the copy is removed, and reports the backend's identity; through the host backend, the ones it wrote in
    its workdir."""
    from agentgraph.runners.job import JobRunner

    from .conftest import inp

    co = _checkout(tmp_path)
    co.chmod(0o700)  # a workdir from `mktemp -d`: its copy, once handed to the container's user, must stay readable
    state = str(tmp_path / "state")
    pm = _WritingPodman()
    job = JobRunner(["python", "train.py"], "analyst", sandbox=PodmanSandbox(call=pm.call, run=pm.run))
    res = job.run(inp(), RunContext("r", "trainer", workdir=str(co), state_dir=state))
    assert _report(res.action["send"][0]["content"])["metrics"] == {"acc": 0.5}
    assert res.meta["job_isolation"] == PodmanSandbox(call=pm.call, run=pm.run).identity().key()
    assert not (co / "metrics.json").exists(), "the job wrote the checkout, not its copy"
    # the host reads the copy after the container's user owns it (G4's class); Windows reports 0o777 here
    assert pm.copy_mode & 0o055 == 0o055, f"the copy is {oct(pm.copy_mode)}: the host cannot read it back"
    write = "import json; json.dump({'acc': 0.7}, open('metrics.json', 'w'))"
    host = JobRunner([sys.executable, "-c", write], "analyst", sandbox=HostSandbox())
    res = host.run(inp(), RunContext("r", "trainer", workdir=str(co), state_dir=state))
    assert _report(res.action["send"][0]["content"])["metrics"] == {"acc": 0.7}


def test_a_gate_choice_builds_its_sandbox_and_probe_and_refuses_a_bad_combination(tmp_path):
    """Gate wiring 2.1, D1: one `GateChoice(backend, cache)` builds every gate's sandbox and its kernel probe
    (none for the host gate, the package's whole probe for podman). A bad combination is refused when the
    choice is built, before anything runs. Building it starts no container."""
    from agentgraph.runners import kernel_probe
    from agentgraph.runners.sandbox import GateChoice

    host = GateChoice()
    assert (host.backend, host.cache, host.probe()) == ("host", None, None)
    assert isinstance(host.sandbox(), HostSandbox)
    cache = tmp_path / "cache"
    cache.mkdir()
    pod = GateChoice("podman", cache)
    box = pod.sandbox()
    assert isinstance(box, PodmanSandbox) and box.cache == cache and pod.probe() is kernel_probe.run
    assert pod.sandbox() is not box, "each gate gets a sandbox of its own"
    for backend, given, why in (
        ("docker", None, "unknown gate backend 'docker'"),
        ("host", cache, "--gate-cache needs --gate-backend podman"),
        ("podman", tmp_path / "none", "not a directory"),
    ):
        with pytest.raises(ValueError, match=why):
            GateChoice(backend, given)


# --- gate wiring 3.1: why a gate is not isolated, here


def _fake_podman(tmp_path: Path, *, rootless: str = "true", version: str = "5.7.0") -> Path:
    """A `podman` on PATH that answers the identity's three questions and logs every call, so a test reads
    whether anything else (a container) was started. Not swapped in through `call=`: its identity is not
    marked substituted, so it can match an entry."""
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    log = tmp_path / "podman.log"
    script = bin_ / "podman"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {log}\n'
        'case "$1" in\n'
        f"  version) echo {version} ;;\n"
        f"  info) echo {rootless} ;;\n"
        "  image) exit 0 ;;\n"
        "  *) exit 3 ;;\n"
        "esac\n"
    )
    script.chmod(0o755)
    return log


@pytest.mark.skipif(sys.platform == "win32", reason="a scripted podman is a POSIX shell script")
def test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here(tmp_path, monkeypatch):
    """Gate wiring 3.1, D3: `gate_readiness(choice, checkout)` says whether a gate can be isolated on this
    machine and, when not, the one fixed reason, in this order: host sandbox, not Linux, podman missing,
    podman rootful, no entry, the cache does not cover this checkout, a kernel release no probe can cover.
    It asks podman only the identity's questions: nothing starts a container."""
    from agentgraph.core import orchestrator
    from agentgraph.runners.sandbox import GateChoice, PodmanSandbox, gate_readiness

    co = _checkout(tmp_path)
    assert gate_readiness(GateChoice()).reason == "host sandbox"
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert gate_readiness(GateChoice("podman")).reason == "podman missing"
    log = _fake_podman(tmp_path, rootless="false")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    assert gate_readiness(GateChoice("podman")).reason == "podman rootful"
    _fake_podman(tmp_path)
    key = PodmanSandbox().identity().key()
    monkeypatch.setattr(orchestrator, "ISOLATED_GATES", frozenset())  # whatever this branch records
    assert gate_readiness(GateChoice("podman")).reason == "no entry for this identity: none is recorded"
    fields = key.split(" | ")
    near = _entry(" | ".join([fields[0], "9.9.9", *fields[2:]]), (platform.release(),))
    monkeypatch.setattr(orchestrator, "ISOLATED_GATES", frozenset({near}))
    assert (
        gate_readiness(GateChoice("podman")).reason
        == "no entry for this identity (the nearest entry differs in version)"
    )
    entry = _entry(key, ())  # no release covered: the probe must run
    monkeypatch.setattr(orchestrator, "ISOLATED_GATES", frozenset({entry}))
    ready = gate_readiness(GateChoice("podman"), co)
    assert (ready.reason, ready.entry, ready.probe_wired, ready.covered) == (None, True, True, True), ready
    assert gate_readiness_without_a_probe(co).reason == f"kernel {platform.release()} not covered and no probe wired"
    cache = tmp_path / "cache"
    cache.mkdir()
    cached = PodmanSandbox(cache=cache).identity().key()
    monkeypatch.setattr(
        orchestrator,
        "ISOLATED_GATES",
        frozenset({_entry(cached, ())}),
    )
    assert gate_readiness(GateChoice("podman", cache), co).reason == "the cache does not cover this checkout"
    monkeypatch.setattr(platform, "system", lambda: "Darwin")
    assert gate_readiness(GateChoice("podman")).reason == "not Linux"
    assert all(line.split()[0] in ("version", "info", "image") for line in log.read_text().splitlines())


def _entry(key: str, releases: tuple[str, ...]):
    """An `ISOLATED_GATES` entry for `key` (its five fields), covering `releases`."""
    from agentgraph.core.orchestrator import GateEntry

    backend, version, os_, image, flags = key.split(" | ")
    return GateEntry(backend, version, os_, image, flags, "p", "1", "0" * 40, releases)


def gate_readiness_without_a_probe(checkout: Path):
    from agentgraph.runners.sandbox import PodmanSandbox, readiness

    return readiness(PodmanSandbox(), None, checkout)


def test_two_caches_built_from_one_lockfile_give_one_identity(tmp_path):
    """Gate wiring 3.4: where a cache lives is not part of the gate's identity, so two caches built from one
    lockfile give one identity and each covers the same checkout; a cache built from another lockfile keeps
    that identity but covers nothing (`readiness` then reads "the cache does not cover this checkout")."""
    co = _checkout(tmp_path)
    (co / "uv.lock").write_bytes(b"base\n")
    reqs = b"pytest==8 --hash=sha256:00\n"
    boxes = []
    for name, held in (("a", reqs), ("b", reqs), ("other", b"pytest==9 --hash=sha256:11\n")):
        cache = tmp_path / name
        cache.mkdir()
        (cache / "requirements.txt").write_bytes(held)
        boxes.append(
            PodmanSandbox(call=_Podman().call, cache=cache, lockfile="uv.lock", base_lock=b"base\n", requirements=reqs)
        )
    keys = {b.identity().key() for b in boxes}
    assert len(keys) == 1, keys
    assert keys != {PodmanSandbox(call=_Podman().call).identity().key()}, "a cache is mounted: the flags differ"
    assert [b.covers(co) for b in boxes] == [True, True, False]


def test_a_gate_on_windows_or_macos_reads_not_linux(monkeypatch):
    """Gate wiring 3.1 on every system the suite runs on, the Windows leg included: a podman gate anywhere
    but Linux reads "not Linux" before any other reason, and a host gate reads "host sandbox"."""
    from agentgraph.runners.sandbox import HostSandbox, readiness

    for system in ("Windows", "Darwin"):
        monkeypatch.setattr(platform, "system", lambda system=system: system)
        assert readiness(PodmanSandbox(call=_Podman().call), None).reason == "not Linux", system
        assert readiness(HostSandbox(), None).reason == "host sandbox", system


def test_the_cache_records_the_base_lockfile_and_a_differing_checkout_is_not_covered(tmp_path):
    """Gate wiring 2.7, D2b: `build_cache` hands the container the base's requirements, its lockfile and that
    lockfile's path, and the build copies all three into the cache; the gate choice reads them back, so a
    checkout whose lockfile differs from the base's is not covered, and a directory no build filled (no
    record) covers nothing."""
    from agentgraph.runners.sandbox import GateChoice

    pm = _Podman()
    out = tmp_path / "cache"
    reqs = b"pytest==8 --hash=sha256:00\n"
    build_cache(reqs, out, lockfile="uv.lock", base_lock=b"base\n", call=pm.call, run=pm.run)
    assert pm.in_files == {"requirements.txt": reqs, "lockfile": b"uv.lock", "base.lock": b"base\n"}, pm.in_files
    assert "cp /in/requirements.txt /in/lockfile /in/base.lock /deps/" in pm.ran[0][-1], pm.ran[0][-1]
    for name, data in pm.in_files.items():  # what the container's copy leaves in the cache
        (out / name).write_bytes(data)
    co = _checkout(tmp_path)
    (co / "uv.lock").write_bytes(b"base\n")
    box = GateChoice("podman", out).sandbox()
    assert box.covers(co)
    (co / "uv.lock").write_bytes(b"changed\n")
    assert not box.covers(co)
    bare = tmp_path / "bare"
    bare.mkdir()
    (co / "uv.lock").write_bytes(b"base\n")
    assert not GateChoice("podman", bare).sandbox().covers(co), "a directory no build filled covers nothing"
    (bare / "requirements.txt").write_bytes(reqs)
    (bare / "lockfile").write_bytes(b"")
    (bare / "base.lock").write_bytes(b"")
    assert not GateChoice("podman", bare).sandbox().covers(co), "a record that names no lockfile covers nothing"
