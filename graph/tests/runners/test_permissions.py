"""4.7 Permission levels: `full` is refused at load without the explicit opt-in."""

import pytest

from agentgraph.core import Limits, Node, Orchestrator
from agentgraph.runners.headless import HeadlessRunner


def node(permission: str) -> Node:
    return Node(
        "builder",
        HeadlessRunner("claude-cli", permission=permission, exe=["claude"], cli_version="2.1.340"),
        "",
        permission=permission,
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

    tester = HeadlessRunner(
        "claude-cli", permission="edit", exe=["claude"], test_command="python -m pytest -q", cli_version="2.1.340"
    )
    gate = VerifierHandoff(
        HeadlessRunner("codex-cli", exe=["codex"]), test_command=["python", "-m", "pytest"], change_id="main"
    )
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
    n = Node(
        "builder",
        HeadlessRunner("claude-cli", permission="edit", exe=["claude"], cli_version="2.1.340"),
        "",
        permission="edit",
    )
    orc = Orchestrator([n], str(tmp_path / "m.db"))
    orc.store.close()
    orc.records.close()


@pytest.mark.parametrize("cli", ["codex-cli", "gemini-cli", "opencode-cli"])
@pytest.mark.parametrize("permission", ["edit", "full"])
def test_an_unprobed_cli_is_refused_above_read_only(tmp_path, cli, permission):
    """Steering's re-review: no probe evidence for a CLI's flags means it may not edit, wrapped or not,
    until the user says so with --allow-unprobed. `--allow-full` alone is not that."""
    from agentgraph.runners.handoff import ImplementerHandoff

    for runner in (
        HeadlessRunner(cli, permission=permission, exe=[cli]),
        ImplementerHandoff(HeadlessRunner(cli, permission=permission, exe=[cli]), "c"),
    ):
        with pytest.raises(ValueError) as e:
            Orchestrator([Node("worker", runner, "")], str(tmp_path / "m.db"), Limits(allow_full=True))
        assert cli.removesuffix("-cli") in str(e.value) and "--allow-unprobed" in str(e.value)
    orc = Orchestrator(
        [Node("worker", HeadlessRunner(cli, permission=permission, exe=[cli]), "")],
        str(tmp_path / "ok.db"),
        Limits(allow_full=True, allow_unprobed=True),
    )
    orc.store.close()
    orc.records.close()


@pytest.mark.parametrize("cli", ["codex-cli", "gemini-cli", "opencode-cli"])
def test_an_unprobed_cli_may_read(tmp_path, cli):
    orc = Orchestrator(
        [Node("reader", HeadlessRunner(cli, permission="read-only", exe=[cli]), "")], str(tmp_path / "m.db")
    )
    orc.store.close()
    orc.records.close()


class _DuckRunner:
    """A runner that declares nothing about its safety: a third-party or hand-written runner."""

    name, vendor = "duck", "duck"

    def run(self, inp, ctx):  # pragma: no cover - never called
        raise AssertionError


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize(
    ("limits", "missing"),
    [
        (Limits(), "--allow-unprobed"),
        (Limits(allow_unprobed=True), "--allow-full"),
    ],
)
def test_a_runner_that_declares_nothing_gets_the_unsafe_answer(tmp_path, wrapped, limits, missing):
    """Steering's verification of `67c5697`, item 2: the gate read `unprobed` and `runs_agent_code` with a
    default of False, so a duck-typed runner, or a wrapper around one, passed both. Undeclared now means
    unprobed and running agent code: it needs both opt-ins."""
    from agentgraph.runners.handoff import ImplementerHandoff

    runner = ImplementerHandoff(_DuckRunner(), "c") if wrapped else _DuckRunner()
    with pytest.raises(ValueError, match=missing):
        Orchestrator([Node("worker", runner, "")], str(tmp_path / "m.db"), limits)
    orc = Orchestrator(
        [Node("worker", runner, "")], str(tmp_path / "ok.db"), Limits(allow_full=True, allow_unprobed=True)
    )
    orc.store.close()
    orc.records.close()


@pytest.mark.parametrize("version", ["2.1.999", None])
def test_a_claude_version_nobody_probed_is_refused_above_read_only(tmp_path, version):
    """Steering's verification of `67c5697`, item 3: a version that differed from the pin only warned, so
    an unprobed claude release ran at `edit` on flags checked against another. Now a version outside the
    probed set, or one that could not be read, is unprobed: read-only unless --allow-unprobed."""
    runner = HeadlessRunner("claude-cli", permission="edit", exe=["claude"], cli_version=version)
    with pytest.raises(ValueError, match="--allow-unprobed"):
        Orchestrator([Node("worker", runner, "")], str(tmp_path / "m.db"), Limits(allow_full=True))
    reader = HeadlessRunner("claude-cli", permission="read-only", exe=["claude"], cli_version=version)
    for ok, limits in ((reader, Limits()), (runner, Limits(allow_unprobed=True))):
        orc = Orchestrator([Node("worker", ok, "")], str(tmp_path / f"{id(ok)}.db"), limits)
        orc.store.close()
        orc.records.close()


@pytest.mark.parametrize("version", ["2.1.303", "2.1.340"])
def test_a_probed_claude_version_may_edit(tmp_path, version):
    runner = HeadlessRunner("claude-cli", permission="edit", exe=["claude"], cli_version=version)
    orc = Orchestrator([Node("worker", runner, "")], str(tmp_path / "m.db"))
    orc.store.close()
    orc.records.close()
