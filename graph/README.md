# agentgraph

Asynchronous, durable graph orchestration for terminal coding agents. Each
agent is a CLI you are already signed in to (Claude Code, Codex, Gemini CLI,
OpenCode), driven headless, so there are no API keys. Agents ping each other
through a shared mailbox and work without a central loop. You can watch and
steer every run from any device.

```
              ┌──────────── console.py (phone / laptop / tablet) ───────────┐
              │  watch runs · answer agent questions · steer · pause/cancel  │
              └───────────────────────────────┬──────────────────────────────┘
                                              │ HTTPS (behind Tailscale / CF Access)
┌─────────┐  ping  ┌─────────┐  ping  ┌───────▼───────┐
│ planner │◄──────►│  coder  │◄──────►│   mailbox +   │  runs · messages (leased)
│ claude  │        │  codex  │        │ artifact board│  artifacts · events · nodes
└────┬────┘        └────▲────┘        │   (SQLite)    │
     │ ping             │ ping        └───────▲───────┘
┌────▼──────┐      ┌────┴─────┐               │
│researcher │      │ reviewer │───────────────┘
│  gemini   │      │ opencode │
└───────────┘      └──────────┘
```

## How it works

| Concept | What it does |
|---|---|
| **Graph** | Each `Node` lists the agents it may message. Edges are permissions, not a fixed pipeline: agents choose at runtime whom to ping, so flows can branch, loop and fan in. |
| **Mailbox** | Every ping is a durable row. Workers *lease* messages, so if a worker crashes its messages are retried once the lease expires. A worker takes **all** queued messages for one (agent, run) at once, which groups bursts of pings together and lets results fan in. |
| **Runners** | Every agent has a runner with one contract (`run(input, context) -> action`): a headless terminal agent, a local job (training, evaluation), or a scripted stub for tests. Runners own their process trees, get only an allowlisted environment, and take their prompt on stdin, never on the command line. |
| **Action contract** | Every runner must return the same JSON: `send` (pings), `artifacts` (shared board), `final`. Edges are checked before anything is written. |
| **Artifacts** | Large content goes on the board, and messages refer to it by key. This keeps pings small and saves tokens. |
| **`human` mailbox** | Agents that have `human` as an edge can ask you a question. The run waits for your answer instead of being marked stalled. |
| **Guards** | Hop limit (an action that would pass it is not applied), per-action caps on sends and artifacts (20 each), per-run call, token and GPU-hour budgets (parallel jobs share one GPU-hours pool), retry limit with dead-lettering, stall detection, idempotent sends, and a check that discards an agent's output if the run was cancelled while the agent was thinking. |
| **Control** | Starting a run, steering, pausing, resuming and cancelling are plain database writes (`agentgraph.Control`), so they work from any process or device. |

## Run it locally

Scripted demo (no agents needed). It prints the trace of agents pinging each
other, including retries after simulated timeouts:

```bash
uv sync --locked
uv run python -m agentgraph.examples.demo_graph
```

Workers, console and notifications in one process (the same thing the phone
setups below run), then a run started and inspected from another terminal:

```bash
uv run graph serve
uv run graph start --goal "Build a rate limiter [approve]" --entry planner
uv run graph status --json
uv run graph ping <run-id> --to planner --message "ship it"
```

`serve` prints the console URL and the access token. A goal with `[approve]`
makes an agent ask you before it ships. Every command takes `--db PATH`
(default `AGENTGRAPH_DB` or `data/agentgraph.db`), `start` and `serve` take
`--graph module:callable` for your own graph, and `--dry-run` validates and
prints each agent's exact command line without running or writing anything.

### Live mode: real terminal agents

```bash
uv run graph --dry-run serve --mode live --json   # check every CLI and see its argv
uv run graph serve --mode live
```

