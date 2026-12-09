"""
One process for deployment: agent workers + phone console + push notifications.

Environment:
  AGENTGRAPH_MODE    scripted (default; no API keys needed) | live
  AGENTGRAPH_MODELS  live mode only; see LIVE_DEFAULTS in demo.py
  AGENTGRAPH_DB      default ./data/agentgraph.db (Docker / Fly: /data/agentgraph.db)
  HOST, PORT         default 127.0.0.1:8765 (Docker sets 0.0.0.0:8080)
  MONITOR_TOKEN      console access token; if unset, one is generated and kept
                     in <db dir>/console_token
  PUBLIC_URL         where you open the console (used for notification links)
  NTFY_TOPIC, NTFY_SERVER, NTFY_TOKEN   see notify.py
  ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY   live mode, per provider used
"""
import asyncio
import os
import signal

from agentgraph import Limits, Orchestrator
from console import Console, load_or_create_token
from demo import live_graph, scripted_graph
from notify import Notifier


def load_env_file(path: str = "agentgraph.env"):
    """KEY=VALUE lines; real environment variables take precedence."""
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


async def main():
    load_env_file(os.path.join(os.path.dirname(os.path.abspath(__file__)), "agentgraph.env"))
    mode = os.environ.get("AGENTGRAPH_MODE", "scripted")
    db = os.path.abspath(os.environ.get("AGENTGRAPH_DB", "data/agentgraph.db"))
    os.makedirs(os.path.dirname(db), exist_ok=True)
    host, port = os.environ.get("HOST", "127.0.0.1"), int(os.environ.get("PORT", "8765"))

    live = mode == "live"
    orc = Orchestrator(live_graph() if live else scripted_graph(), db,
                       Limits(lease_seconds=300 if live else 5, poll_seconds=1.0,
                              retry_base=2.0 if live else 0.2))
    orc.start()

    token = load_or_create_token(os.path.dirname(db))
    Console(db, token).serve(host, port, background=True)
    shown = os.environ.get("PUBLIC_URL") or f"http://{host}:{port}"
    print(f"agentgraph [{mode}] db={db}")
    print(f"console: {shown}   (sign in with the token"
          + (" in MONITOR_TOKEN)" if os.environ.get("MONITOR_TOKEN") else f": {token})"))

    tasks = []
    notifier = Notifier.from_env(db)
    if notifier:
        tasks.append(asyncio.create_task(notifier.run()))
    else:
        print("notifications: off (set NTFY_TOPIC to enable)")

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
        await orc.stop()  # in-flight messages keep their lease and are retried after restart


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
