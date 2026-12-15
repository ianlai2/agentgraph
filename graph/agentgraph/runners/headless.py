"""Headless runner: drives a terminal coding agent's non-interactive mode (design D3).

One invocation = build argv (cli_specs) -> write the prompt and generated files to a private temp
dir -> run as an owned process tree with an allowlisted environment (procs, env) -> parse that CLI's
output -> extract and return the Action. No LLM SDK is imported anywhere.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentgraph.core.prompt import render_prompt
from agentgraph.core.types import (
    ACTION_SCHEMA,
    AgentInput,
    InvalidAction,
    RunContext,
    RunnerAuthError,
    RunnerError,
    RunnerRateLimited,
    RunnerTimeout,
    RunResult,
)

from .cli_specs import SPECS, build, valid_session, vendor_of_model, windows_refusal
from .env import child_env, redact
from .procs import DEFAULT_CAP, ProcResult, run_tree

AUTH = re.compile(
    r"\b401\b|unauthori[sz]ed|not logged in|please (run )?/?log ?in|invalid api key|set an auth method"
    r"|missing bearer|authentication (failed|required)|credentials? (not found|expired)",
    re.IGNORECASE,
)
RATE = re.compile(r"\b429\b|rate.?limit|too many requests|quota exceeded|usage limit|overloaded", re.IGNORECASE)

REPLY_RULES = (
    "\n\nReply with ONLY one JSON object, no prose and no code fences, matching this JSON schema:\n"
    + json.dumps(ACTION_SCHEMA)
)


@dataclass
class Parsed:
    text: str | None  # the agent's final message
    session_id: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    error: str | None = None  # the CLI reported an error (is_error, error event, ...)
    extra: dict[str, Any] = field(default_factory=dict)


def _json_lines(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def parse_claude(res: ProcResult, last_message: str | None) -> Parsed:
    try:
        d = json.loads(res.stdout)
    except json.JSONDecodeError:
        return Parsed(None, error=(res.stderr or res.stdout).strip() or f"exit {res.returncode}, no JSON output")
    u = d.get("usage") or {}
    tin = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    text = d.get("structured_output")
    text = json.dumps(text) if isinstance(text, dict) else d.get("result")
    err = str(d.get("result") or d.get("subtype")) if d.get("is_error") else None
    return Parsed(
        text, d.get("session_id"), tin or None, u.get("output_tokens"), err, {"cost_usd": d.get("total_cost_usd")}
    )


def parse_codex(res: ProcResult, last_message: str | None) -> Parsed:
    events = _json_lines(res.stdout)
    sid = next((e.get("thread_id") for e in events if e.get("type") == "thread.started"), None)
    usage = next((e.get("usage") for e in reversed(events) if e.get("type") == "turn.completed"), None) or {}
    msgs = [
        e["item"].get("text")
        for e in events
        if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") == "agent_message"
    ]
    errors = [e.get("message") or json.dumps(e) for e in events if e.get("type") in ("error", "turn.failed")]
    text = last_message if last_message else (msgs[-1] if msgs else None)
    err = None
    if res.returncode not in (0, None) or (errors and not text):
        err = "; ".join(str(x) for x in errors[-3:]) or res.stderr.strip() or f"exit {res.returncode}"
    tin = (usage.get("input_tokens") or 0) or None
    return Parsed(text, sid, tin, usage.get("output_tokens"), err)


def parse_gemini(res: ProcResult, last_message: str | None) -> Parsed:
    for blob in (res.stdout, res.stderr):
        start = blob.find("{")
        if start < 0:
            continue
        try:
            d = json.loads(blob[start:])
        except json.JSONDecodeError:
            continue
        if "error" in d:
            e = d["error"]
            return Parsed(None, d.get("session_id"), error=f"{e.get('message')} (code {e.get('code')})")
        tin = tout = 0
        for m in ((d.get("stats") or {}).get("models") or {}).values():
            t = m.get("tokens") or {}
            tin += int(t.get("prompt") or 0)
            tout += int(t.get("candidates") or 0)
        return Parsed(d.get("response"), d.get("session_id"), tin or None, tout or None)
    return Parsed(None, error=(res.stderr or res.stdout).strip() or f"exit {res.returncode}, no JSON output")


def parse_opencode(res: ProcResult, last_message: str | None) -> Parsed:
    events = _json_lines(res.stdout)
    sid = next((e.get("sessionID") for e in events if e.get("sessionID")), None)
    texts = [(e.get("part") or {}).get("text") for e in events if e.get("type") == "text"]
    tin = tout = 0
    for e in events:
        t = (e.get("part") or {}).get("tokens") or {}
        tin += int(t.get("input") or 0)
        tout += int(t.get("output") or 0)
    errors = [json.dumps(e) for e in events if e.get("type") == "error"]
    err = None
    if res.returncode not in (0, None) or (errors and not texts):
        err = "; ".join(errors[-3:]) or res.stderr.strip() or f"exit {res.returncode}"
    return Parsed(texts[-1] if texts else None, sid, tin or None, tout or None, err)


PARSERS = {
    "claude-cli": parse_claude,
    "codex-cli": parse_codex,
    "gemini-cli": parse_gemini,
    "opencode-cli": parse_opencode,
}


def extract_action(text: str) -> dict:
    """The whole text as JSON if it is an object; otherwise the first JSON object inside it."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`").removeprefix("json").strip()
    try:
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(text, i)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                return obj
    raise ValueError("no JSON object in the output")


