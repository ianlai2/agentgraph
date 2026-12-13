"""Fake CLI that replays a recorded scenario.

Usage: replay.py <scenario.json> <log.jsonl> <the CLI's own argv...>
The scenario names files (relative to its own directory) to print on stdout and stderr, an exit
code, an optional last-message file (written where the argv's `-o` points), and an optional sleep.
Optional `seq`: a list of per-call overrides (call n uses seq[n], the last one repeating), each of
which may also carry `write`: {relative path: text} written into the working directory, standing in
for an agent's edits. Each call appends {"argv", "stdin", "cwd", "env_keys"} to the log.
"""

import json
import os
import sys
import time
from pathlib import Path

scenario_path, log_path, *argv = sys.argv[1:]
sc = json.loads(Path(scenario_path).read_text(encoding="utf-8"))
base = Path(scenario_path).parent
if sc.get("seq"):
    n = len(Path(log_path).read_text(encoding="utf-8").splitlines()) if Path(log_path).exists() else 0
    sc = {**sc, **sc["seq"][min(n, len(sc["seq"]) - 1)]}
stdin = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.buffer.read().decode("utf-8")
with open(log_path, "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": argv, "stdin": stdin, "cwd": os.getcwd(), "env_keys": sorted(os.environ)}) + "\n")
for rel, text in (sc.get("write") or {}).items():
    Path(rel).parent.mkdir(parents=True, exist_ok=True)
    Path(rel).write_text(text, encoding="utf-8")
if sc.get("sleep"):
    time.sleep(sc["sleep"])
if sc.get("last_message") and "-o" in argv:
    Path(argv[argv.index("-o") + 1]).write_text(
        (base / sc["last_message"]).read_text(encoding="utf-8"), encoding="utf-8"
    )
if sc.get("stdout"):
    sys.stdout.buffer.write((base / sc["stdout"]).read_bytes())
if sc.get("stderr"):
    sys.stderr.buffer.write((base / sc["stderr"]).read_bytes())
sys.exit(sc.get("exit", 0))
