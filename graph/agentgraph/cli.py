"""`graph`: start, steer and inspect runs from the command line (design D8).

    graph [--db PATH] [--dry-run] start --goal G --entry AGENT [--graph module:callable]
    graph ping RUN --to AGENT --message TEXT
    graph pause|resume|cancel RUN
    graph status [RUN] [--json]
    graph serve [--graph module:callable] [--host H] [--port P]

The database is `--db`, else AGENTGRAPH_DB, else data/agentgraph.db. Every command exits 0 on
success and non-zero with a one-line error. `--dry-run` validates everything, prints what would
happen (for start and serve, each agent's runner, permission and exact argv, built by the same code
the worker uses) and writes nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import importlib
import inspect
import json
import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from agentgraph.core import HUMAN, Control, Limits, Node, Orchestrator, RunContext, Store, check_graph

GRAPHS = {
    "scripted": "agentgraph.examples.demo_graph:scripted_graph",
    "live": "agentgraph.examples.demo_graph:live_graph",
}
DEFAULT_GRAPH = GRAPHS["scripted"]


class CliError(Exception):
    pass


def load_env_file(path: str) -> None:
    """KEY=VALUE lines; real environment variables take precedence."""
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def mode(args) -> str:
    m = getattr(args, "mode", None) or os.environ.get("AGENTGRAPH_MODE") or "scripted"
    if m not in GRAPHS:
        raise CliError(f"unknown mode {m!r}; use one of {sorted(GRAPHS)}")
    return m


LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


def db_path(args) -> str:
    return os.path.abspath(args.db or os.environ.get("AGENTGRAPH_DB") or "data/agentgraph.db")


def runs_db_path(args) -> str:
    return os.path.abspath(args.runs_db or os.path.join(os.path.dirname(db_path(args)), "runs.db"))


def gate_choice(args) -> tuple[Any, bool]:
    """Gate wiring D1: the operator's choice of gate backend, built once, and whether it was chosen (by the flag
    or `AGENTGRAPH_GATE_BACKEND`, the flag winning) rather than defaulted. This is the one read of the
    variable; no child environment carries it. A bad combination is refused here, before anything runs."""
    from agentgraph.runners.env import GATE_BACKEND_VAR
    from agentgraph.runners.sandbox import GateChoice

    backend = getattr(args, "gate_backend", None) or os.environ.get(GATE_BACKEND_VAR) or None
    cache = getattr(args, "gate_cache", None)
    try:
        choice = GateChoice(backend or "host", Path(cache).resolve() if cache else None)
    except ValueError as e:
        raise CliError(str(e)) from None
    if choice.cache is not None:
        refuse_a_cache_inside(choice.cache, args)
    return choice, backend is not None


def _repo_places(where: Path) -> list[tuple[str, Path]]:
    """The repository `where` is in and each of its worktrees (none when it is in no repository), asked of git
    with no repo hook or fsmonitor. Any other failure is a refusal: the cache check never skips silently."""
    from agentgraph.runners.worktree import NO_REPO_CODE

    def git(cwd: Path, *argv: str) -> str | None:
        try:
            res = subprocess.run(
                ["git", *NO_REPO_CODE, "-C", str(cwd), *argv], capture_output=True, text=True, timeout=60
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise CliError(f"cannot tell where the repository of {cwd} is: {e}") from None
        if res.returncode == 0:
            return res.stdout
        if "not a git repository" in res.stderr:
            return None
        raise CliError(f"cannot tell where the repository of {cwd} is: {res.stderr.strip()[:200]}")

    start = where if where.is_dir() else where.parent
    top = git(start, "rev-parse", "--show-toplevel")
    if top is None or not top.strip():
        return []
    repo = Path(top.strip())
    listing = git(repo, "worktree", "list", "--porcelain") or ""
    worktrees = [Path(line[9:]) for line in listing.splitlines() if line.startswith("worktree ")]
    return [("the repository", repo)] + [("a worktree", w) for w in worktrees]


def refuse_a_cache_inside(
    cache: Path, args, workdirs: list[str] | tuple[str, ...] = (), repos: list[Path] | tuple[Path, ...] = ()
) -> None:
    """Gate wiring 2.7, D2b: a gate cache and the places a run or an agent writes stay apart: the state
    directory, the repository this command runs in and every agent's workdir is in, and each of their
    worktrees, and each repository in `repos` (the one a cache is built for) and its worktrees. The cache may be
    in none of them, nor hold one, each path read through links first."""
    places = [("the state directory", Path(db_path(args)).parent), *_repo_places(Path.cwd())]
    for repo in repos:
        places += _repo_places(repo)
    for workdir in workdirs:
        places += [("an agent's workdir", Path(workdir)), *_repo_places(Path(workdir))]
    where = cache.resolve()
    for what, place in places:
        place = place.resolve()
        if where == place or place in where.parents:
            raise CliError(
                f"the gate cache {cache} is inside {what} {place}; keep it outside the repository, its worktrees, "
                "every agent's workdir and the state directory"
            )
        if where in place.parents:
            raise CliError(f"the gate cache {cache} contains {what} {place}; keep the two apart")


def load_graph(spec: str, gate: Any = None, chosen: bool = False) -> list[Node]:
    """Build the graph `module:callable`. A callable that takes `gate` gets the gate choice (gate wiring D1);
    a podman choice the operator made, with a callable that takes none, is refused rather than run on the
    host sandbox."""
    mod_name, _, fn_name = spec.partition(":")
    if not mod_name or not fn_name:
        raise CliError(f"--graph must look like module:callable, got {spec!r}")
    try:
        mod = importlib.import_module(mod_name)
    except ImportError as e:
        raise CliError(f"cannot import graph module {mod_name!r}: {e}") from None
    fn = getattr(mod, fn_name, None)
    if not callable(fn):
        raise CliError(f"{mod_name!r} has no callable {fn_name!r}")
    takes_gate = "gate" in inspect.signature(fn).parameters
    if chosen and getattr(gate, "backend", "host") == "podman" and not takes_gate:
        raise CliError(
            f"--gate-backend podman was chosen, but graph {spec} does not take a `gate`, so its gates would run "
            "in the host sandbox"
        )
    with contextlib.redirect_stdout(sys.stderr):  # a graph's own chatter must not corrupt --json output
        nodes = fn(gate=gate) if takes_gate and gate is not None else fn()
    if not isinstance(nodes, list) or not all(isinstance(n, Node) for n in nodes):
        raise CliError(f"{spec} must return a list of Node")
    return nodes


def limits_from(args) -> Limits:
    allow_sv = bool(getattr(args, "allow_same_vendor", False)) or os.environ.get("AGENTGRAPH_ALLOW_SAME_VENDOR") == "1"
    return Limits(
        allow_same_vendor=allow_sv,
        allow_full=bool(getattr(args, "allow_full", False)),
        allow_unprobed=bool(getattr(args, "allow_unprobed", False)),
        dogfood=bool(getattr(args, "dogfood", False)),
    )


def validated(args) -> tuple[list[Node], Limits]:
    choice, chosen = gate_choice(args)
    nodes = load_graph(args.graph or GRAPHS[mode(args)], choice, chosen)
    if getattr(choice, "cache", None) is not None:  # 2.7: nor inside any agent's repository
        refuse_a_cache_inside(choice.cache, args, [n.workdir for n in nodes if n.workdir])
    limits = limits_from(args)
    try:
        check_graph(nodes, limits)
    except ValueError as e:
        raise CliError(str(e)) from None
    if limits.allow_unprobed:
        from agentgraph.runners.headless import grant_unprobed

        grant_unprobed(nodes)
    entry = getattr(args, "entry", None)
    if entry is not None and entry not in {n.name for n in nodes}:
        raise CliError(f"unknown entry agent {entry!r}; agents: {sorted(n.name for n in nodes)}")
    return nodes, limits


def plan(nodes: list[Node]) -> list[dict]:
    """What each agent would run: the same `command()` the runner uses when it works."""
    out = []
    for n in nodes:
        runner = n.runner
        item = {
            "agent": n.name,
            "runner": getattr(runner, "name", type(runner).__name__),
            "vendor": getattr(runner, "vendor", None),
            "permission": getattr(runner, "permission", n.permission),
            "workdir": n.workdir,
            "argv": None,
        }
        command = getattr(runner, "command", None)
        if command is not None:
            item["argv"] = command(RunContext("<dry-run>", n.name, workdir=n.workdir), "<scratch>").argv
        elif (fixed := getattr(runner, "command_argv", None)) is not None:
            item["argv"] = list(fixed)
        verifier: Any = runner
        if getattr(verifier, "role", None) == "verifier" and getattr(verifier, "test_command", None):
            item["gate"] = gate_readiness_of(verifier.sandbox, verifier.kernel_probe)  # gate wiring 3.2
        out.append(item)
    return out


def gate_readiness_of(sandbox: Any, probe: Any) -> dict:
    """A gate's readiness on this machine (gate wiring D3), as plain data: the engine is asked only its
    identity's questions, so no container starts."""
    from agentgraph.runners.sandbox import readiness

    return dataclasses.asdict(readiness(sandbox, probe))


