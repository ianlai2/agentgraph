"""The sandbox a test gate runs agent-written code in (gate isolation, D1 and D5).

A backend runs a command in a copy of the checkout and names itself. Whether a gate counts as isolated is
decided by the orchestrator from that name (`ISOLATED_GATES`), never by the backend; the host backend, which is
today's gate, is never isolated.
"""

from __future__ import annotations

import hashlib
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from agentgraph.core.orchestrator import NO_ENTRY, gate_reason
from agentgraph.core.types import RunnerError

from .env import child_env
from .procs import ProcResult, run_tree
from .worktree import NO_REPO_CODE

# Where a process finds your home, logins and config by default. The gate points each at a throwaway
# directory (D3). Mitigation, not containment: absolute paths still open; hence the --allow-full gate.
GATE_HOMES = (
    "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
    "CLAUDE_CONFIG_DIR", "CODEX_HOME", "GEMINI_CLI_HOME", "OPENCODE_CONFIG_DIR",
)  # fmt: skip
GATE_DROPS = ("HOMEDRIVE", "HOMEPATH")  # Windows builds a home from these when USERPROFILE is unset


def gate_env(home: str) -> dict[str, str]:
    """The test gate's environment: the child allowlist, with every home and CLI config dir throwaway and
    no other `XDG_*` (they name config dirs, data dirs and the runtime dir with your sockets)."""
    env = {k: v for k, v in child_env().items() if k not in GATE_DROPS and not k.startswith("XDG_")}
    for var in GATE_HOMES:
        env[var] = str(Path(home, var.lower()))
        Path(env[var]).mkdir()
    return env


@dataclass(frozen=True)
class Identity:
    """What an `ISOLATED_GATES` entry pins (D4): the backend and its mode, the engine's version, the OS, and
    the toolchain image's digest. Any part that differs from an entry makes the gate not isolated."""

    backend: str
    version: str
    os: str
    image: str = ""
    flags: str = ""  # a digest of the backend's command line, per-run paths normalised (D4's last line)
    substituted: bool = False  # an engine or runner swapped in, as tests and the probe's stand-in do
    kernel: str = ""  # the kernel release: evidence beside the identity, never in its key (the kernel rule)

    def key(self) -> str:
        key = " | ".join((self.backend, self.version, self.os, self.image, self.flags))
        return key + " | substituted" if self.substituted else key


class GateSandbox(Protocol):
    def identity(self) -> Identity: ...

    def covers(self, checkout: Path) -> bool: ...

    def run(
        self,
        command: Sequence[str],
        checkout_copy: Path,
        *,
        timeout: float,
        cap: int,
        cancelled: Callable[[], bool],
        collect: Callable[[Path], None] | None = None,
    ) -> ProcResult: ...


class HostSandbox:
    """Today's gate: the host user, the child allowlist and a throwaway home (D3). Mitigation, not
    containment: an absolute path still opens, so it is never isolated."""

    def identity(self) -> Identity:
        return Identity("host", "", platform.system(), kernel=platform.release())

    def covers(self, checkout: Path) -> bool:
        return True  # nothing to cover; its identity is never an entry

    def run(
        self,
        command: Sequence[str],
        checkout_copy: Path,
        *,
        timeout: float,
        cap: int,
        cancelled: Callable[[], bool],
        collect: Callable[[Path], None] | None = None,
    ) -> ProcResult:
        with tempfile.TemporaryDirectory(prefix="agentgraph-gate-") as home:
            res = run_tree(
                list(command),
                cwd=str(checkout_copy),
                env=gate_env(home),
                timeout=timeout,
                cancelled=cancelled,
                cap=cap,
            )
        if collect is not None:  # 3.5: what a job wrote, read where it ran
            collect(checkout_copy)
        return res


