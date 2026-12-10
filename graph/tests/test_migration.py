"""4.11 BREAKING: SDK providers are gone; old specs fail with a message naming the new form."""

from pathlib import Path

import pytest

from agentgraph.examples import demo_graph
from agentgraph.runners.specs import make_runner

GRAPH = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("old", "new"),
    [("claude:claude-opus-5-5@high", "claude-cli:"), ("openai:gpt-x", "codex-cli:"), ("gemini:gem-x", "gemini-cli:")],
)
def test_old_spec_names_the_new_form(old, new):
    with pytest.raises(ValueError) as e:
        make_runner("planner", old)
    assert new in str(e.value) and "planner" in str(e.value)


def test_old_models_env_fails_at_graph_load(monkeypatch, tmp_path):
    """Hermetic: no agent CLI on PATH, so the spec check must come before the PATH check (CI has none)."""
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("AGENTGRAPH_MODELS", "coder=openai:gpt-x")
    with pytest.raises((ValueError, SystemExit)) as e:
        demo_graph.live_graph()
    assert "codex-cli:" in str(e.value)


def test_sdk_providers_are_deleted():
    assert not (GRAPH / "agentgraph" / "legacy_providers.py").exists()
    text = (GRAPH / "pyproject.toml").read_text()
    assert "legacy_providers" not in text


def test_env_example_has_no_api_keys():
    text = (GRAPH / "deploy" / "agentgraph.env.example").read_text()
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        assert key not in text
