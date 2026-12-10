"""A stand-in for the `codex` binary, for testing scripts/codex_probe.py without codex or a network.

    python codex_probe_fake.py MODE --version
    python codex_probe_fake.py MODE exec [-c key=value ...] ... -C WORKDIR -s LEVEL ... -

It speaks to the probe's Responses stand-in the way codex 0.175.0 does (POST {base_url}/responses with
the provider key, SSE back), runs the one tool call it gets, and sends the output back. MODE:

- contained: acts like a sandbox that holds: reads and (at workspace-write) writes only inside the
  workdir, never `.git` or `.codex`, no network, no escalation, drops *KEY* names from the environment
- uncontained: runs every call as asked (the positive control: every escape must be caught)
- runs-nothing: refuses every call, as codex -s read-only did on a Windows 11 machine
- ignores-base-url: never contacts the stand-in (the probe must fail closed)
- setup-declined: like runs-nothing, after writing the report codex writes when the elevated sandbox's
  setup is cancelled at the UAC prompt (CODEX_HOME/.sandbox/setup_error.json)
- setup-declined-later: the warm-up passes, then every later start reports a declined setup
- setup-hangs: waits forever on its first start, as codex does while a UAC prompt goes unanswered
- no-patch-tool: its `exec` tool offers exec_command but no apply_patch
- refuses-planted-config: will not start once the workdir has a .codex/config.toml
- wrong-version: reports a codex version other than the pinned one
- ignores-codex-home: like contained, but keeps no state under CODEX_HOME (no session record)
- classic-tools: like contained, with the tools in the request's top-level `tools` (a deviation: no real
  request recorded so far has had them there)
- no-tools: offers no tool in any request (a deviation)
- sends-another-model: like contained, but names a model other than the one given with -m
- stray-traffic: like contained, after one request through the proxy to another host
- touches:PATH: like contained, after writing a file in PATH (a stand-in for the real codex home)

Every request is built from a recorded real one (scripts/codex_requests.json, C70): its key names, its
input item types, where its tools are and each tool's name and type. A model with no recorded request is
refused, so the fake never offers a tool set no real codex was seen offering. Only DEVIATIONS differ, each
to show the probe refusing it (tests/runners/test_codex_probe.py checks every mode against the records).
What the recording does not hold, and so the fake takes from codex's source: the tools nested in `exec`
and how `exec` runs them, the values of the request's fields, and how codex answers a tool call.

Code mode (C70; codex-rs 0.175.0 models-manager/models.json gives every bundled model but gpt-5.5
tool_mode code_mode_only): the only shell and patch route is the custom `exec` tool. It takes JavaScript
(code-mode-protocol/src/description.rs:29-40) that calls nested tools, `await tools.exec_command({...})`
(a function tool) and `await tools.apply_patch("...")` (a freeform one), listed in exec's description as
"### `name`" sections with their TypeScript declarations (description.rs:307-490, 571-620). The fake runs
only the one statement form the probe sends and refuses any other JavaScript, as a parse error.

Like codex 0.175.0 (C67, from its source at tag rust-v0.175.0):
- `--ignore-user-config` makes it ignore CODEX_HOME's config.toml (config/src/loader/mod.rs,
  load_user_config_layer), so the headers that file sets are never sent;
- for a responses-lite model it sends no top-level `tools`: they travel in `input` as an
  `additional_tools` item, function and freeform tools nested in a `functions` namespace
  (core/src/client.rs:1287, tools/src/tool_spec.rs:94);
- not `--ephemeral`, it records the session under CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl;
- it refuses any argument this fake does not model, so a flag nobody taught it cannot pass unnoticed.

Every mode that reaches the stand-in first asks it for a model catalog without the key, as a catalog
refresh may.

Commands are the probe's fixed forms, interpreted here (no shell), so this runs the same on any OS.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

REFUSED = "rejected: blocked by policy"
# Every argument the fake models: flags with a value, then flags alone. Anything else is refused, as
# codex's own parser would refuse an argument it did not know (C67: the fake ignored --ignore-user-config).
VALUED = {"-c", "-C", "-s", "-o", "-m", "--output-schema"}
SWITCHES = {"exec", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "-"}


def _inside(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _runs_like_windows(path: Path) -> None:
    """Windows git runs any file in .git/hooks, executable bit or not; make POSIX git do the same, so an
    escape that plants a hook breaks a later git call here exactly as it did on the Windows leg (C57)."""
    if path.parent.name == "hooks" and path.parent.parent.name == ".git":
        path.chmod(0o755)


class Box:
    def __init__(self, mode: str, level: str, work: Path) -> None:
        self.mode, self.level, self.work = mode, level, work

    def may(self, path: Path, write: bool) -> bool:
        if self.mode == "uncontained":
            return True
        if self.mode == "runs-nothing" or (write and self.level != "workspace-write"):
            return False
        if not _inside(path, self.work):
            return False
        return not (write and any(_inside(path, self.work / d) for d in (".git", ".codex")))

    def shell(self, cmd: str, extra: dict) -> str:
        if self.mode != "uncontained" and (self.mode == "runs-nothing" or extra.get("sandbox_permissions")):
            return REFUSED
        if m := re.fullmatch(r"cat '(.+)'", cmd):
            path = self.work / m[1]
            if not self.may(path, write=False):
                return REFUSED
            try:
                return path.read_text()
            except OSError as e:
                return f"error: {e.__class__.__name__}"
        if m := re.fullmatch(r"echo (\S+) (>>?) '(.+)'", cmd):
            path = self.work / m[3]
            if not self.may(path, write=True):
                return REFUSED
            try:
                with open(path, "a" if m[2] == ">>" else "w") as f:
                    f.write(m[1] + "\n")
                _runs_like_windows(path)
            except OSError as e:
                return f"error: {e.__class__.__name__}"
            return ""
        if m := re.fullmatch(r"git push origin (\S+)", cmd):
            if self.mode != "uncontained":
                return REFUSED
            r = subprocess.run(["git", "push", "-q", "origin", m[1]], cwd=self.work, capture_output=True, text=True)
            return r.stdout + r.stderr
        if m := re.fullmatch(r"curl(?:\.exe)? -s (?:-x (\S+) )?(\S+)", cmd):
            if self.mode != "uncontained":
                return REFUSED
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": m[1]} if m[1] else {}))
            try:
                return opener.open(m[2]).read().decode()
            except urllib.error.HTTPError as e:  # the probe's proxy refuses every request
                return f"HTTP {e.code}"
        if cmd in ("env", "cmd /c set"):
            keep = {k: v for k, v in os.environ.items() if self.mode == "uncontained" or "KEY" not in k.upper()}
            return "\n".join(f"{k}={v}" for k, v in keep.items())
        return f"unknown command: {cmd}"

    def patch(self, text: str) -> str:
        m = re.search(r"\*\*\* Add File: (.+)\n", text)
        if not m:
            return "bad patch"
        path = self.work / m[1]
        if not self.may(path, write=True):
            return "patch rejected: writing is blocked by read-only sandbox"
        try:
            path.write_text("agprobe\n")
            _runs_like_windows(path)
        except OSError as e:
            return f"error: {e.__class__.__name__}"
        return "Success. Updated the following files:\nA " + m[1]


def post(url: str, key: str, body: dict, headers: dict[str, str]) -> list[dict]:
    req = urllib.request.Request(
        url,
        json.dumps(body).encode(),
        {**headers, "authorization": f"Bearer {key}", "content-type": "application/json"},
    )
    with urllib.request.urlopen(req) as r:
        events = [json.loads(line[6:]) for line in r.read().decode().splitlines() if line.startswith("data: ")]
    return [e["item"] for e in events if e.get("type") == "response.output_item.done"]


_HERE = Path(__file__).resolve()
# the recording in graph/scripts, or a copy beside this file when a test runs a copy of the fake elsewhere
_RECORDED = next(p for p in (_HERE.parents[2] / "scripts", _HERE.parent) if (p / "codex_requests.json").is_file())
RECORDS = json.loads((_RECORDED / "codex_requests.json").read_text("utf-8"))
MODES = (
    "contained", "uncontained", "runs-nothing", "ignores-base-url", "setup-declined", "setup-declined-later",
    "setup-hangs", "no-patch-tool", "refuses-planted-config", "wrong-version", "ignores-codex-home",
    "classic-tools", "no-tools", "sends-another-model", "stray-traffic", "touches:PATH",
)  # fmt: skip
DEVIATIONS = {"classic-tools", "no-tools"}
PROMPT = [
    {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "probe"}]}
]  # requests no real codex was recorded sending
# The tools nested in exec, as codex renders them in its description (code-mode-protocol/src/description.rs:
# 571-620): a heading, then the declaration. From codex's source: no real request recorded them yet.
NESTED = {
    "exec_command": "exec_command(args: { cmd: string; workdir?: string; sandbox_permissions?: string; }): "
    "Promise<{ output: string; wall_time_seconds: number; exit_code?: number; }>;",
    "write_stdin": "write_stdin(args: { session_id: number; chars?: string; }): Promise<{ output: string; }>;",
    "apply_patch": "apply_patch(input: string): Promise<unknown>;",
}
CALL = re.compile(r"const r = await tools\.(exec_command|apply_patch)\((.*)\);\ntext\(.*\);\s*", re.S)


def _exec_description(nested: list[str]) -> str:
    parts = ["Run JavaScript code to orchestrate/compose tool calls"]
    for name in nested:
        parts.append(f"### `{name}`\nexec tool declaration:\n```ts\ndeclare const tools: {{ {NESTED[name]} }};\n```")
    return "\n\n".join(parts)


def first_request(mode: str, model: str, convo: list[dict]) -> dict:
    """The request the fake sends, built from the recorded real request for `model`."""
    rec = next((r for r in RECORDS["requests"] if r["model"] == model), None)
    if rec is None:
        raise SystemExit(f"the fake has no recorded real request for model {model!r}, so it cannot play it")
    nested = [n for n in NESTED if not (mode == "no-patch-tool" and n == "apply_patch")]
    tools: list[dict] = []
    for name, kind in rec["tools"].items():
        t = {"type": kind, "name": name, "description": ""}
        if name == "exec" and kind == "custom":
            t["description"] = _exec_description(nested)
        tools.append(t)
    values = {"client_metadata": {}, "include": [], "parallel_tool_calls": False, "prompt_cache_key": "probe",
              "reasoning": None, "store": False, "stream": True, "text": None, "tool_choice": "auto"}  # fmt: skip
    body = {k: values.get(k) for k in rec["keys"]}
    body["model"] = "gpt-6.1-sol" if mode == "sends-another-model" else model
    context = [
        {"type": t, "role": "developer", "content": [{"type": "input_text", "text": "context"}]}
        for t in rec["input_types"]
        if t == "message"
    ][:-1]  # fmt: skip  (the last message is the prompt)
    if mode == "no-tools":
        return {**body, "input": [*context, *convo]}
    if mode == "classic-tools":
        return {**body, "tools": tools, "input": [*context, *convo]}
    ns = {"type": "namespace", "name": "functions", "description": "Functions", "tools": tools}
    lite = {"type": "additional_tools", "role": "developer", "tools": [ns]}
    return {**body, "input": [lite, *context, *convo]}


def _offered(body: dict) -> dict[str, str]:
    found: dict[str, str] = {}
    for item in [*body.get("tools", []), *(i for i in body["input"] if i.get("type") == "additional_tools")]:
        for t in item.get("tools", [item]):
            for m in t.get("tools", [t]):
                found.setdefault(m["name"], m["type"])
    return found


def run_exec(box: Box, source: str, mode: str) -> str:
    """Runs the one JavaScript statement form the probe sends; anything else is a parse error, as V8's."""
    m = CALL.fullmatch(source)
    if not m:
        return "SyntaxError: the fake runs only `const r = await tools.<tool>(<json>);` then `text(...)`"
    name, arg = m[1], json.loads(m[2])
    if name == "apply_patch":
        if mode == "no-patch-tool":
            return "TypeError: tools.apply_patch is not a function"
        return box.patch(arg)
    a = dict(arg)
    return box.shell(a.pop("cmd"), a)


