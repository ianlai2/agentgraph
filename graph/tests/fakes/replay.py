"""Fake CLI that replays a recorded scenario.

Usage: replay.py <scenario.json> <log.jsonl> <the CLI's own argv...>
The scenario names files (relative to its own directory) to print on stdout and stderr, an exit
code, an optional last-message file (written where the argv's `-o` points), and an optional sleep.
Each call appends {"argv", "stdin", "cwd", "env_keys"} to the log.
"""

import json
import os
import sys
import time
from pathlib import Path

scenario_path, log_path, *argv = sys.argv[1:]
sc = json.loads(Path(scenario_path).read_text(encoding="utf-8"))
base = Path(scenario_path).parent
stdin = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.buffer.read().decode("utf-8")
with open(log_path, "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": argv, "stdin": stdin, "cwd": os.getcwd(), "env_keys": sorted(os.environ)}) + "\n")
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
