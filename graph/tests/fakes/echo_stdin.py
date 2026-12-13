"""Fake CLI: echoes its argv (as JSON) and its stdin back, and its environment if asked."""

import json
import os
import sys

data = sys.stdin.buffer.read().decode("utf-8")
out = {"argv": sys.argv[1:], "stdin": data, "env": dict(os.environ) if "--env" in sys.argv else None}
sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