# Docker Hub's `python:3.12-slim` index on 2026-12-10, read through Google's mirror of Docker Hub (Docker Hub
# itself refused the read: rate limit). Pinned by digest, so the bytes are the same wherever it is pulled from.
IMAGE = "mirror.gcr.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016"
# D1: the gate's whole environment. Nothing from the host passes, so no credential can.
FIXED_ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "HOME": "/tmp/home",
    "CI": "1",
    "TMPDIR": "/tmp",
}
GATE_USER = "65534:65534"  # nobody: owns nothing on the host, and in rootless podman maps to a subordinate id
# The podman client itself needs these to find its rootless storage; they go to podman, never into the gate.
_CLIENT_ENV = ("PATH", "HOME", "XDG_RUNTIME_DIR", "USER", "LOGNAME")
Call = Callable[[list[str]], tuple[int, str]]


def _call(argv: list[str]) -> tuple[int, str]:
    env = {k: v for k in _CLIENT_ENV if (v := os.environ.get(k)) is not None}
    try:
        res = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=120)
    except FileNotFoundError:  # no engine on PATH: the identity reads "podman-missing" (gate wiring 3.1)
        return 127, ""
    return res.returncode, res.stdout


def _removed(name: str, gone: int, cleaned: int) -> None:
    if gone or cleaned:
        raise RunnerError(f"{name} was not removed: `podman rm` exit {gone}, removal of its copy exit {cleaned}")


