"""agentgraph: asynchronous, durable, multi-provider agent graph orchestration.

Model
-----
* A Graph is a set of nodes (agents). Each node lists the nodes it may message
  (its edges). Edges are permissions, not a fixed pipeline: agents decide at
  runtime whom to ping, so the actual flow can branch, loop and fan in.
* Every message is a row in a durable mailbox (SQLite here; swap in Postgres,
  Redis Streams or NATS for multi-host). Workers lease messages, so a crashed
  worker's message is retried after its lease expires.
* A worker drains *all* queued messages for one (agent, run) at once, which
  coalesces bursts of pings and gives natural fan-in.
* Agents answer with a structured Action (JSON schema): messages to send,
  artifacts to write to the shared board, and an optional final answer.
  Large content lives in artifacts; messages reference artifacts by key.
* Guards: edge validation, hop limit per run, call budget per run, retry
  limit with dead-lettering, stall detection, idempotent sends.
"""

__version__ = "0.2.0"

from .core import (  # noqa: E402
    ACTION_SCHEMA,
    HUMAN,
    AgentInput,
    Control,
    Limits,
    Node,
    Orchestrator,
    Provider,
    Store,
    render_prompt,
)

__all__ = [
    "ACTION_SCHEMA",
    "HUMAN",
    "AgentInput",
    "Control",
    "Limits",
    "Node",
    "Orchestrator",
    "Provider",
    "Store",
    "render_prompt",
    "__version__",
]