Live mode drives the CLIs on this machine as yourself: `claude`, `codex`,
`gemini` and `opencode`, each signed in with your own subscription. agentgraph
never calls an LLM API and never passes API keys or tokens to the agents (they
get an allowlisted environment). Choose each agent's CLI and model with
`AGENTGRAPH_MODELS`, e.g.
`planner=claude-cli:opus,coder=codex-cli:<model>,researcher=gemini-cli:<model>`.
A missing CLI fails at start, naming the agent. The vendor of an agent is the vendor
of its pinned model, never of the CLI that drives it: `opencode-cli:openai/gpt-5` is
OpenAI. An implementer, verifier, judge or auditor with no pinned model, or a model
agentgraph cannot place, is refused. A verifier, judge or auditor on the same vendor as
the implementer is refused unless you pass `--allow-same-vendor`, and even then its
passing verdict counts only as `inconclusive (same vendor)`: the run ends
`inconclusive`, never `done`. The
`full` permission (no sandbox) needs `--allow-full`. So does any agent that runs
code an agent wrote, as you and with no sandbox: an `edit` agent given a test command,
or a verifier with a test gate. The example graphs have both, so they need it.
Only `claude`'s permission flags have been checked against the real CLI
(`scripts/containment_probe.py`). Codex, Gemini and OpenCode do not run at all
unless you pass `--allow-unprobed`, not even `read-only`: their own sandbox and
approval modes are all that confine them, and nobody has tested those here. A
verifier must use a different vendor from the implementer, so in practice every
graph with a verifier needs `--allow-unprobed`. Only with it does Gemini get
`--skip-trust`.
The probe covered claude 2.1.303 and 2.1.340; any other claude version, or one whose
`--version` can't be read, is treated the same way. A runner you write yourself must
declare `unprobed` and `runs_agent_code`, or it is treated as both.

## Use it from your phone

Both setups run `graph serve` and give you the same console. It works as a
home-screen app (open it in the phone's browser, then **Share → Add to Home
Screen** on iPhone or **⋮ → Add to Home screen** on Android). The first time,
paste the access token on the sign-in screen. Home-screen apps on iPhone
don't share Safari's storage, so the token is asked for once more there.

| | Fly.io (cloud) | Windows PC + Tailscale |
|---|---|---|
| Agents run when the Windows PC is off | yes | no |
| Reachable from | anywhere, HTTPS, token-protected | only your own devices on your tailnet |
| Cost | a few dollars a month | free |

### Option A: Fly.io (always on)

You need a Fly.io account and `flyctl` installed
(<https://fly.io/docs/flyctl/install/>). From this folder:

1. Log in:

   ```bash
   fly auth login
   ```

2. Pick a globally unique app name, put it on the `app =` line in
   `fly.toml`, and create the app:

   ```bash
   fly apps create agentgraph-yourname
   ```

3. Create the persistent volume that holds the database and token, in the
   same region as `primary_region`:

   ```bash
   fly volumes create agentgraph_data --size 1 --region iad
   ```

4. Generate the console token and a private ntfy topic name. Run this twice and keep both values.
   Fly needs the app to listen on all interfaces, so `serve` refuses to start there
   without a `MONITOR_TOKEN` of at least 24 characters:

   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(24))"
   ```

5. Set them as secrets, along with the public URL:

   ```bash
   fly secrets set MONITOR_TOKEN=<token> NTFY_TOPIC=agentgraph-<random> PUBLIC_URL=https://agentgraph-yourname.fly.dev
   ```

6. Deploy exactly one machine. SQLite needs a single writer, so `--ha=false` matters:

   ```bash
   fly deploy -c deploy/fly.toml --ha=false
   ```

7. Open `https://agentgraph-yourname.fly.dev` on your phone, sign in with
   the token and add it to your home screen.

The Fly image runs scripted mode. Live mode needs the agent CLIs installed and
signed in where the workers run, which this image does not do; run live
workers on your own machine (Option B) instead.

### Option B: your Windows PC + Tailscale (private)

1. Install Python 3.12 from <https://www.python.org/downloads/> and tick
   **Add python.exe to PATH**.
2. Copy this folder to the PC and double-click **`deploy/start-windows.bat`**. The
   first run installs dependencies, creates `agentgraph.env` from the example,
   and saves the access token to `data\console_token` (the log says where; it
   never prints the token itself).
