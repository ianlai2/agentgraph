from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "notes": {"type": "string", "description": "One-line summary of what you did."},
        "send": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["to", "content"],
                "additionalProperties": False,
            },
        },
        "artifacts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["key", "content"],
                "additionalProperties": False,
            },
        },
        "final": {"type": "string", "description": "Final answer for the run, or empty string."},
    },
    "required": ["notes", "send", "artifacts", "final"],
    "additionalProperties": False,
}


@dataclass
class AgentInput:
    run_id: str
    goal: str
    agent: str
    system: str
    inbox: list[dict]  # messages being handled now (sender, content)
    artifacts: dict[str, str]  # shared board for this run
    can_message: list[str]
    can_finish: bool


class Provider(Protocol):
    async def act(self, inp: AgentInput) -> dict: ...


@dataclass
class Node:
    name: str
    provider: Provider
    system: str
    can_message: list[str] = field(default_factory=list)
    can_finish: bool = False
    concurrency: int = 1


@dataclass
class Limits:
    max_hops: int = 50  # total messages per run
    max_calls: int = 40  # total agent invocations per run
    max_attempts: int = 5  # per message before dead-letter
    retry_base: float = 2.0  # seconds; doubles each attempt (capped at lease_seconds)
    lease_seconds: float = 120  # must exceed the slowest model call
    poll_seconds: float = 1.0  # fallback poll for cross-process senders
    stall_seconds: float = 5.0  # idle time before a run is declared stalled