class HeadlessRunner:
    """Runner for `claude-cli`, `codex-cli`, `gemini-cli` and `opencode-cli`."""

    def __init__(
        self,
        cli: str,
        model: str | None = None,
        permission: str = "read-only",
        *,
        exe: list[str] | None = None,
        timeout: float = 1800.0,
        test_command: str | None = None,
        cap: int = DEFAULT_CAP,
        cli_version: str | None = None,
        platform: str = sys.platform,
    ):
        if cli not in SPECS:
            raise ValueError(f"unknown CLI runner {cli!r}; known: {sorted(SPECS)}")
        self.spec = SPECS[cli]
        self.name = cli
        # The vendor of the pinned model, never of the CLI (the user's item 9); None when it cannot be told,
        # recorded with each call; it decides nothing (proof verification replaced the vendor gate).
        self.vendor: str | None = vendor_of_model(model)
        self.vendor_why = (
            f"it runs {cli} with no pinned model (use {cli}:<model>)"
            if not model
            else f"its model {model!r} is from no vendor agentgraph knows, or its prefix contradicts its name"
        )
        self.model = model
        self.platform = platform  # the system the CLI runs on: its sandbox flags, and whether it may run
        self.permission = permission
        self.timeout = timeout
        self.test_command = test_command
        self.cap = cap
        self.cli_version = cli_version
        self.exe = exe or [shutil.which(self.spec.exe) or self.spec.exe]
        self._sessions: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()
        self._raw_count = 0
        self.notices: list[str] = []  # e.g. rejected session ids; surfaced as events by callers
        self.allow_unprobed = False  # set by `grant_unprobed` when the graph runs with --allow-unprobed

    @property
    def runs_agent_code(self) -> bool:
        """An edit agent that may run a test command can edit a test and run it: code as the user (D3)."""
        return self.permission == "edit" and bool(self.test_command)  # `full` has its own check

    @property
    def unprobed_why(self) -> str:
        if not self.spec.probed:
            return "that CLI's permission flags have no probe evidence (only claude does)"
        probed = ", ".join(sorted(self.spec.probed_versions))
        return f"its version {self.cli_version or '(unknown)'} is not one the probe covered ({probed})"

    @property
    def refused_why(self) -> str | None:
        """Why this runner may not run here at any level, whatever the graph allows (checked by check_graph)."""
        return windows_refusal(self.name, self.cli_version, self.model, self.platform)

    @property
    def unprobed(self) -> bool:
        """It would run on flags nobody has checked against the real CLI: at any level, since `read-only` is
        the vendor's own sandbox mode, unprobed like the rest (runner hardening 1.1)."""
        return not self.spec.probed or self.cli_version not in self.spec.probed_versions

    def command(self, ctx: RunContext, scratch: str = "<scratch>"):
        """The invocation this runner would make now; used by the worker and by --dry-run alike."""
        with self._lock:
            sid = self._sessions.get((ctx.run_id, ctx.agent))
        return build(
            self.name,
            exe=self.exe,
            scratch=scratch,
            workdir=ctx.workdir or scratch,
            permission=self.permission,
            model=self.model,
            platform=self.platform,
            session_id=sid,
            test_command=self.test_command,
            action_schema=ACTION_SCHEMA,
            trust_workdir=self.allow_unprobed,
        )

    def _keep_raw(self, ctx: RunContext, stdout: str) -> None:
        """With AGENTGRAPH_RAW_DIR set, keep each invocation's raw stdout (redacted) for fixture refreshes."""
        raw_dir = os.environ.get("AGENTGRAPH_RAW_DIR")
        if not raw_dir:
            return
        with self._lock:
            self._raw_count += 1
            n = self._raw_count
        Path(raw_dir).mkdir(parents=True, exist_ok=True)
        name = f"{self.name}-{ctx.agent}-a{ctx.attempt}-{n:03d}.stdout"
        Path(raw_dir, name).write_bytes(redact(stdout, limit=len(stdout) + 1).encode("utf-8"))

    def run(self, inp: AgentInput, ctx: RunContext) -> RunResult:
        scratch = tempfile.mkdtemp(prefix="agentgraph-")
        try:
            inv = self.command(ctx, scratch)
            _refuse_cmd_reparsing(inv.argv, ctx.workdir or scratch)
            if inv.rejected_session:
                self.notices.append(f"rejected session id {inv.rejected_session!r}; started a fresh session")
            prompt = (f"{inp.system}\n\n" if inp.system else "") + render_prompt(inp) + REPLY_RULES
            Path(scratch, "prompt.md").write_bytes(prompt.encode("utf-8"))  # byte-exact on every OS
            for path, content in inv.files.items():
                Path(path).write_bytes(content.encode("utf-8"))
            res = run_tree(
                inv.argv,
                cwd=ctx.workdir or scratch,
                env=ctx.env if ctx.env is not None else child_env(),
                stdin_path=inv.stdin_path,
                timeout=self.timeout,
                cancelled=ctx.cancelled,
                cap=self.cap,
            )
            last = None
            if inv.output_path and Path(inv.output_path).exists():
                last = Path(inv.output_path).read_text(encoding="utf-8", errors="replace").strip() or None
            self._keep_raw(ctx, res.stdout)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

        if res.cancelled:
            raise RunnerError(f"{self.spec.exe} stopped: run cancelled or lease lost")
        if res.timed_out:
            raise RunnerTimeout(f"{self.spec.exe} exceeded {self.timeout:g}s and was killed with its process tree")
        if res.overflowed:
            raise RunnerError(f"{self.spec.exe} wrote more output than allowed and was killed with its process tree")
        p = PARSERS[self.name](res, last)
        if p.error or res.returncode not in (0, None):
            msg = redact(p.error or res.stderr or res.stdout or f"exit {res.returncode}")
            blob = f"{p.error or ''}\n{res.stderr}\n{res.stdout}"
            if AUTH.search(blob):
                raise RunnerAuthError(f"{self.spec.exe} is not authenticated: {msg}")
            if RATE.search(blob):
                raise RunnerRateLimited(f"{self.spec.exe} hit a rate limit: {msg}")
            raise RunnerError(f"{self.spec.exe} exited {res.returncode}: {msg}")
        if not p.text:
            raise InvalidAction(f"{self.spec.exe} produced no final message: {redact(res.stdout)}")
        try:
            action = extract_action(p.text)
        except ValueError:
            raise InvalidAction(f"{self.spec.exe} output is not an Action: {redact(p.text)}") from None
        if p.session_id and valid_session(self.name, p.session_id):
            with self._lock:
                self._sessions[(ctx.run_id, ctx.agent)] = p.session_id
        meta = {
            "vendor": self.vendor,
            "model": self.model,
            "cli_version": self.cli_version,
            "session_id": p.session_id,
            "tokens_in": p.tokens_in,
            "tokens_out": p.tokens_out,
            **p.extra,
        }
        return RunResult(action, meta)