def gate_line(ready: dict) -> str:
    return "gate: isolated" if ready["reason"] is None else f"gate: not isolated ({ready['reason']})"


def print_plan(agents: list[dict], as_json: bool, header: str) -> None:
    if as_json:
        print(json.dumps({"dry_run": True, "action": header, "agents": agents}, indent=1))
        return
    print(f"dry run: {header}; nothing written")
    for a in agents:
        argv = " ".join(a["argv"]) if a["argv"] else "(in-process)"
        print(f"  {a['agent']}: {a['runner']} [{a['permission']}] {argv}")
        if "gate" in a:
            print(f"    {gate_line(a['gate'])}")


def ro_connect(path: str) -> sqlite3.Connection | None:
    if not os.path.exists(path):
        return None
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def require_run(path: str, run_id: str) -> str:
    con = ro_connect(path)
    if con is None:
        raise CliError(f"no database at {path}")
    try:
        row = con.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
    finally:
        con.close()
    if not row:
        raise CliError(f"no run {run_id!r} in {path}")
    return row["status"]


# ---- commands ----------------------------------------------------------------


def cmd_start(args) -> int:
    nodes, _ = validated(args)
    if args.dry_run:
        print_plan(plan(nodes), args.json, f"start run with goal {args.goal!r} at {args.entry!r}")
        return 0
    path = db_path(args)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    store = Store(path)
    try:
        print(Control(store).start_run(args.goal, args.entry))
    except ValueError as e:  # e.g. the database was registered by a different graph
        raise CliError(str(e)) from None
    finally:
        store.close()
    return 0