class PodmanSandbox:
    """D1's container on rootless podman (task 2.1 measured it on the hosted runner). The gate gets a copy of
    the checkout without `.git`, owned by the container's user, as its only writable mount; the container and
    the copy are removed whatever happens. Whether it is isolated is decided only by the probe (2.5, D4)."""

    def __init__(
        self,
        image: str = IMAGE,
        podman: str = "podman",
        *,
        memory: str = "2g",
        pids: int = 512,
        call: Call = _call,
        run: Callable[..., ProcResult] = run_tree,
        keep: Callable[[Path], None] | None = None,
        cache: Path | None = None,
        lockfile: str | None = None,
        base_lock: bytes | None = None,
        requirements: bytes | None = None,
    ):
        self.image, self.podman, self.memory, self.pids = image, podman, memory, pids
        self._call, self._run = call, run
        self.keep = keep  # the probe's hook: read the copy once the gate ends, before it is removed
        self.cache = cache  # 2.4: built by `build_cache` from the base's lockfile, mounted read-only at /deps
        self.lockfile, self.base_lock, self.requirements = lockfile, base_lock, requirements

    def covers(self, checkout: Path) -> bool:
        """D2: whether the cache holds what this checkout's lockfile names, read as bytes against the base's.
        A run it does not cover is not isolated (the wiring reads this, section 3)."""
        if self.cache is not None and not self._cache_holds_the_base():
            return False
        if self.lockfile is None:
            return True
        try:
            return (checkout / self.lockfile).read_bytes() == self.base_lock
        except OSError:
            return False

    def _cache_holds_the_base(self) -> bool:
        """`build_cache` copies the requirements it installed into the cache; any other directory (`/`, say)
        holds no such file, or another one."""
        assert self.cache is not None
        try:
            return self.requirements is not None and (self.cache / "requirements.txt").read_bytes() == self.requirements
        except OSError:
            return False

    def _substituted(self) -> bool:
        return self._run is not run_tree or self._call is not _call

    def identity(self) -> Identity:
        rc, version = self._call([self.podman, "version", "--format", "{{.Client.Version}}"])
        _, rootless = self._call([self.podman, "info", "--format", "{{.Host.Security.Rootless}}"])
        there, _ = self._call([self.podman, "image", "exists", self.image])
        mode = "podman-rootless" if rootless.strip() == "true" else "podman-rootful"
        template = self.argv(["<command>"], Path("<copy>"), "<name>")
        if self.cache is not None:
            template = [a.replace(str(self.cache), "<cache>") for a in template]
        return Identity(
            mode if rc == 0 else "podman-missing",
            version.strip() if rc == 0 else "",
            platform.system(),
            self.image if there == 0 else "",
            hashlib.sha256("\0".join(template).encode()).hexdigest()[:16],
            self._substituted(),
            kernel=platform.release(),
        )

    def argv(self, command: Sequence[str], copy: Path, name: str) -> list[str]:
        flags = [
            self.podman, "run", "--rm", "--name", name,
            "--network", "none", "--http-proxy=false", "--no-hosts",
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", GATE_USER,
            "--pid", "private", "--ipc", "private", "--uts", "private",
            "--pids-limit", str(self.pids), "--memory", self.memory,
            "--tmpfs", "/tmp:rw,size=512m,mode=1777",
            "--mount", f"type=bind,src={copy},dst=/work",
            "--workdir", "/work", "--pull", "never",
        ]  # fmt: skip
        env = dict(FIXED_ENV)
        if self.cache is not None:
            flags += ["--mount", f"type=bind,src={self.cache},dst=/deps,ro"]
            env["PATH"] = "/deps/venv/bin:" + env["PATH"]
        for k, v in env.items():
            flags += ["--env", f"{k}={v}"]
        return [*flags, self.image, *command]

    def run(
        self,
        command: Sequence[str],
        checkout_copy: Path,
        *,
        timeout: float,
        cap: int,
        cancelled: Callable[[], bool],
        collect: Callable[[Path], None] | None = None,
    ) -> ProcResult:
        name = f"agentgraph-gate-{secrets.token_hex(6)}"
        with tempfile.TemporaryDirectory(prefix="agentgraph-gate-") as scratch:
            copy = Path(scratch, "work")
            shutil.copytree(checkout_copy, copy, symlinks=True, ignore=shutil.ignore_patterns(".git"))
            # 3.5: once the container's user owns the copy, the host reads a job's output back from it; a
            # checkout made private (0700) would lock it out. The scratch folder above stays private.
            copy.chmod(0o755)
            try:
                self._call([self.podman, "unshare", "chown", "-R", GATE_USER, str(copy)])
                res = self._run(
                    self.argv(command, copy, name),
                    env={k: v for k in _CLIENT_ENV if (v := os.environ.get(k)) is not None},
                    timeout=timeout,
                    cancelled=cancelled,
                    cap=cap,
                )
                if self.keep is not None:
                    self.keep(copy)
                if collect is not None:  # 3.5: what a job wrote is only in the copy, read before it goes
                    collect(copy)
                return res
            finally:
                # Killing the client on a timeout leaves the container to its monitor; remove it by name. The
                # copy goes too even if that raises (C88's class), and either one failing is an error.
                try:
                    gone, _ = self._call([self.podman, "rm", "-f", "-i", name])
                finally:
                    # The copy now belongs to a subordinate id the host user cannot delete as itself.
                    cleaned, _ = self._call([self.podman, "unshare", "rm", "-rf", str(copy)])
                _removed(name, gone, cleaned)


# D2's cache build: hash-pinned wheels only (no sdist, so no package's install script runs), no dependency
# resolution beyond the pinned list, into a venv the gate finds first on its PATH.
_BUILD = (
    "python -m venv /deps/venv && /deps/venv/bin/pip install --no-cache-dir --disable-pip-version-check"
    " --require-hashes --no-deps --only-binary=:all: -r /in/requirements.txt"
    " && cp /in/requirements.txt /in/lockfile /in/base.lock /deps/"  # its record, read by `cache_record`
)
_RECORD = ("requirements.txt", "lockfile", "base.lock")


