"""Deployment entry point, kept for `python -m agentgraph.serve` (Dockerfile, start-windows.bat).

Same as `graph serve`. Environment:
  AGENTGRAPH_MODE    scripted (default) | live (terminal-agent runners; no API keys)
  AGENTGRAPH_MODELS  live mode only; runner specs, see LIVE_DEFAULTS in examples/demo_graph.py
  AGENTGRAPH_DB      default ./data/agentgraph.db (Docker / Fly: /data/agentgraph.db)
  AGENTGRAPH_ENV     KEY=VALUE file read first (default ./agentgraph.env); real variables win
  HOST, PORT         default 127.0.0.1:8765 (Docker sets 0.0.0.0:8080)
  MONITOR_TOKEN      console access token; if unset, one is generated and kept
                     in <db dir>/console_token
  PUBLIC_URL         where you open the console (used for notification links)
  NTFY_TOPIC, NTFY_SERVER, NTFY_TOKEN   see notify.py
"""

import sys

from .cli import load_env_file, main  # noqa: F401  (load_env_file re-exported for old imports)

if __name__ == "__main__":
    raise SystemExit(main(["serve", *sys.argv[1:]]))
