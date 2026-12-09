"""Legacy LLM SDK providers. Deleted in task 4.8; banned everywhere else (TID251)."""

from __future__ import annotations

import asyncio
import json
from typing import Protocol

from .core.prompt import render_prompt
from .core.types import ACTION_SCHEMA, AgentInput, RunContext, RunResult


class Provider(Protocol):
    async def act(self, inp: AgentInput) -> dict: ...


class ProviderRunner:
    """Adapts an old async SDK provider to the runner contract until task 4.11 deletes both."""

    name = "legacy-sdk"

    def __init__(self, provider: Provider, vendor: str):
        self.provider, self.vendor = provider, vendor

    def run(self, inp: AgentInput, ctx: RunContext) -> RunResult:
        return RunResult(asyncio.run(self.provider.act(inp)), {"vendor": self.vendor})


class ClaudeProvider:
    """Anthropic SDK (pip install anthropic)."""

    def __init__(self, model: str = "claude-opus-5-5", effort: str = "medium"):
        import anthropic

        self.client = anthropic.AsyncAnthropic()
        self.model, self.effort = model, effort

    async def act(self, inp: AgentInput) -> dict:
        resp = await self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # re-run on a fallback model if a safety classifier declines
            system=inp.system,
            messages=[{"role": "user", "content": render_prompt(inp)}],
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": ACTION_SCHEMA}},
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError(f"refused: {resp.stop_details}")
        text = next(b.text for b in resp.content if b.type == "text")
        return json.loads(text)


class OpenAIProvider:
    """OpenAI SDK (pip install openai). Not exercised here: verify against your SDK version."""

    def __init__(self, model: str):
        from openai import AsyncOpenAI

        self.client, self.model = AsyncOpenAI(), model

    async def act(self, inp: AgentInput) -> dict:
        resp = await self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": inp.system}, {"role": "user", "content": render_prompt(inp)}],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "action", "strict": True, "schema": ACTION_SCHEMA},
            },
        )
        return json.loads(resp.choices[0].message.content)


class GeminiProvider:
    """Google Gen AI SDK (pip install google-genai). Not exercised here: verify against your SDK version."""

    def __init__(self, model: str):
        from google import genai

        self.client, self.model = genai.Client(), model

    async def act(self, inp: AgentInput) -> dict:
        resp = await self.client.aio.models.generate_content(
            model=self.model,
            contents=render_prompt(inp),
            config={"system_instruction": inp.system, "response_mime_type": "application/json"},
        )
        return json.loads(resp.text)


def provider_from_spec(spec: str) -> ProviderRunner:
    """'claude:claude-opus-5-5@high', 'openai:<model>', 'gemini:<model>'."""
    kind, _, rest = spec.partition(":")
    model, _, effort = rest.partition("@")
    if kind == "claude":
        return ProviderRunner(ClaudeProvider(model or "claude-opus-5-5", effort or "medium"), "anthropic")
    if not model:
        raise ValueError(f"{spec!r}: give a model id, e.g. {kind}:<model>")
    if kind == "openai":
        return ProviderRunner(OpenAIProvider(model), "openai")
    if kind == "gemini":
        return ProviderRunner(GeminiProvider(model), "google")
    raise ValueError(f"unknown provider in {spec!r}; use claude, openai or gemini")
