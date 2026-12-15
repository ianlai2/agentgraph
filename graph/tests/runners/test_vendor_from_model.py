"""The vendor comes from the pinned model, never from the CLI (the user's item 9). Since proof verification
it is recorded and decides nothing (tests/core/test_vendor_gate.py)."""

import pytest

from agentgraph.runners import cli_specs


@pytest.mark.parametrize(
    ("model", "vendor"),
    [
        ("opus", "anthropic"),
        ("opus[1m]", "anthropic"),
        ("claude-opus-5-5", "anthropic"),
        ("claude-opus-5-5@high", "anthropic"),
        ("anthropic/claude-sonnet-4-5", "anthropic"),
        ("openrouter/anthropic/claude-sonnet-4", "anthropic"),
        ("us.anthropic.claude-3-5-sonnet-20240620-v1:0", "anthropic"),
        ("amazon-bedrock/anthropic.claude-sonnet-4", "anthropic"),
        ("gpt-6-astra", "openai"),
        ("o3", "openai"),
        ("openai/gpt-5.1", "openai"),
        ("codex-mini-latest", "openai"),
        ("gemini-2.5-pro", "google"),
        ("google/gemini-3-pro", "google"),
        ("grok-4", "xai"),
        # fails closed: a contradiction, no known family, nothing pinned
        ("openai/claude-opus", None),
        ("anthropic/gpt-5", None),
        ("openrouter/openai/claude-x", None),
        ("mycorp/claude-opus", None),  # a prefix nobody reviewed: never skipped, never a guess
        ("openrouter/local/gpt-5", None),
        ("claudette", None),
        ("gpt5", None),
        ("o3x", None),
        ("my-finetune", None),
        ("anthropic/", None),
        ("", None),
        (None, None),
    ],
)
def test_the_vendor_is_read_from_the_model(model, vendor):
    assert cli_specs.vendor_of_model(model) == vendor