def cmd_gate_cache_build(args) -> int:
    """Gate wiring 2.7, D2b: fill a gate cache from the files the base ref has (never a working tree), in a
    container of its own (`build_cache`), at a place outside the repository, its worktrees and the state
    directory."""
    from agentgraph.core.types import RunnerError
    from agentgraph.runners import sandbox

    out = Path(args.dir).resolve()
    found = _repo_places(Path(args.repo or ".").resolve())  # the target first: the cache is checked against it
    if not found:
        raise CliError(f"{args.repo or Path.cwd()} is not in a git repository")
    repo = found[0][1]
    refuse_a_cache_inside(out, args, repos=[repo])
    try:
        reqs = sandbox.base_file(repo, args.base, args.requirements)
        base_lock = sandbox.base_file(repo, args.base, args.lockfile)
    except RunnerError as e:
        raise CliError(str(e)) from None
    if getattr(args, "dry_run", False):
        print(f"dry run: would build a gate cache at {out} from {args.requirements} and {args.lockfile} at {args.base}")
        return 0
    try:
        res = sandbox.build_cache(reqs, out, lockfile=args.lockfile, base_lock=base_lock)
    except (OSError, RunnerError) as e:  # no podman, say
        raise CliError(f"the cache build could not run: {e}") from None
    if res.returncode != 0:
        print(res.stdout[-4000:] + res.stderr[-4000:], file=sys.stderr)
        raise CliError(f"the cache build exited {res.returncode}")
    print(out)
    return 0