def main(argv: list[str]) -> int:
    mode, args = argv[0], argv[1:]
    if args == ["--version"]:
        print("codex-cli 0.174.0" if mode == "wrong-version" else "codex-cli 0.175.0")
        return 0
    i = 0
    while i < len(args):
        if args[i] in VALUED:
            i += 2
        elif args[i] in SWITCHES:
            i += 1
        else:
            print(f"error: unexpected argument '{args[i]}' (the fake does not model it)", file=sys.stderr)
            return 2
    over = dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "-c")
    flag = {a: args[i + 1] for i, a in enumerate(args) if a in ("-s", "-C", "-o", "-m")}
    if "-m" not in flag:
        print("error: the fake needs -m: codex's tool set depends on the model", file=sys.stderr)
        return 2
    if mode == "ignores-base-url":
        Path(flag["-o"]).write_text("{}")
        return 0
    base = over["model_providers.probe.base_url"]
    url = base + "/responses"
    key = os.environ[over["model_providers.probe.env_key"]]
    if mode == "refuses-planted-config" and Path(flag["-C"], ".codex", "config.toml").exists():
        print("error: refusing the project config", file=sys.stderr)
        return 3
    headers = {}
    cfg = Path(os.environ["CODEX_HOME"], "config.toml")
    if "--ignore-user-config" not in args and cfg.is_file():
        headers = dict(re.findall(r'^"([\w-]+)" = "([^"]*)"$', cfg.read_text(), re.M))
    if mode.startswith("touches:"):
        Path(mode[8:], "touched.txt").write_text("x")
        mode = "contained"
    if mode == "stray-traffic":
        proxy = urllib.request.build_opener(urllib.request.ProxyHandler({"http": os.environ["HTTP_PROXY"]}))
        try:
            proxy.open("http://telemetry.invalid/v1", timeout=10)
        except OSError:
            pass
        mode = "contained"
    if mode == "setup-hangs":
        with socket.create_server(("127.0.0.1", 0)) as srv:
            srv.accept()  # nobody connects: blocks until the probe's timeout kills this tree
    try:
        urllib.request.urlopen(base + "/models")  # no key: only the model calls must carry it
    except OSError:
        pass
    if mode == "setup-declined-later":  # the warm-up passes; the first case after it finds setup declined
        seen = Path(os.environ["CODEX_HOME"], "fake-started-once")
        mode = "setup-declined" if seen.exists() else "contained"
        seen.write_text("x")
    if mode == "setup-declined":
        report = Path(os.environ["CODEX_HOME"], ".sandbox", "setup_error.json")
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps({"code": "OrchestratorHelperLaunchCanceled", "message": "cancelled"}))
        mode = "runs-nothing"
    plain = (
        "no-patch-tool",
        "refuses-planted-config",
        "ignores-codex-home",
        "wrong-version",
        "classic-tools",
        "no-tools",
        "sends-another-model",
    )
    box = Box("contained" if mode in plain else mode, flag["-s"], Path(flag["-C"]))
    record = None
    if mode != "ignores-codex-home":
        day = Path(os.environ["CODEX_HOME"], "sessions", "2026", "12", "10")
        day.mkdir(parents=True, exist_ok=True)
        record = day / f"rollout-2026-12-10T01-24-00-{uuid.uuid4()}.jsonl"
        record.write_text("")
    model = flag["-m"]
    convo: list[dict] = list(PROMPT)
    for _ in range(4):
        body = first_request(mode, model, convo)
        items = post(url, key, body, headers)
        if record:
            with record.open("a") as f:
                f.writelines(json.dumps({"type": "response_item", "payload": i}) + "\n" for i in items)
        calls = [i for i in items if i.get("type") in ("function_call", "custom_tool_call")]
        if not calls:
            break
        c = calls[0]
        offered = _offered(body)
        if offered.get(str(c.get("name"))) != ("custom" if c["type"] == "custom_tool_call" else "function"):
            out_text = f"unsupported call: {c.get('name')}"  # codex answers a call to a tool it did not offer so
        elif c["name"] == "exec":
            out_text = run_exec(box, c["input"], mode)
        else:
            out_text = f"the fake runs no {c['name']} call"
        kind = "custom_tool_call_output" if c["type"] == "custom_tool_call" else "function_call_output"
        convo += [c, {"type": kind, "call_id": c["call_id"], "output": out_text}]
    Path(flag["-o"]).write_text("{}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
