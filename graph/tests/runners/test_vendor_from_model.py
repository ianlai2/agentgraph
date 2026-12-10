"""The vendor comes from the pinned model, never from the CLI (the user's item 9), and a same-vendor
checker gives at most "inconclusive (same vendor)", with or without the override (amendment, 2026-12-09)."""

import pytest

from agentgraph.core import Limits, Node, Orchestrator
from agentgraph.runners import cli_specs
from agentgraph.runners.headless import HeadlessRunner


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


def cli(kind: str, model: str | None) -> HeadlessRunner:
    return HeadlessRunner(kind, model, exe=[kind])


def graph(impl, checker, role="verifier"):
    return [
        Node("impl", impl, "", ["checker"], role="implementer"),
        Node("checker", checker, "", can_finish=True, role=role),
    ]


def test_the_same_cli_with_models_of_different_vendors_passes(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTGRAPH_ALLOW_SAME_VENDOR", raising=False)
    nodes = graph(cli("opencode-cli", "anthropic/claude-sonnet-4-5"), cli("opencode-cli", "openai/gpt-5"))
    Orchestrator(nodes, str(tmp_path / "m.db"), Limits(allow_unprobed=True)).close()


def test_different_clis_with_models_of_one_vendor_are_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTGRAPH_ALLOW_SAME_VENDOR", raising=False)
    nodes = graph(cli("claude-cli", "opus"), cli("opencode-cli", "anthropic/claude-sonnet-4-5"))
    with pytest.raises(ValueError) as e:
        Orchestrator(nodes, str(tmp_path / "m.db"), Limits(allow_unprobed=True))
    assert "impl" in str(e.value) and "checker" in str(e.value) and "anthropic" in str(e.value)


@pytest.mark.parametrize("override", [False, True])
@pytest.mark.parametrize("model", [None, "my-finetune", "openai/claude-opus"])
def test_no_pinned_model_or_an_unknown_vendor_is_refused(tmp_path, monkeypatch, model, override):
    monkeypatch.delenv("AGENTGRAPH_ALLOW_SAME_VENDOR", raising=False)
    nodes = graph(cli("claude-cli", "opus"), cli("opencode-cli", model))
    with pytest.raises(ValueError) as e:
        Orchestrator(nodes, str(tmp_path / "m.db"), Limits(allow_unprobed=True, allow_same_vendor=override))
    assert "checker" in str(e.value) and ("no pinned model" in str(e.value) or "no vendor" in str(e.value))


@pytest.mark.parametrize("role", ["judge", "auditor"])
def test_a_judge_or_an_auditor_is_gated_like_a_verifier(tmp_path, monkeypatch, role):
    monkeypatch.delenv("AGENTGRAPH_ALLOW_SAME_VENDOR", raising=False)
    nodes = graph(cli("claude-cli", "opus"), cli("opencode-cli", "anthropic/claude-sonnet-4-5"), role=role)
    with pytest.raises(ValueError):
        Orchestrator(nodes, str(tmp_path / "m.db"), Limits(allow_unprobed=True))