def cmd_gate_status(args) -> int:
    """Gate wiring 3.2: whether the gate the operator's choice builds is isolated on this machine, and why
    not; read-only, and no container starts."""
    from agentgraph.runners.sandbox import gate_readiness

    choice, _ = gate_choice(args)
    ready = dataclasses.asdict(gate_readiness(choice))
    if args.json:
        print(json.dumps(ready, indent=1))
        return 0
    print(gate_line(ready))
    print(f"identity: {ready['identity']}")
    print(f"kernel: {ready['kernel'] or 'unknown'}")
    return 0


def _steer(args, what: str, fn) -> int:
    path = db_path(args)
    status = require_run(path, args.run)
    if args.dry_run:
        print(f"dry run: would {what} run {args.run} (now {status}); nothing written")
        return 0
    store = Store(path)
    try:
        fn(Control(store))
    except ValueError as e:
        raise CliError(str(e)) from None
    finally:
        store.close()
    return 0


def cmd_ping(args) -> int:
    return _steer(args, f"send {args.message!r} to {args.to}", lambda c: c.ping(args.run, args.to, args.message))


def cmd_set(status: str, verb: str):
    def run(args) -> int:
        return _steer(args, verb, lambda c: c.set_status(args.run, status))

    return run


def cmd_status(args) -> int:
    con = ro_connect(db_path(args))
    if con is None:
        print("[]" if args.json else "no runs")
        return 0
    try:
        if args.run:
            out = run_detail(con, args.run, runs_db_path(args))
            if out is None:
                raise CliError(f"no run {args.run!r}")
        else:
            out = run_list(con)
    finally:
        con.close()
    if args.json:
        print(json.dumps(out, indent=1, default=str))
    elif args.run:
        r = out["run"]  # type: ignore[index]
        print(f"{r['id']} {r['status']} calls={r['calls']} hops={r['hops']} goal={r['goal']!r}")
        for a in out["asks"]:  # type: ignore[index]
            print(f"  question from {a['sender']}: {a['content']}")
    else:
        for r in out:  # type: ignore[union-attr]
            asks = f" asks={len(r['asks'])}" if r["asks"] else ""
            print(f"{r['id']}  {r['status']:9} calls={r['calls']:<3} {r['goal'][:60]!r}{asks}")
    return 0


def run_list(con: sqlite3.Connection) -> list[dict]:
    runs = [dict(r) for r in con.execute("SELECT * FROM runs ORDER BY updated DESC LIMIT 200")]
    for r in runs:
        r["asks"] = [
            dict(a)
            for a in con.execute(
                "SELECT id, sender, content FROM messages WHERE run_id=? AND recipient=? AND status='queued'",
                (r["id"], HUMAN),
            )
        ]
        r["dead"] = con.execute(
            "SELECT COUNT(*) FROM messages WHERE run_id=? AND status='dead'", (r["id"],)
        ).fetchone()[0]
    return runs


def run_detail(con: sqlite3.Connection, run_id: str, runs_db: str) -> dict | None:
    row = con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        return None
    detail: dict[str, Any] = {"run": dict(row)}
    detail["asks"] = [
        dict(a)
        for a in con.execute(
            "SELECT id, sender, content FROM messages WHERE run_id=? AND recipient=? AND status='queued'",
            (run_id, HUMAN),
        )
    ]
    detail["events"] = [
        dict(e)
        for e in con.execute(
            "SELECT ts, agent, kind, detail FROM events WHERE run_id=? ORDER BY id DESC LIMIT 100", (run_id,)
        )
    ]
    rc = ro_connect(runs_db)
    detail["records"] = []
    if rc is not None:
        try:
            detail["records"] = [
                dict(r) for r in rc.execute("SELECT * FROM run_records WHERE run_id=? ORDER BY id", (run_id,))
            ]
        except sqlite3.OperationalError:
            pass
        finally:
            rc.close()
    return detail