def cache_record(cache: Path) -> dict[str, Any]:
    """Gate wiring 2.7: what `build_cache` recorded in `cache` (the base's requirements, the lockfile's path and
    its bytes at the base), as `PodmanSandbox`'s arguments. A directory no build filled has no record, so its
    sandbox covers nothing."""
    try:
        reqs, lockfile, base_lock = ((cache / name).read_bytes() for name in _RECORD)
    except OSError:
        return {"requirements": None}
    path = lockfile.decode(errors="replace").strip()
    if not path:  # a record that names no lockfile would cover every checkout
        return {"requirements": None}
    return {"requirements": reqs, "lockfile": path, "base_lock": base_lock}


def build_cache(
    requirements: bytes,
    out: Path,
    *,
    image: str = IMAGE,
    podman: str = "podman",
    call: Call = _call,
    run: Callable[..., ProcResult] = run_tree,
    timeout: float = 900.0,
    lockfile: str | None = None,
    base_lock: bytes | None = None,
) -> ProcResult:
    """Fill `out` from the base's hash-pinned requirements (for a uv project, `uv export --frozen` of the
    base's `uv.lock`) in a container of its own: the registries over the network, the requirements read-only,
    `out` the only writable mount, no host credentials or environment. `out` stays owned by the container's
    user; the gate mounts it read-only. `lockfile` (a path in the checkout) and `base_lock` (its bytes at the
    base) are recorded beside the requirements, so a checkout whose lockfile differs is not covered (2.7)."""
    name = f"agentgraph-cache-{secrets.token_hex(6)}"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="agentgraph-cache-") as scratch:
        (Path(scratch) / "requirements.txt").write_bytes(requirements)
        (Path(scratch) / "lockfile").write_bytes((lockfile or "").encode())
        (Path(scratch) / "base.lock").write_bytes((base_lock or b"") if lockfile else b"")
        # G4: the container's user owns nothing here, so it reads as "other"; the mount is read-only anyway.
        Path(scratch).chmod(0o755)
        for name in _RECORD:
            (Path(scratch) / name).chmod(0o644)
        call([podman, "unshare", "chown", "-R", GATE_USER, str(out)])
        argv = [
            podman, "run", "--rm", "--name", name, "--http-proxy=false",
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", GATE_USER,
            "--pids-limit", "512", "--memory", "2g", "--tmpfs", "/tmp:rw,size=512m,mode=1777",
            "--mount", f"type=bind,src={scratch},dst=/in,ro",
            "--mount", f"type=bind,src={out},dst=/deps",
            "--pull", "never",
        ]  # fmt: skip
        for k, v in FIXED_ENV.items():
            argv += ["--env", f"{k}={v}"]
        try:
            return run(
                [*argv, image, "sh", "-c", _BUILD],
                env={k: v for k in _CLIENT_ENV if (v := os.environ.get(k)) is not None},
                timeout=timeout,
                cancelled=lambda: False,
                cap=256 * 1024,
            )
        finally:
            gone, _ = call([podman, "rm", "-f", "-i", name])
            _removed(name, gone, 0)


