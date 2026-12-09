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


def _agent_code_nodes():
    from agentgraph.runners.handoff import ImplementerHandoff, VerifierHandoff

    tester = HeadlessRunner("claude-cli", permission="edit", exe=["claude"], test_command="python -m pytest -q")
    gate = VerifierHandoff(HeadlessRunner("codex-cli", exe=["codex"]), test_command=["python", "-m", "pytest"])
    return {
        "edit-with-tests": Node("builder", tester, "", permission="edit"),
        "implementer-with-tests": Node("builder", ImplementerHandoff(tester, "c1"), "", permission="edit"),
        "verifier-with-gate": Node("builder", gate, ""),
    }


@pytest.mark.parametrize("kind", ["edit-with-tests", "implementer-with-tests", "verifier-with-gate"])
def test_running_agent_written_code_needs_the_opt_in(tmp_path, kind):
    """An agent that may edit a test and then run it runs code as you; so does a gate over its commit.
    Path scopes can't contain that, so it is `full`-class (review defect 3, D3)."""
    n = _agent_code_nodes()[kind]
    with pytest.raises(ValueError) as e:
        Orchestrator([n], str(tmp_path / "m.db"))
    assert "builder" in str(e.value) and "--allow-full" in str(e.value) and "code" in str(e.value)
    orc = Orchestrator([n], str(tmp_path / "ok.db"), Limits(allow_full=True))
    orc.store.close()
    orc.records.close()


def test_an_edit_agent_without_a_test_command_needs_no_opt_in(tmp_path):
    n = Node("builder", HeadlessRunner("claude-cli", permission="edit", exe=["claude"]), "", permission="edit")
    orc = Orchestrator([n], str(tmp_path / "m.db"))
    orc.store.close()
    orc.records.close()