CMD_SHIMS = (".cmd", ".bat")
CMD_METACHARS = "&%^!"


def _refuse_cmd_reparsing(argv: list[str], cwd: str) -> None:
    """Windows starts a `.cmd` or `.bat` (npm's CLI shims) through cmd.exe, which re-parses `&`, `%`, `^` and
    `!` in its working directory and in arguments, quoted or not (runner hardening 1.5). Checked on every OS,
    so a graph that works here does not break, or worse, on Windows."""
    if not argv or not argv[0].lower().endswith(CMD_SHIMS):
        return
    for where, text in (("working directory", cwd), *(("argument", a) for a in argv[1:])):
        if bad := sorted({c for c in text if c in CMD_METACHARS}):
            raise RunnerError(
                f"refusing to start {argv[0]} through cmd.exe: its {where} {text[:120]!r} contains {''.join(bad)}, "
                "which cmd.exe would re-parse; move the work to a path without them"
            )


def grant_unprobed(nodes) -> None:
    """What --allow-unprobed means to the runners: each headless runner, wrapped or not, may also tell its
    CLI to trust the working directory (gemini's `--skip-trust`). `check_graph` only refuses; this grants."""
    for n in nodes:
        r = n.runner
        while not isinstance(r, HeadlessRunner) and hasattr(r, "inner"):
            r = r.inner
        if isinstance(r, HeadlessRunner):
            r.allow_unprobed = True