def cmd_serve(args) -> int:
    load_env_file(os.environ.get("AGENTGRAPH_ENV", "agentgraph.env"))
    if args.host is None:
        args.host = os.environ.get("HOST", "127.0.0.1")
    if args.port is None:
        args.port = int(os.environ.get("PORT", "8765"))
    nodes, limits = validated(args)
    if mode(args) == "scripted" and not args.graph:  # the demo agents answer instantly; keep retries quick
        limits.lease_seconds, limits.retry_base = 5, 0.2
    else:
        limits.lease_seconds = args.lease_seconds
    if args.max_calls is not None:
        limits.max_calls = args.max_calls
    limits.max_run_seconds = args.max_run_seconds
    if args.dry_run:
        print_plan(plan(nodes), args.json, f"serve on {args.host}:{args.port}")
        return 0
    from agentgraph.core.redaction import MIN_TOKEN

    token = os.environ.get("MONITOR_TOKEN")
    if token is not None and len(token) < MIN_TOKEN:  # never echoed
        raise CliError(f"MONITOR_TOKEN has {len(token)} characters; use at least {MIN_TOKEN}")
    if args.host not in LOOPBACK and not token:  # runner hardening 3.5
        raise CliError(
            f"serving on {args.host} reaches beyond this machine, so it needs MONITOR_TOKEN set to a secret of at "
            f"least {MIN_TOKEN} characters (on Fly: fly secrets set MONITOR_TOKEN=...); or use --host 127.0.0.1"
        )
    asyncio.run(serve(args, nodes, limits))
    return 0


