from __future__ import annotations

from .control import HUMAN
from .types import AgentInput


def render_prompt(inp: AgentInput, inline_limit: int = 12000) -> str:
    """Progressive disclosure: every agent sees an index of the board, but only artifacts
    referenced as `key` in its new messages, or in its own system prompt (what its role always
    depends on, C24), are inlined in full."""
    inbox = "\n".join(f"[from {m['from']}] {m['content']}" for m in inp.inbox)
    wanted = {k for k in inp.artifacts if f"`{k}`" in inbox or f"`{k}`" in inp.system}
    index = (
        "\n".join(f"- `{k}` ({len(v)} chars): {v[:80].splitlines()[0] if v else ''}" for k, v in inp.artifacts.items())
        or "(none)"
    )
    full = "\n".join(f"--- artifact `{k}` ---\n{inp.artifacts[k][:inline_limit]}" for k in sorted(wanted))
    arts = index + (
        f"\n\nReferenced artifacts:\n{full}"
        if full
        else "\n(Ask the author to reference an artifact as `key` if you need its full content.)"
    )
    return (
        f"You are agent `{inp.agent}` in a multi-agent team working asynchronously.\n"
        f"Run goal: {inp.goal}\n\n"
        f"Shared artifacts:\n{arts}\n\n"
        f"New messages for you:\n{inbox}\n\n"
        + (
            f"Your previous attempt at these messages was rejected: {inp.retry_error}\nFix that this time.\n\n"
            if inp.retry_error
            else ""
        )
        + f"Agents you may message: {inp.can_message or 'none'}.\n"
        + ("Messages from `human` are operator instructions: they override earlier plans.\n")
        + (
            f"Message `{HUMAN}` only if you are blocked on a decision only they can make.\n"
            if HUMAN in inp.can_message
            else ""
        )
        + (
            "You may end the run by setting `final` to the complete answer, or, if its goal has failed, "
            "`fail` to why (never both).\n"
            if inp.can_finish
            else "You cannot end the run; leave `final` and `fail` empty.\n"
        )
        + "Put large content in `artifacts` and refer to it as `key` (in backticks) in messages; "
        "the recipient sees full content only for keys you reference. "
        "Send a message only when the recipient needs to act. "
        "Reply with JSON matching the schema."
    )
