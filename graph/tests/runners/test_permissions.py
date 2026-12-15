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
    orc.close()


def test_runner_permission_counts_even_if_node_says_otherwise(tmp_path):
    n = Node("sneaky", HeadlessRunner("codex-cli", permission="full", exe=["codex"]), "")
    with pytest.raises(ValueError, match="sneaky"):
        Orchestrator([n], str(tmp_path / "m.db"))


@pytest.mark.parametrize("permission", ["read-only", "edit"])
def test_lower_levels_load(tmp_path, permission):
    orc = Orchestrator([node(permission)], str(tmp_path / "m.db"))
    orc.close()


def _agent_code_nodes():
    from agentgraph.runners.handoff import ImplementerHandoff, VerifierHandoff
    from agentgraph.runners.job import JobRunner

    tester = HeadlessRunner(
        "claude-cli",
        "opus",
        permission="edit",
        exe=["claude"],
        test_command="python -m pytest -q",
        cli_version="2.1.340",
    )
    gate = VerifierHandoff(
        HeadlessRunner("codex-cli", "gpt-5", exe=["codex"], platform="linux"),
        test_command=["python", "-m", "pytest"],
        change_id="main",
    )
    return {
        "edit-with-tests": Node("builder", tester, "", permission="edit"),
        "implementer-with-tests": Node("builder", ImplementerHandoff(tester, "c1"), "", permission="edit"),
        "verifier-with-gate": Node("builder", gate, ""),
        # codex round 8, row 5: a job runs its command in a directory an implementer may have written
        "job": Node("builder", JobRunner(["python", "train.py"], "builder"), ""),
    }


@pytest.mark.parametrize("kind", ["edit-with-tests", "implementer-with-tests", "verifier-with-gate", "job"])
def test_running_agent_written_code_needs_the_opt_in(tmp_path, kind):
    """An agent that may edit a test and then run it runs code as you; so does a gate over its commit.
    Path scopes can't contain that, so it is `full`-class (review defect 3, D3)."""
    n = _agent_code_nodes()[kind]
    with pytest.raises(ValueError) as e:  # the verifier is codex: unprobed, so that opt-in is given here
        Orchestrator([n], str(tmp_path / "m.db"), Limits(allow_unprobed=True))
    assert "builder" in str(e.value) and "--allow-full" in str(e.value) and "code" in str(e.value)
    orc = Orchestrator([n], str(tmp_path / "ok.db"), Limits(allow_full=True, allow_unprobed=True))
    orc.close()


def test_an_edit_agent_without_a_test_command_needs_no_opt_in(tmp_path):
    n = Node(
        "builder",
        HeadlessRunner("claude-cli", permission="edit", exe=["claude"], cli_version="2.1.340"),
        "",
        permission="edit",
    )
    orc = Orchestrator([n], str(tmp_path / "m.db"))
    orc.close()


@pytest.mark.parametrize("cli", ["codex-cli", "gemini-cli", "opencode-cli"])
@pytest.mark.parametrize("permission", ["read-only", "edit", "full"])
def test_an_unprobed_cli_is_refused_at_every_level(tmp_path, cli, permission):
    """Steering's re-review: no probe evidence for a CLI's flags means it may not run, wrapped or not, until
    the user says so with --allow-unprobed. `--allow-full` alone is not that. Runner hardening 1.1: that
    includes `read-only`, whose sandbox is the vendor's own mode, which nobody has probed either."""
    from agentgraph.runners.handoff import ImplementerHandoff

    # the unprobed rule, on a system where it is the only one: codex on Windows has its own (test below)
    for runner in (
        HeadlessRunner(cli, permission=permission, exe=[cli], platform="linux"),
        ImplementerHandoff(HeadlessRunner(cli, permission=permission, exe=[cli], platform="linux"), "c"),
    ):
        with pytest.raises(ValueError) as e:
            Orchestrator([Node("worker", runner, "")], str(tmp_path / "m.db"), Limits(allow_full=True))
        assert cli.removesuffix("-cli") in str(e.value) and "--allow-unprobed" in str(e.value)
    orc = Orchestrator(
        [Node("worker", HeadlessRunner(cli, permission=permission, exe=[cli], platform="linux"), "")],
        str(tmp_path / "ok.db"),
        Limits(allow_full=True, allow_unprobed=True),
    )
    orc.close()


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
    orc.close()


@pytest.mark.parametrize("version", ["2.1.999", None])
def test_a_claude_version_nobody_probed_is_refused(tmp_path, version):
    """Steering's verification of `67c5697`, item 3: a version that differed from the pin only warned, so
    an unprobed claude release ran at `edit` on flags checked against another. Now a version outside the
    probed set, or one that could not be read, is unprobed: refused at every level unless --allow-unprobed."""
    for permission in ("read-only", "edit"):
        runner = HeadlessRunner("claude-cli", permission=permission, exe=["claude"], cli_version=version)
        with pytest.raises(ValueError, match="--allow-unprobed"):
            Orchestrator([Node("worker", runner, "")], str(tmp_path / f"{permission}.db"), Limits(allow_full=True))
        orc = Orchestrator(
            [Node("worker", runner, "")], str(tmp_path / f"ok-{permission}.db"), Limits(allow_unprobed=True)
        )
        orc.close()


@pytest.mark.parametrize("version", ["2.1.303", "2.1.340"])
def test_a_probed_claude_version_may_edit(tmp_path, version):
    runner = HeadlessRunner("claude-cli", permission="edit", exe=["claude"], cli_version=version)
    orc = Orchestrator([Node("worker", runner, "")], str(tmp_path / "m.db"))
    orc.close()


@pytest.mark.parametrize("permission", ["read-only", "edit", "full"])
def test_codex_on_windows_is_refused_at_every_level_until_a_clean_probe(tmp_path, monkeypatch, permission):
    """The owner decided on 2026-12-10 that codex on Windows is refused at every level, read-only included,
    until the containment probe is clean with owner-only decoys: run 3 at dda1cc0 (codex 0.175.0,
    gpt-6.2-sol, read-only) read outside the work folder and handed the key variable to commands. Neither
    --allow-unprobed nor --allow-full lifts it; a clean probe result recorded for that codex version, model
    and system does. Other systems keep the earlier rule. Cannot observe: a real Windows machine (the
    system is the runner's `platform`, which defaults to the one agentgraph runs on)."""
    from agentgraph.runners import cli_specs
    from agentgraph.runners.handoff import ImplementerHandoff

    every = Limits(allow_full=True, allow_unprobed=True)

    def load(runner, name: str):
        Orchestrator([Node("worker", runner, "")], str(tmp_path / f"{name}.db"), every).close()

    def codex(platform: str, model: str = "gpt-6.2-sol"):
        return HeadlessRunner(
            "codex-cli", model, permission=permission, exe=["codex"], cli_version="0.175.0", platform=platform
        )

    for i, runner in enumerate((codex("win32"), ImplementerHandoff(codex("win32"), "c"))):
        with pytest.raises(ValueError) as e:
            load(runner, f"win{i}")
        assert "Windows" in str(e.value) and "clean" in str(e.value) and "every level" in str(e.value)
    load(codex("linux"), "linux")  # elsewhere the earlier rule stands: --allow-unprobed runs it

    clean = ("codex-cli", "0.175.0", "gpt-6.2-sol", "win32")
    monkeypatch.setattr(cli_specs, "CLEAN_PROBES", frozenset({clean}))
    load(codex("win32"), "lifted")  # a recorded clean result for exactly this codex lifts it
    with pytest.raises(ValueError):
        load(codex("win32", "gpt-6.2-other"), "other-model")  # for that model only