3. Install Tailscale on the PC and on your phone (<https://tailscale.com/download>),
   and sign in to the same account on both.
4. In PowerShell on the PC, run the command below. It prints a private HTTPS address like
   `https://desktop-jhjb52e.<your-tailnet>.ts.net`. If it asks you to enable HTTPS
   certificates for your tailnet, follow its link.

   ```powershell
   tailscale serve --bg 8765
   ```

5. Edit `agentgraph.env`: set `PUBLIC_URL` to that address and `NTFY_TOPIC`
   to a long random name. For real agents also set `AGENTGRAPH_MODE=live`
   (the CLIs you are signed in to on this PC; no API keys). Restart
   `deploy/start-windows.bat`.
6. On your phone, with Tailscale connected, open the address, sign in and
   add it to your home screen.
7. Keep the PC awake (**Settings → System → Power → Sleep: Never** when plugged
   in). To start it automatically, add `deploy/start-windows.bat` to Task Scheduler
   with the trigger **At log on**.

Nothing is exposed to the internet: only devices signed in to your tailnet can
reach the console, and they still need the token.

### Push notifications (ntfy)

Install the **ntfy** app (iOS / Android), add a subscription to your
`NTFY_TOPIC` on `ntfy.sh`, and you'll get:

- **"planner needs you"** (high priority) when an agent asks you something
- **"Run done / failed / stalled"** when a run ends. Runs you cancel aren't reported.

Tapping one opens that run in the console when `PUBLIC_URL` is set.
Notifications contain the run's goal and the agent's question, never the
token. Anyone who knows a topic name on the public ntfy.sh server can read
it, so use a long random name, or a protected topic or self-hosted server
with `NTFY_TOKEN`.

### Security

Every API call needs the bearer token, compared in constant time. Writes also
require a JSON body, so a cross-site form can't forge a request. Anyone with
the token can steer your agents, which in live mode means spending your agent
subscriptions' usage and letting agents edit files in their working directories. Treat the token like a password and change it if it leaks: set
a new `MONITOR_TOKEN`, or delete `console_token` and restart.

## The test gate and its isolation

A verifier can run a test command (the gate) on the commit it verifies. That command is the implementer's
code, so by default it runs as you, with a throwaway home, and needs `--allow-full`. A passing gate counts
only as "inconclusive (gate not isolated)": the run stops and you accept or reject it (`graph accept` /
`graph reject`).

A gate counts as an isolated pass only when the identity its sandbox reports for that run is an entry in
`ISOLATED_GATES` (`agentgraph/core/orchestrator.py`). An entry pins the backend, its version, the OS, the
toolchain image and the backend's command line, with the probe run that proved it; none is recorded yet.
The first backend is rootless podman (`agentgraph/runners/sandbox.py`: `VerifierHandoff(...,
sandbox=PodmanSandbox(...))`): no network, a read-only root, no capabilities, an unprivileged user, a copy of
the checkout without `.git` as the only writable mount, and dependencies from a cache built from the base
branch's lockfile. `scripts/gate_probe.py` decides whether a backend isolates: it plants canaries, runs a
hostile test command through the gate and judges from the host side. Windows gates are never isolated.

Choose the backend once, for every gate of a run: `graph start --gate-backend podman` (and `serve`), or
`AGENTGRAPH_GATE_BACKEND=podman`, the flag winning; `--gate-cache DIR` adds a dependency cache. A graph whose
callable takes `gate` gets the choice; a podman choice with a graph that takes none is refused before anything
runs. `graph --dry-run start ...` prints a `gate:` line for every verifier, and `graph gate-status` says
whether a gate can be isolated on this machine; neither starts a container. When a gate is not isolated it
says why, in one fixed reason, in its report, in an event, in the question the run stops on, in the notice
and on the console:

- `host sandbox`: the gate runs on the host (the default);
- `not Linux`, `podman missing`, `podman rootful`;
- `no entry for this identity: none is recorded`, or `no entry for this identity (the nearest entry differs
  in <fields>)`, naming which of backend, version, OS, image and flags differ;
- `the cache does not cover this checkout`: the checkout's lockfile is not the one the cache was built from;
- `kernel <release> not covered and no probe wired`, or `kernel <release> not covered: its probe was <result>`.

`graph gate-cache build --base REF --requirements PATH --lockfile PATH DIR` builds the cache from the base
ref's files (never the working tree) in a container of its own, and refuses a directory inside, or holding,
the state directory, the repository or an agent's, or one of their worktrees.

### Getting an isolated gate

For a project that vendors `graph/` (the template among them), a gate is an isolated pass only when all of
these hold; otherwise it reads "inconclusive (gate not isolated: <reason>)" and the run waits for you:

1. Linux, with rootless podman at the version an `ISOLATED_GATES` entry names.
2. The entry's image pulled by digest (`podman pull <IMAGE>`; the gate never pulls).
3. Every gate and job built from one `GateChoice` (the graph declares `gate`), so the identity is read from
   the sandbox the command ran in, never from the agent's runner.
4. A kernel release the entry lists, or the probe the podman choice wires, run first in the same job and
   clean.
5. A test command the entry's image can run: the uncached image has only the standard library, so
   `python -m unittest` works and `pytest` needs a cached entry (built with `graph gate-cache build`).

Start `graph` with no `PYTHONPATH` that names a checkout, a worktree or the state directory. A package there
is imported before agentgraph's own, and nothing in agentgraph can refuse it (a gap line in the change).

A project whose gates do not go through `VerifierHandoff` records their facts with `gate_facts(sandbox,
checkout, probe, cancelled)`; a gate that writes those keys by hand is not supported. No entry is recorded
on this branch, so today every gate reads not isolated; an entry needs its own PR, probe evidence and the
owner's review.

## Files

| File | What |
|---|---|
| `agentgraph/core/` | Orchestrator, durable mailbox, `Control` (steering), prompt rendering (stdlib only) |
| `agentgraph/runners/` | Runners: headless terminal agents (claude, codex, gemini, opencode), local jobs, scripted stubs |
| `agentgraph/cli.py` | The `graph` command: start, ping, pause, resume, cancel, status, serve, `--dry-run` |
| `agentgraph/serve.py` | `python -m agentgraph.serve`, same as `graph serve` (used by the Dockerfile and the Windows launcher) |
| `agentgraph/console/server.py` | Phone-friendly web console and API |
| `agentgraph/notify.py` | ntfy push notifications |
| `agentgraph/examples/demo_graph.py` | The example graph: scripted agents plus live runner wiring (`AGENTGRAPH_MODELS`) |
| `deploy/Dockerfile`, `deploy/fly.toml`, `scripts/docker_smoke.sh` | Cloud deployment and its smoke test |
| `scripts/check.sh`, `scripts/prove_tests.py` | All checks, and the named mutants that show each test fails on broken code |
| `scripts/verify_graph.py` | One graph run with evidence JSON (the `verify-graph` skill) |
| `deploy/start-windows.bat`, `deploy/agentgraph.env.example` | Windows / Tailscale setup |

## Using GitHub as well

GitHub works well for **coarse, code-shaped, human-visible** work. It is a
poor fit as the high-frequency message bus. Use both:

| Layer | Use |
|---|---|
| agentgraph mailbox | Fast agent-to-agent pings (seconds), retries, budgets, fan-in |
| GitHub Issues / PRs | Units of work that produce code. A PR is the artifact, review comments are the feedback loop, and branch protection plus CI are the quality gate. |
| GitHub Actions / coding agents | Running code-writing agents in disposable runners (Claude Code Action, Copilot coding agent, Codex, Gemini CLI). The issue or PR thread records what they did. |
| GitHub mobile app | Monitoring and steering coding work from your phone for free (comments, `@mention`s, approvals) |

To connect them, give the `coder` node a tool or action that opens an issue
or PR instead of writing to the `code` artifact, and have a GitHub webhook
(PR merged, review submitted, CI failed) call `Control.ping(run_id, "planner", ...)`.
Why GitHub shouldn't be the bus itself: Actions take tens of seconds to start,
API rate limits apply, and threads aren't transactional.

## Protocol efficiency (research snapshot, Dec 2026)

Most of these numbers come from the vendor that ships the technique, so read
them that way. **No source shows a 100x gain across a whole task.** The large
multiples apply to the context taken up by *tool definitions*. Independent
measurements of whole tasks show roughly 3–17x fewer tokens.

| Lever | Reported gain | Source |
|---|---|---|
| **Tools as code**: a sandbox with `search()` and `execute()` against a typed API instead of one JSON tool per operation; results filtered in code | 150K → 2K tokens on one workflow (Anthropic). About 1.17M → 1K tokens of tool definitions for about 2,500 endpoints (Cloudflare). **70–90% fewer tokens, with better task accuracy (independent)** | [Anthropic](https://www.anthropic.com/engineering/code-execution-with-mcp), [Cloudflare](https://blog.cloudflare.com/code-mode-mcp/), [arXiv 2611.19123](https://arxiv.org/abs/2611.19123) |
| **Deferred tool loading**: Claude tool search / `defer_loading`, OpenAI `tool_search`, Agent Skills | About 85% less upfront context. Tool-choice accuracy 49% → 74% (Opus 4). Prompt cache stays intact. | [Anthropic](https://www.anthropic.com/engineering/advanced-tool-use) |
| **Programmatic tool calling**: many tool calls in one code run | 37% fewer tokens on average, and fewer model round-trips (the main latency lever) | same |
| **Pass references, not transcripts** (artifacts here) | Targets the ~15x token multiplier of multi-agent systems | [Anthropic multi-agent](https://www.anthropic.com/engineering/multi-agent-research-system) |
| **Central coordinator** instead of independent agents | Error amplification 17.2x independent vs 4.4x with a coordinator. Multi-agent made sequential reasoning tasks 39–70% worse. | [arXiv 2512.08296](https://arxiv.org/abs/2512.08296) |
| **Stateless MCP (2026-07-28 spec)**: no session handshake, `Mcp-Method` routing headers, list caching with `ttlMs`, Tasks extension | Operational: any server instance can answer any request, which suits a durable mailbox. No latency benchmarks published. | [MCP blog](https://blog.modelcontextprotocol.io/posts/2026-07-28/) |
| A2A v1.0 (gRPC binding, signed Agent Cards) | Useful at trust or organization boundaries. Only overhead inside one orchestrator. | [A2A v1](https://a2a-protocol.org/latest/whats-new-v1/) |
| Compact encodings (TOON/TRON), latent or KV-cache messaging | 18–27% fewer tokens but 9–14 points lower accuracy. Latent messaging is worse than text so far. | [arXiv 2605.29676](https://arxiv.org/abs/2605.29676), [arXiv 2612.03355](https://arxiv.org/abs/2612.03355) |

This repo already applies **pass references, not transcripts**: `render_prompt`
shows each agent an index of the artifact board and inlines only the artifacts
referenced as `` `key` `` in its new messages. On a synthetic board of 11 large
artifacts, that made the prompt about 9x smaller. The next step with the most
leverage is to give agents tools through a code-execution sandbox (`search` +
`execute`) instead of listing every MCP tool.

## Production swaps

- SQLite → Postgres (`SELECT ... FOR UPDATE SKIP LOCKED`) or Redis Streams /
  NATS JetStream once workers run on several hosts.
- Polling → `LISTEN/NOTIFY` or stream subscriptions for instant wake-ups.
- Console polling → Server-Sent Events (SSE).
- Add per-run cost tracking from the CLIs' usage fields to the `runs` row.

## Writing your own graph

A graph is a set of agents wired together by who may message whom. Each agent
is backed by a runner; `ScriptedRunner` answers with canned replies, so you can
run a whole graph with no CLI and no network. `Orchestrator` drives the run
until it ends; with no verifier in the graph it ends `ungated`, since nothing
checked the result.

```python
import asyncio
import os
import tempfile

from agentgraph.core import AgentInput, Node, Orchestrator
from agentgraph.runners.scripted import ScriptedRunner


def ask(inp: AgentInput) -> dict:
    return {"notes": "asked", "send": [{"to": "worker", "content": "say hello"}]}


def answer(inp: AgentInput) -> dict:
    return {"notes": "answered", "final": "hello from worker"}


nodes = [
    Node("boss", ScriptedRunner(ask, latency=(0, 0)), "Delegate.", can_message=["worker"]),
    Node("worker", ScriptedRunner(answer, latency=(0, 0)), "Answer.", can_finish=True),
]


async def main():
    db = os.path.join(tempfile.mkdtemp(), "graph.db")
    orch = Orchestrator(nodes, db_path=db)
    orch.start()
    try:
        run_id = orch.start_run("greet", entry="boss")
        return await orch.wait(run_id, timeout=30)
    finally:
        await orch.stop()


result = asyncio.run(main())
print(result["status"], result["result"])
```

## License

MIT. The license text is in [`LICENSE`](LICENSE), in this directory, so it travels with a vendored copy.