async def serve(args, nodes: list[Node], limits: Limits) -> None:
    from agentgraph.console.server import Console, load_or_create_token
    from agentgraph.notify import Notifier

    path = db_path(args)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    orc = Orchestrator(nodes, path, limits, runs_db=runs_db_path(args))
    orc.start()
    token = load_or_create_token(os.path.dirname(path))
    server = Console(path, token).serve(args.host, args.port, background=True)
    shown = os.environ.get("PUBLIC_URL") or f"http://{args.host}:{server.server_address[1]}"
    print(f"agentgraph [{mode(args)}] db={path}", flush=True)
    print(f"workers: {orc.workers()}", flush=True)
    where = "MONITOR_TOKEN" if os.environ.get("MONITOR_TOKEN") else os.path.join(os.path.dirname(path), "console_token")
    print(f"console: {shown}   (sign in with the token in {where})", flush=True)  # never the token (hardening 3.4)
    tasks = []
    notifier = Notifier.from_env(path)
    if notifier:
        tasks.append(asyncio.create_task(notifier.run()))
    else:
        print("notifications: off (set NTFY_TOPIC to enable)", flush=True)
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows: Ctrl-C raises KeyboardInterrupt instead
            pass
    try:
        await stop.wait()
    finally:
        for t in tasks:
            t.cancel()
        server.shutdown()
        await orc.stop()  # in-flight runners are told to stop; their messages are retried after restart
        orc.close()
        print("stopped", flush=True)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="graph", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--db", help="mailbox database (default: AGENTGRAPH_DB or data/agentgraph.db)")
    ap.add_argument("--runs-db", help="run-records database (default: runs.db next to the mailbox)")
    ap.add_argument("--dry-run", action="store_true", help="validate and print what would happen; write nothing")
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)  # also accepted after the command
    common.add_argument("--db", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    common.add_argument(
        "--dry-run", action="store_true", default=argparse.SUPPRESS, help="validate and print; write nothing"
    )

    def graph_opts(p):
        p.add_argument("--graph", help="module:callable returning the nodes (default: the demo graph for --mode)")
        p.add_argument(
            "--mode", choices=sorted(GRAPHS), help="scripted or live demo graph (default: AGENTGRAPH_MODE or scripted)"
        )
        p.add_argument(
            "--allow-same-vendor",
            action="store_true",
            help="let a verifier, judge or auditor share its implementer's vendor; its pass then counts only "
            "as 'inconclusive (same vendor)' and the run ends inconclusive",
        )
        p.add_argument("--allow-full", action="store_true", help="permit agents with full permission")
        p.add_argument(
            "--dogfood",
            action="store_true",
            help="agentgraph's own dogfood only (needs --allow-full): a passing test gate that is not isolated is "
            "accepted as 'inconclusive (gate not isolated), accepted for dogfood', never as a pass",
        )
        p.add_argument(
            "--allow-unprobed",
            action="store_true",
            help="run a CLI whose flags have no probe evidence (codex, gemini, opencode, an unprobed claude version), at any level",
        )
        p.add_argument(
            "--gate-backend",
            choices=["host", "podman"],
            help="where every test gate runs agent-written code (default: AGENTGRAPH_GATE_BACKEND or host); "
            "podman needs a graph that takes `gate`",
        )
        p.add_argument("--gate-cache", help="with --gate-backend podman: a dependency cache from `build_cache`")
        p.add_argument("--json", action="store_true", help="with --dry-run: print the plan as JSON")

    p = sub.add_parser("start", help="start a run", parents=[common])
    p.add_argument("--goal", required=True)
    p.add_argument("--entry", required=True, help="the agent that gets the goal")
    graph_opts(p)
    p.set_defaults(fn=cmd_start)

    p = sub.add_parser("ping", help="send an instruction to an agent (answers open questions)", parents=[common])
    p.add_argument("run")
    p.add_argument("--to", required=True)
    p.add_argument("--message", required=True)
    p.set_defaults(fn=cmd_ping)

    for name, status, verb in (
        ("pause", "paused", "pause"),
        ("resume", "running", "resume"),
        ("cancel", "cancelled", "cancel"),
    ):
        p = sub.add_parser(name, help=f"{verb} a run", parents=[common])
        p.add_argument("run")
        p.set_defaults(fn=cmd_set(status, verb))

    p = sub.add_parser(
        "accept", help="the human gate: accept a run whose test gate passed but is not isolated", parents=[common]
    )
    p.add_argument("run")
    p.set_defaults(fn=lambda args: _steer(args, "accept", lambda c: c.accept(args.run)))
    p = sub.add_parser("reject", help="the human gate: reject a run whose test gate is not isolated", parents=[common])
    p.add_argument("run")
    p.add_argument("--why", default="")
    p.set_defaults(fn=lambda args: _steer(args, "reject", lambda c: c.reject(args.run, args.why)))

    p = sub.add_parser(
        "gate-status", help="whether a test gate would be isolated on this machine, and why not", parents=[common]
    )
    p.add_argument("--gate-backend", choices=["host", "podman"], help="default: AGENTGRAPH_GATE_BACKEND or host")
    p.add_argument("--gate-cache", help="with --gate-backend podman: a dependency cache from `build_cache`")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_gate_status)

    p = sub.add_parser("gate-cache", help="the podman gate's dependency cache", parents=[common])
    cache_sub = p.add_subparsers(dest="cache_cmd", required=True)
    p = cache_sub.add_parser(
        "build", help="fill a cache from the base ref's hash-pinned requirements", parents=[common]
    )
    p.add_argument("--base", required=True, help="the approved base ref the files are read at (never a working tree)")
    p.add_argument("--requirements", required=True, help="hash-pinned requirements file, as a path in the repo")
    p.add_argument(
        "--lockfile", required=True, help="the lockfile a checkout must match to be covered, as a path in the repo"
    )
    p.add_argument("--repo", help="the repository (default: the one this command runs in)")
    p.add_argument("dir", help="the cache directory: outside the repository, its worktrees and the state directory")
    p.set_defaults(fn=cmd_gate_cache_build)

    p = sub.add_parser("status", help="show runs", parents=[common])
    p.add_argument("run", nargs="?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("serve", help="run workers, the web console and notifications", parents=[common])
    graph_opts(p)
    p.add_argument("--host", help="default: HOST or 127.0.0.1")
    p.add_argument("--port", type=int, help="default: PORT or 8765; 0 picks a free port")
    p.add_argument("--lease-seconds", type=float, default=300.0, help="live mode lease (default 300)")
    p.add_argument("--max-calls", type=int, help=f"agent calls per run (default {Limits().max_calls})")
    p.add_argument("--max-run-seconds", type=float, help="wall clock for each whole run (default: none)")
    p.set_defaults(fn=cmd_serve)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.fn(args)
    except CliError as e:
        print(f"graph: error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
