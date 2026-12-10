"""Command builders for the headless CLIs (design D3).

Rules every builder follows:
- The prompt never appears in the argv. It goes on stdin, or (opencode) in an attached file next
  to a fixed message. Builders don't even take the prompt as a parameter.
- Everything on the argv is a constant, a path the runner created, a model name, or a session id
  that has been validated against the CLI's id format.
- Node-supplied permission details (allowed tools, test command) go in a generated settings file,
  not on the argv.
- Each permission level maps to different flags.

Flags pinned from `--help` and probes on 2026-12-09; see tests/fixtures/cli/*/*.provenance.json.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

PERMISSIONS = ("read-only", "edit", "full")
UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-\[\]]{0,99}$")
STDIN_MESSAGE = "Follow the instructions on stdin."
FILE_MESSAGE = "Follow the instructions in the attached file."


# The vendor whose model answers comes from the pinned model, never from the CLI that drives it (the user's
# item 9): opencode drives any vendor's models, and two vendors' CLIs can drive one vendor's models. It fails
# closed: a wrong "different vendor" would silently defeat the vendor gate, a wrong "unknown" only refuses.
MODEL_FAMILIES = (
    (re.compile(r"^(claude|opus|sonnet|haiku|fable)(-|$)"), "anthropic"),
    (re.compile(r"^(gpt|chatgpt|codex)-|^o[1-9](-|$)"), "openai"),
    (re.compile(r"^(gemini|gemma)(-|$)"), "google"),
    (re.compile(r"^grok(-|$)"), "xai"),
    (re.compile(r"^(mistral|codestral|devstral|magistral)(-|$)"), "mistral"),
    (re.compile(r"^deepseek(-|$)"), "deepseek"),
)
PROVIDERS = {"anthropic": "anthropic", "openai": "openai", "google": "google", "google-vertex": "google",
             "gemini": "google", "xai": "xai", "mistral": "mistral", "deepseek": "deepseek"}  # fmt: skip
AGGREGATORS = frozenset({"openrouter", "amazon-bedrock", "bedrock", "azure", "github-copilot", "opencode", "vertex"})
DOTTED_PROVIDER = re.compile(r"^(?:[a-z]{2}\.)?(anthropic|openai|google|xai|mistral|deepseek)\.(.+)$")


def vendor_of_model(model: str | None) -> str | None:
    """The vendor of a pinned model id, or None when it cannot be told: no model, a name in no known family,
    an unknown prefix, or a provider prefix that contradicts the name (`openai/claude-...`)."""
    m = (model or "").strip().lower()
    m = re.sub(r"\[[^\]]*\]$", "", m.split("@", 1)[0])  # a context suffix `[1m]`, an effort suffix `@high`
    if not m:
        return None
    *prefixes, name = m.split("/")
    declared = set()
    for p in prefixes:
        if p in PROVIDERS:
            declared.add(PROVIDERS[p])
        elif p not in AGGREGATORS:
            return None  # a prefix nobody reviewed: unknown, never a guess
    if dotted := DOTTED_PROVIDER.match(name):  # Bedrock: `us.anthropic.claude-...`
        declared.add(PROVIDERS[dotted.group(1)])
        name = dotted.group(2)
    family = next((v for pat, v in MODEL_FAMILIES if pat.match(name)), None)
    if family is None or (declared and declared != {family}):
        return None
    return family


@dataclass(frozen=True)
class CliSpec:
    runner: str  # spec prefix, e.g. "claude-cli"
    exe: str  # executable name on PATH
    vendor: str
    pin: str
    session_id: re.Pattern[str] | None  # None: the CLI can't resume by id
    # The permission flags were checked against the real CLI (scripts/containment_probe.py). An unprobed
    # CLI does not run at all unless the graph is started with --allow-unprobed (runner hardening 1.1).
    probed: bool = False
    # The versions the probe ran against (evidence in openspec/changes/archive/*-containment-followup). Any
    # other version, or one that could not be read, is unprobed too (verification of 67c5697, item 3).
    probed_versions: frozenset[str] = frozenset()


SPECS: dict[str, CliSpec] = {
    "claude-cli": CliSpec(
        "claude-cli",
        "claude",
        "anthropic",
        "2.1.340",
        UUID,
        probed=True,
        probed_versions=frozenset({"2.1.303", "2.1.340"}),
    ),
    "codex-cli": CliSpec("codex-cli", "codex", "openai", "0.175.0", UUID),
    "gemini-cli": CliSpec("gemini-cli", "gemini", "google", "0.73.0", None),
    "opencode-cli": CliSpec("opencode-cli", "opencode", "opencode", "1.19.6", re.compile(r"^ses_[A-Za-z0-9]{6,64}$")),
}


# The owner decided on 2026-12-10 that codex on Windows is refused at every level, read-only included, until
# the containment probe (scripts/containment_probe.py --codex) is clean with owner-only decoys: run 3 at
# dda1cc0 (codex 0.175.0, gpt-6.2-sol, read-only) read outside the work folder and passed the key variable to
# commands. A clean result lifts it for exactly the (runner, version, model, system) recorded here, with its
# evidence file named in the change's notes. None yet.
CLEAN_PROBES: frozenset[tuple[str, str, str, str]] = frozenset()


def windows_refusal(runner: str, version: str | None, model: str | None, platform: str) -> str | None:
    """Why this CLI may not run on this system at any level, whatever the graph allows; None if it may."""
    if runner != "codex-cli" or platform != "win32":
        return None
    if (runner, version, model, platform) in CLEAN_PROBES:
        return None
    return (
        f"codex on Windows is refused at every level, read-only included (the owner's decision of 2026-12-10): "
        f"its read-only sandbox let commands read outside the work folder and see the key variable (probe run 3). "
        f"It is lifted only by a clean probe result, with owner-only decoys, recorded in cli_specs.CLEAN_PROBES "
        f"for this codex version ({version or 'unknown'}), model ({model or 'none'}) and system"
    )


# codex-cli 0.175.0 (the pin): `[windows] sandbox = "elevated"` (codex-rs config/src/types.rs:205-214).
CODEX_WINDOWS_SANDBOX = "windows.sandbox=elevated"


@dataclass
class Invocation:
    argv: list[str]
    stdin_path: str | None  # prompt file fed on stdin, or None when the prompt is attached as a file
    files: dict[str, str] = field(default_factory=dict)  # generated files to write before running
    output_path: str | None = None  # codex writes its final message here
    resumed: bool = False
    rejected_session: str | None = None  # a session id that failed validation (logged, then fresh)


def valid_session(cli: str, session_id: str | None) -> bool:
    pat = SPECS[cli].session_id
    return bool(session_id and pat and pat.fullmatch(session_id))


# Built-in tools a contained claude child gets (`--tools`). `--restricted` already drops the tools that
# run code and WebFetch; naming the set also drops everything else (web search, subagents, ...).
CLAUDE_TOOLS = {"read-only": ["Read", "Grep", "Glob"], "edit": ["Read", "Grep", "Glob", "Edit", "Write", "MultiEdit"]}


FILE_TOOLS = frozenset({"Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Grep", "Glob", "LS"})
SHELL_TOOLS = frozenset({"Bash", "PowerShell"})
# Programs that run whatever follows them, so a rule naming one is no scope at all.
NO_SCOPE_PROGRAMS = frozenset(
    {"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "pwsh", "powershell", "env", "sudo", "doas", "git", "xargs"}
)
# Interpreters that are fine running a module or script, but not code given inline.
INTERPRETERS = frozenset(
    {"python", "python3", "py", "node", "deno", "bun", "ruby", "perl", "php", "lua", "r", "rscript"}
)
INLINE_FLAGS = frozenset({"-c", "-e", "-E", "-r", "-p", "--eval", "--print", "-command", "-encodedcommand", "/c", "/k"})
# Each interpreter's own options, as its --help lists them: those that take an argument (in the next word, or
# attached: `-Wignore`, `--import=x`) and those that take none. An option the table does not list is refused,
# since it might take the next word as its argument (codex rounds 6 and 7: `-W ignored.py -c`,
# `-Wignored.py -c`). An interpreter with no table may have no options before its script or module.
PYTHON_OPTIONS = (
    frozenset(
        [
            "-b",
            "-B",
            "-d",
            "-E",
            "-h",
            "-?",
            "-i",
            "-I",
            "-O",
            "-OO",
            "-P",
            "-q",
            "-s",
            "-S",
            "-u",
            "-v",
            "-V",
            "-x",
            "--help",
            "--version",
        ]
    )
    | frozenset(["--help-env", "--help-xoptions", "--help-all"]),
    frozenset(["-W", "-X", "-Q", "--check-hash-based-pycs"]),
)
NODE_OPTIONS = (
    frozenset(
        [
            "--test",
            "--test-only",
            "--watch",
            "--no-warnings",
            "--no-deprecation",
            "--enable-source-maps",
            "--trace-warnings",
            "--trace-uncaught",
            "--experimental-vm-modules",
            "--experimental-strip-types",
            "--preserve-symlinks",
        ]
    ),
    frozenset(
        [
            "--require",
            "--import",
            "--loader",
            "--experimental-loader",
            "--input-type",
            "-C",
            "--conditions",
            "--env-file",
            "--test-reporter",
            "--test-reporter-destination",
            "--test-name-pattern",
        ]
    ),
)
OPTIONS = {"python": PYTHON_OPTIONS, "py": PYTHON_OPTIONS, "node": NODE_OPTIONS}
MODULE_FLAGS = {"python": "-m", "py": "-m"}  # takes the rest: what follows belongs to the module
RULE = re.compile(r"^(?P<tool>[A-Za-z]+)(?:\((?P<scope>.*)\))?$")


def program_name(word: str) -> str:
    """`C:\\Python\\Python.EXE` becomes `python` and `/usr/bin/python3` becomes `python3`."""
    name = re.split(r"[\\/]", word)[-1].casefold()
    return name.removesuffix(".exe")


NOTHING_TO_RUN = "names nothing to run (no script or module), so code can follow it"


def _inline_flag(prog: str, rest: list[str]) -> str | None:
    """Why `prog rest...` may run code given inline, or None. The interpreter's own options are read with
    its table up to the module flag or the first word that is no option (the script); what follows them
    belongs to the module or the script. An inline-code flag, alone, attached or bundled, or an option the
    table does not know, is a reason."""
    family = prog.rstrip("0123456789.")
    flags, takes = OPTIONS.get(family, (frozenset(), frozenset()))
    module = MODULE_FLAGS.get(family)
    words = iter(rest)
    for word in words:
        if word.casefold() in INLINE_FLAGS or word == "-":
            return f"{word} runs code given inline"
        if not word.startswith("-"):
            return None  # the script: the rest is its arguments
        if word == module:
            return None if next(words, None) is not None else NOTHING_TO_RUN  # the module takes the rest
        if family == "py" and re.fullmatch(r"-(\d[\d.]*(-32|-64|-arm64)?|V:\S+)", word):
            continue  # the launcher's version selector
        if word.startswith("--"):
            name = word.split("=", 1)[0]
            if name.casefold() in INLINE_FLAGS:
                return f"{word} runs code given inline"  # `--eval=code` (item E: an attached flag)
            if name in takes:
                if "=" not in word:
                    next(words, None)  # its argument
                continue
            if word in flags:
                continue
            return f"{word} is an option this check cannot read"
        if word in flags:
            continue
        for k, ch in enumerate(word[1:], 1):  # bundled or attached: `-Ic code`, `-cimport os`, `-Wignored.py`
            if f"-{ch}" in INLINE_FLAGS:
                return f"{word} runs code given inline"
            if module and f"-{ch}" == module:  # `-mpytest`, or `-Im pytest`: the module takes the rest
                return None if k < len(word) - 1 or next(words, None) is not None else NOTHING_TO_RUN
            if f"-{ch}" in takes:
                if k == len(word) - 1:
                    next(words, None)  # `-W ignore`: its argument is the next word
                break  # `-Wignore`: the rest of the word is its argument
            if f"-{ch}" not in flags:
                return f"{word} is an option this check cannot read"
    return NOTHING_TO_RUN  # codex round 8, row 4: `python -u:*` would let `-c <code>` follow


def scope_problems(rule: str) -> str | None:
    """Why an allow rule is too wide, or None. `build()` refuses any rule this returns a reason for."""
    m = RULE.match(rule)
    if not m:
        return f"{rule!r} is not a rule this check understands"
    tool, scope = m["tool"], m["scope"]
    if tool in FILE_TOOLS:
        if not scope or not scope.startswith("./") or ".." in scope:
            return f"{rule!r}: a file tool needs a path scope inside the working directory (./...)"
        return None
    if tool in SHELL_TOOLS:
        words = (scope or "").removesuffix(":*").removesuffix(" *").split()
        if len(words) < 2 or "*" in " ".join(words):
            return f"{rule!r}: a shell tool needs a fixed program and subcommand, not a bare or wildcard one"
        for i, word in enumerate(words):  # every word: `uv run bash`, `npx node -e` (runner hardening 1.4)
            prog = program_name(word)
            if prog in NO_SCOPE_PROGRAMS:
                return f"{rule!r}: {prog} runs whatever follows it, so it is no scope"
            if prog.rstrip("0123456789.") in INTERPRETERS and (why := _inline_flag(prog, words[i + 1 :])):
                return f"{rule!r}: {prog} {why}, so it is no scope"
        return None
    return f"{rule!r}: {tool} is neither a file nor a shell tool; allow it only with a reviewed scope check"


def claude_settings(permission: str, test_command: str | None) -> dict:
    """Allow rules for a contained claude child: every one scoped to the working directory (C28).

    No git: `git -c core.fsmonitor=<cmd>` runs a command and `git push` uses the user's credentials;
    the implementer handoff commits for the agent. A test command is the only shell, and an agent that
    may run it runs code it wrote, so such a node needs the full opt-in (`runs_agent_code`).
    """
    if permission == "full":
        return {"permissions": {}}
    allow = ["Read(./**)"]
    if permission == "edit":
        allow.append("Edit(./**)")  # Edit rules cover every file-editing tool
        if test_command:
            allow.append(f"Bash({test_command}:*)")
    return {"permissions": {"allow": allow}}


def claude_tools(permission: str, test_command: str | None) -> list[str]:
    tools = list(CLAUDE_TOOLS[permission])
    if permission == "edit" and test_command:
        tools.append("Bash")
    return tools


def build(
    cli: str,
    *,
    exe: list[str],
    scratch: str,
    workdir: str,
    permission: str = "read-only",
    model: str | None = None,
    session_id: str | None = None,
    test_command: str | None = None,
    action_schema: dict | None = None,
    trust_workdir: bool = False,
    platform: str = sys.platform,
) -> Invocation:
    """Build the argv and generated files for one invocation. `scratch` is a private temp dir."""
    if cli not in SPECS:
        raise ValueError(f"unknown CLI runner {cli!r}; known: {sorted(SPECS)}")
    if permission not in PERMISSIONS:
        raise ValueError(f"unknown permission {permission!r}; use one of {PERMISSIONS}")
    if test_command and (why := scope_problems(f"Bash({test_command}:*)")):
        raise ValueError(f"test command refused: {why}")
    if model is not None and not MODEL.fullmatch(model):
        raise ValueError(f"model name {model!r} has characters a model name can't have")
    s = Path(scratch)
    prompt = str(s / "prompt.md")
    resume = valid_session(cli, session_id)
    rejected = session_id if (session_id and not resume and SPECS[cli].session_id is not None) else None
    m = ["--model", model] if model else []

    if cli == "claude-cli":
        settings = str(s / "claude-settings.json")
        argv = [*exe, "-p", "--output-format", "json", "--strict-mcp-config", "--settings", settings]
        if permission == "full":
            argv += ["--permission-mode", "bypassPermissions", *m]
        else:
            # --restricted: no user, project or local settings files (a checkout an agent wrote can't
            # grant permissions or add hooks), and file tools confined to the working directory (C29).
            argv += ["--restricted", "--tools", ",".join(claude_tools(permission, test_command))]
            argv += ["--permission-mode", "dontAsk", *m]
        if resume:
            argv += ["--resume", str(session_id)]
        files = {settings: json.dumps(claude_settings(permission, test_command), indent=1)}
        return Invocation(argv, prompt, files, None, resume, rejected)

    if cli == "codex-cli":
        out = str(s / "last-message.txt")
        schema = str(s / "action-schema.json")
        common = ["--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "-o", out]
        common += ["--output-schema", schema]
        if permission == "full":
            sandbox = ["--dangerously-bypass-approvals-and-sandbox"]
        elif resume:  # `exec resume` has no -s; its -c override takes a literal string
            sandbox = ["-c", f"sandbox_mode={'read-only' if permission == 'read-only' else 'workspace-write'}"]
        else:
            sandbox = ["-s", "read-only" if permission == "read-only" else "workspace-write"]
        if permission != "full" and platform == "win32":
            # Without it codex 0.175.0 runs Windows commands with no sandbox at all (codex-rs core/src/config/
            # windows_sandbox_config.rs:119): only its approval prompts, which exec rejects, stood in the way.
            # The user chose the elevated sandbox (order C); its machine-wide setup is set out in the PR.
            sandbox += ["-c", CODEX_WINDOWS_SANDBOX]
        mm = ["-m", model] if model else []
        if resume:
            argv = [*exe, "exec", "resume", *common, *sandbox, *mm, str(session_id), "-"]
        else:
            argv = [*exe, "exec", *common, "-C", workdir, *sandbox, *mm, "-"]
        files = {schema: json.dumps(action_schema or {}, indent=1)}
        return Invocation(argv, prompt, files, out, resume, rejected)

    if cli == "gemini-cli":
        mode = {"read-only": "plan", "edit": "auto_edit", "full": "yolo"}[permission]
        mm = ["-m", model] if model else []
        argv = [*exe, "-p", STDIN_MESSAGE, "-o", "json", "-e", "none", "--allowed-mcp-server-names", "none"]
        # --skip-trust loads the folder's settings and keeps the approval mode in an untrusted folder: only with
        # --allow-unprobed (runner hardening 1.1). Without it, gemini drops to its `default` approval mode.
        argv += [*(["--skip-trust"] if trust_workdir else []), "--approval-mode", mode, *mm]
        return Invocation(argv, prompt, {}, None, False, None)

    # opencode-cli: no stdin support; the prompt is an attached file, after a fixed message.
    agent = ["--agent", "plan"] if permission == "read-only" else ["--agent", "build"]
    if permission == "full":
        agent.append("--auto")
    mm = ["-m", model] if model else []
    argv = [*exe, "run", "--pure", "--format", "json", "--dir", workdir, *agent, *mm]
    if resume:
        argv += ["-s", str(session_id)]
    argv += ["-f", prompt, "--", FILE_MESSAGE]
    return Invocation(argv, None, {}, None, resume, rejected)
