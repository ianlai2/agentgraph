"""
Offline demo with scripted agents (no API keys needed), plus the real wiring
to swap in. Run:  python demo.py            (scripted, one run, prints the trace)
                  python demo.py --serve    (workers stay up; drive runs from console.py)
                  python demo.py --live     (real providers; needs keys; combine with --serve)
"""

import asyncio
import os
import random
import sys

from agentgraph.core import AgentInput, Limits, Node, Orchestrator


class Scripted:
    """Stands in for an LLM: simulates latency and decides whom to ping from its inbox and the board."""

    def __init__(self, fn, flaky: float = 0.0):
        self.fn, self.flaky = fn, flaky

    async def act(self, inp: AgentInput) -> dict:
        await asyncio.sleep(random.uniform(0.05, 0.3))
        if random.random() < self.flaky:
            raise TimeoutError("simulated provider timeout")
        out = {"notes": "", "send": [], "artifacts": [], "final": ""}
        out.update(self.fn(inp))
        return out


def planner(inp):
    senders = {m["from"] for m in inp.inbox}
    human = [m["content"] for m in inp.inbox if m["from"] == "human"]
    if human and "code" in inp.artifacts and any(w in human[-1].lower() for w in ("ship", "yes")):
        return {"notes": "human approved", "final": f"Shipped. Code:\n{inp.artifacts['code']}"}
    if human and "code" in inp.artifacts:
        return {"notes": "relaying feedback", "send": [{"to": "coder", "content": f"CHANGES from human: {human[-1]}"}]}
    if "user" in senders:
        return {
            "notes": "split work",
            "send": [
                {"to": "researcher", "content": "Find prior art for the goal; write artifact `research`."},
                {"to": "coder", "content": "Implement the goal; wait for `research` before finalizing."},
            ],
        }
    if any("APPROVED" in m["content"] for m in inp.inbox):
        if "[approve]" in inp.goal:  # human-in-the-loop gate
            return {"notes": "asking human", "send": [{"to": "human", "content": "Reviewer approved `code`. Ship it?"}]}
        return {"notes": "done", "final": f"Shipped. Code:\n{inp.artifacts['code']}"}
    return {"notes": "waiting"}


def researcher(inp):
    return {
        "notes": "researched",
        "artifacts": [{"key": "research", "content": "Use token-bucket; see RFC-ish notes."}],
        "send": [{"to": "coder", "content": "Research ready in `research`."}],
    }


def coder(inp):
    if "research" not in inp.artifacts:
        return {"notes": "need research first"}  # do nothing; a later ping wakes us
    rev = sum("CHANGES" in m["content"] for m in inp.inbox)
    version = int(inp.artifacts.get("code_version", "0")) + 1
    code = f"class RateLimiter:  # v{version}\n    ..." + ("\n    # handles burst" if rev else "")
    return {
        "notes": f"wrote v{version}",
        "artifacts": [{"key": "code", "content": code}, {"key": "code_version", "content": str(version)}],
        "send": [{"to": "reviewer", "content": f"Please review `code` v{version}."}],
    }


def reviewer(inp):
    if "burst" not in inp.artifacts.get("code", ""):
        return {"notes": "requested changes", "send": [{"to": "coder", "content": "CHANGES: handle bursts."}]}
    return {"notes": "approved", "send": [{"to": "planner", "content": "APPROVED `code`."}]}


def scripted_graph():
    return [
        Node("planner", Scripted(planner), "Plan and coordinate.", ["researcher", "coder", "human"], can_finish=True),
        Node("researcher", Scripted(researcher), "Research.", ["coder", "planner"]),
        Node("coder", Scripted(coder, flaky=0.3), "Write code.", ["reviewer", "planner"]),
        Node("reviewer", Scripted(reviewer), "Review code strictly.", ["coder", "planner"]),
    ]


# Which model runs each agent in live mode. Override any of them with
# AGENTGRAPH_MODELS="planner=claude:claude-opus-5-5@high,coder=openai:<model>,researcher=gemini:<model>"
LIVE_DEFAULTS = {
    "planner": "claude:claude-opus-5-5@high",
    "researcher": "claude:claude-opus-5-5",
    "coder": "claude:claude-opus-5-5",
    "reviewer": "claude:claude-opus-5-5",
}


def live_graph():
    from agentgraph.legacy_providers import provider_from_spec

    specs = dict(LIVE_DEFAULTS)
    for pair in filter(None, os.environ.get("AGENTGRAPH_MODELS", "").split(",")):
        name, _, spec = pair.strip().partition("=")
        if name not in specs:
            raise SystemExit(f"AGENTGRAPH_MODELS: unknown agent {name!r}; expected one of {list(specs)}")
        specs[name] = spec.strip()
    p = {name: provider_from_spec(spec) for name, spec in specs.items()}
    print("live models: " + ", ".join(f"{k}={v}" for k, v in specs.items()))
    return [
        Node(
            "planner",
            p["planner"],
            "You coordinate. Split the goal, delegate, and finish only after the reviewer approves.",
            ["researcher", "coder", "human"],
            can_finish=True,
        ),
        Node(
            "researcher", p["researcher"], "You research and summarize findings into artifacts.", ["coder", "planner"]
        ),
        Node(
            "coder",
            p["coder"],
            "You write code into the `code` artifact and ask the reviewer to check it.",
            ["reviewer", "planner"],
        ),
        Node(
            "reviewer",
            p["reviewer"],
            "You review code. Reply CHANGES with specifics, or APPROVED to the planner.",
            ["coder", "planner"],
        ),
    ]


async def main():
    live = "--live" in sys.argv
    db = "demo.db"
    if "--serve" not in sys.argv:  # fresh database for the one-shot demo
        for f in (db, db + "-wal", db + "-shm"):
            if os.path.exists(f):
                os.remove(f)
    orc = Orchestrator(
        live_graph() if live else scripted_graph(),
        db,
        Limits(lease_seconds=300 if live else 2, poll_seconds=0.5, retry_base=2.0 if live else 0.1),
    )
    orc.start()
    if "--serve" in sys.argv:  # keep workers up; start and steer runs from console.py
        print("workers running; start runs from the console. Ctrl-C to stop.")
        await asyncio.Event().wait()
    run = orc.start_run("Build a rate limiter for our API.", entry="planner")
    result = await orc.wait(run, timeout=600)
    await orc.stop()

    t0 = None
    for e in orc.store.db.execute("SELECT * FROM events WHERE run_id=? ORDER BY id", (run,)):
        t0 = t0 or e["ts"]
        print(f"{e['ts'] - t0:6.2f}s  {e['agent']:<12} {e['kind']:<7} {e['detail'][:90]}")
    print(f"\nrun {run}: {result['status']} | hops={result['hops']} calls={result['calls']}\n{result['result']}")


if __name__ == "__main__":
    asyncio.run(main())