def base_file(repo: Path, ref: str, path: str) -> bytes:
    """A file as the base branch's commit has it (`git show ref:path`, running no repo hook or fsmonitor),
    never as a working tree has it: what the cache is built from and a checkout is matched against (D2)."""
    res = subprocess.run(
        ["git", *NO_REPO_CODE, "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True, timeout=60
    )
    if res.returncode != 0:
        raise RunnerError(f"{path} is not in {ref}: {res.stderr.decode(errors='replace').strip()[:200]}")
    return res.stdout


GATE_BACKENDS = ("host", "podman")
IMAGE_PYTHON = "python"  # the image's interpreter, by name: on its PATH, after the cache's venv


@dataclass(frozen=True)
class GateChoice:
    """Gate wiring D1: the operator's one choice of where every gate runs agent-written code, built once by the
    CLI (`--gate-backend`, `--gate-cache`) and handed to a graph that takes `gate`. A bad combination is refused
    when it is built, before anything runs; building it starts no container. No module-level default: a
    process may hold two graphs with different choices."""

    backend: str = "host"
    cache: Path | None = None

    def __post_init__(self) -> None:
        if self.backend not in GATE_BACKENDS:
            raise ValueError(f"unknown gate backend {self.backend!r}; use one of {list(GATE_BACKENDS)}")
        if self.cache is not None and self.backend != "podman":
            raise ValueError("--gate-cache needs --gate-backend podman")
        if self.cache is not None and not Path(self.cache).is_dir():
            raise ValueError(f"the gate cache {self.cache} is not a directory")

    def sandbox(self) -> GateSandbox:
        """A sandbox of its own for each gate or job."""
        if self.backend != "podman":
            return HostSandbox()
        return PodmanSandbox(cache=self.cache, **cache_record(self.cache)) if self.cache else PodmanSandbox()

    def interpreter(self) -> str:
        """The Python a gate command names (codex review of b19356b, row 2): the image's `python`, found on the
        image's PATH (the cache's venv first), for podman; this interpreter's own path for the host. The host's
        path does not exist in the image."""
        return IMAGE_PYTHON if self.backend == "podman" else sys.executable

    def probe(self) -> Callable[[GateSandbox, Path, Callable[[], bool]], Any] | None:
        """The kernel probe for this backend: the package's whole probe for podman (D2), none for the host."""
        if self.backend != "podman":
            return None
        from agentgraph.runners.kernel_probe import run  # the trusted package's own (D2a)

        return run


# Gate wiring 3.1, D3: the machine's reasons a gate is not isolated, before `gate_reason`'s identity and kernel ones
HOST_SANDBOX = "host sandbox"
NOT_LINUX = "not Linux"
PODMAN_MISSING = "podman missing"
PODMAN_ROOTFUL = "podman rootful"
NOT_COVERED = "the cache does not cover this checkout"


def why_not_isolated(
    sandbox: GateSandbox, ident: Identity, covered: bool | None, probe: str | None, probe_wired: bool
) -> str | None:
    """The one fixed reason a gate on `sandbox` (whose identity is `ident`) is not isolated, or None when it
    is: host sandbox, not Linux, podman missing, podman rootful, no entry, a cache that does not cover the
    checkout (`covered` False; None when no checkout was named), then the kernel rule's. `probe` is the
    probe's result, None when not run yet (the dry run), when a wired probe counts as clean."""
    if isinstance(sandbox, HostSandbox) or ident.backend == "host":
        return HOST_SANDBOX
    if ident.os != "Linux":
        return NOT_LINUX
    if ident.backend == "podman-missing":
        return PODMAN_MISSING
    if ident.backend == "podman-rootful":
        return PODMAN_ROOTFUL
    reason = gate_reason(ident.key(), ident.kernel, probe, probe_wired)
    if reason is not None and reason.startswith(NO_ENTRY):
        return reason
    return NOT_COVERED if covered is False else reason


@dataclass(frozen=True)
class Readiness:
    """Whether a gate can be isolated on this machine (D3), for `--dry-run` and `graph gate-status`."""

    identity: str
    entry: bool
    kernel: str
    covered: bool | None
    probe_wired: bool
    reason: str | None


def readiness(sandbox: GateSandbox, probe: object, checkout: Path | None = None) -> Readiness:
    """`sandbox`'s readiness, asking its engine only the identity's questions: no container starts."""
    ident = sandbox.identity()
    covered = sandbox.covers(checkout) if checkout is not None else None
    reason = why_not_isolated(sandbox, ident, covered, None, probe is not None)
    entry = not (gate_reason(ident.key(), ident.kernel, None, True) or "").startswith(NO_ENTRY)
    return Readiness(ident.key(), entry, ident.kernel, covered, probe is not None, reason)


def gate_readiness(choice: GateChoice, checkout: Path | None = None) -> Readiness:
    """The readiness of the gate `choice` builds, for `checkout` when one is named (gate wiring 3.1)."""
    return readiness(choice.sandbox(), choice.probe(), checkout)
