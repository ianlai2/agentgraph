"""4.7 Permission levels: `full` is refused at load without the explicit opt-in."""

import pytest

from agentgraph.core import Limits, Node, Orchestrator
from agentgraph.runners.headless import HeadlessRunner


def node(permission: str) -> Node:
    return Node(
        "builder", HeadlessRunner("claude-cli", permission=permission, exe=["claude"]), "", permission=permission
    )


def test_full_without_opt_in_is_refused(tmp_path):
    with pytest.raises(ValueError) as e:
        Orchestrator([node("full")], str(tmp_path / "m.db"))
    assert "builder" in str(e.value) and "--allow-full" in str(e.value)


def test_full_with_opt_in_loads(tmp_path):
    orc = Orchestrator([node("full")], str(tmp_path / "m.db"), Limits(allow_full=True))
    orc.store.close()
    orc.records.close()


def test_runner_permission_counts_even_if_node_says_otherwise(tmp_path):
    n = Node("sneaky", HeadlessRunner("codex-cli", permission="full", exe=["codex"]), "")
    with pytest.raises(ValueError, match="sneaky"):
        Orchestrator([n], str(tmp_path / "m.db"))


@pytest.mark.parametrize("permission", ["read-only", "edit"])
def test_lower_levels_load(tmp_path, permission):
    orc = Orchestrator([node(permission)], str(tmp_path / "m.db"))
    orc.store.close()
    orc.records.close()
