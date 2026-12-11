"""3.12 The mutant prover reports missing targets and surviving mutants, and exits non-zero for either."""

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("prove_tests", GRAPH / "scripts" / "prove_tests.py")
assert spec and spec.loader
prove_tests = importlib.util.module_from_spec(spec)
sys.modules["prove_tests"] = prove_tests  # dataclasses look their module up here
spec.loader.exec_module(prove_tests)
Mutant = prove_tests.Mutant


def test_missing_target_is_reported_separately():
    m = Mutant("gone", "tests/test_smoke.py", [("agentgraph/__init__.py", "no such text anywhere", "x")])
    code, (res,) = prove_tests.prove([m], GRAPH, jobs=1)
    assert code != 0 and res.status == "missing" and "0 times" in res.detail


def test_surviving_mutant_fails_the_run():
    # Changing a comment breaks nothing, so the smoke test still passes: the mutant survives.
    m = Mutant(
        "harmless",
        "tests/test_smoke.py",
        [("agentgraph/core/orchestrator.py", "# run states in which an in-flight action may still be applied", "# x")],
    )
    code, (res,) = prove_tests.prove([m], GRAPH, jobs=1)
    assert code != 0 and res.status == "survived"


def test_killed_mutant_passes():
    m = Mutant(
        "version", "tests/test_smoke.py", [("agentgraph/__init__.py", '__version__ = "0.2.0"', '__version__ = "x"')]
    )
    code, (res,) = prove_tests.prove([m], GRAPH, jobs=1)
    assert code == 0 and res.status == "killed"


def test_real_tree_is_never_modified():
    before = (GRAPH / "agentgraph" / "__init__.py").read_text()
    m = Mutant(
        "version", "tests/test_smoke.py", [("agentgraph/__init__.py", '__version__ = "0.2.0"', '__version__ = "x"')]
    )
    prove_tests.prove([m], GRAPH, jobs=1)
    assert (GRAPH / "agentgraph" / "__init__.py").read_text() == before


def test_every_test_file_has_a_mutant_or_a_reason():
    """Twice rule for `weak-test` (C9, C12): every test file must be shown failing on broken code."""
    tests = Path(__file__).resolve().parent
    files = {p.relative_to(tests.parent).as_posix() for p in tests.rglob("test_*.py")}
    covered = {m.test.split("::")[0] for m in prove_tests.MUTANTS}
    missing = sorted(files - covered - set(prove_tests.EXEMPT))
    assert not missing, f"add a named mutant in scripts/prove_tests.py (or an EXEMPT reason) for: {missing}"
    assert all(reason.strip() for reason in prove_tests.EXEMPT.values())
    assert not set(prove_tests.EXEMPT) & covered, "a file with a mutant should not also be exempt"


def test_every_mutant_target_occurs_exactly_once():
    """C33 (twice: Phase 1's never-dead-letter, then verifier-checks-out-head-not-the-sha): an edit that
    moves code orphans a mutant's anchor, and only the slow mutant run noticed. This checks every
    anchor in memory, in the ordinary suite, for every platform's mutants."""
    problems = []
    for m in prove_tests.MUTANTS:
        texts: dict[str, str] = {}
        for rel, target, repl in m.edits:
            if rel not in texts:
                path = GRAPH / rel
                if not path.exists():
                    problems.append(f"{m.name}: {rel} does not exist")
                    break
                texts[rel] = path.read_text(encoding="utf-8")
            n = texts[rel].count(target)
            if n != 1:
                problems.append(f"{m.name}: target occurs {n} times in {rel}: {target[:60]!r}")
                break
            texts[rel] = texts[rel].replace(target, repl)
    assert not problems, "\n".join(problems)


def test_the_windows_leg_proves_its_own_mutants_and_linux_every_other():
    """C54: all mutants on Windows ran past CI's 20-minute limit. Windows runs the win32 ones; Linux runs
    the rest; together they cover every mutant."""
    import pytest

    MUTANTS, choose = prove_tests.MUTANTS, prove_tests.choose
    win, linux = choose(MUTANTS, "win32", platform_only=True), choose(MUTANTS, "posix")
    assert win and all(m.platform == "win32" for m in win)
    assert {m.name for m in win} | {m.name for m in linux} == {m.name for m in MUTANTS}
    assert len(choose(MUTANTS, "win32")) > len(win)  # without the flag, the portable ones run too
    with pytest.raises(SystemExit):
        choose(MUTANTS, "posix", only=["no-such-mutant"])  # a selection that matches nothing is an error
    # round 5's empty platform selection: a name that runs only on another platform selected nothing, and the
    # baseline then ran the whole suite; it is an error that says where the mutant runs
    win_only = next(m.name for m in MUTANTS if m.platform == "win32")
    with pytest.raises(SystemExit, match="win32"):
        choose(MUTANTS, "posix", only=[win_only])


def test_every_mutant_runs_on_one_snapshot_taken_at_the_start(tmp_path, monkeypatch):
    """C58: each mutant copied the live tree, so edits made while check-all ran leaked into its mutants
    (three anchors went missing). The tree is copied once, before the baseline, and every run copies that."""
    src = tmp_path / "graph"
    src.mkdir()
    (src / "a.py").write_text("one")
    seen: list[tuple[str, str]] = []

    def base(s, ms):
        seen.append(("baseline", (s / "a.py").read_text()))
        return prove_tests.Result("baseline", "ok")

    def one(s, m, examples=None):
        (src / "a.py").write_text("edited")  # someone edits the tree mid-run
        seen.append((m.name, (s / "a.py").read_text()))
        return prove_tests.Result(m.name, "killed")

    monkeypatch.setattr(prove_tests, "baseline", base)
    monkeypatch.setattr(prove_tests, "run_mutant", one)
    code, _ = prove_tests.prove([Mutant("x", "t"), Mutant("y", "t")], src, jobs=1)
    assert code == 0
    assert seen == [("baseline", "one"), ("x", "one"), ("y", "one")]


# C60: four Windows-only reds in a row on code checked on Linux. A test of behaviour that differs on Windows
# (its ACLs, junctions, process launch) is proven failing on the Windows leg by a win32 mutant, or says here
# why not. Reviewed reasons, by test:
WINDOWS_REVIEWED = {
    "tests/runners/test_codex_probe.py::test_the_acl_check_fails_on_output_it_cannot_read": (
        "it reads saved ACL text, portable: its mutants (the-acl-check-passes-on-no-output and "
        "the-acl-check-passes-on-an-acl-it-cannot-parse) run on Linux"
    ),
    "tests/runners/test_codex_probe.py::test_a_windows_decoy_home_must_grant_only_its_owner_system_and_administrators": (
        "it reads saved ACL text, portable: its mutants run on Linux; the real icacls is proven on the Windows leg "
        "by codex-probe-keeps-the-homes-inherited-access"
    ),
    "tests/runners/test_codex_probe.py::test_cleanup_removes_only_what_it_made_and_follows_no_link": (
        "the same cleanup code as test_cleanup_never_enters_a_junction, proven on Windows by "
        "codex-probe-cleanup-enters-a-real-junction"
    ),
    "tests/runners/test_handoff.py::test_the_handoff_refuses_a_git_symlink": "skips on win32 (declared)",
    "tests/runners/test_job.py::test_a_linux_orphan_leader_is_stopped_before_its_group_is_killed": "skips on win32",
    "tests/runners/test_job.py::test_metrics_are_capped_redacted_and_read_only_from_a_regular_file": "skips on win32",
    "tests/runners/test_procs.py::test_the_group_is_signalled_only_while_its_leader_is_unreaped": "skips on win32",
    "tests/test_prove_tests.py::test_every_windows_only_test_is_proven_on_the_windows_leg": "this guard; it names the marks",
    "tests/test_prove_tests.py::test_the_windows_leg_proves_its_own_mutants_and_linux_every_other": (
        "tests the mutant selection, no Windows behaviour"
    ),
}
WINDOWS_MARKS = re.compile(
    r'[!=]= "win32"|os\.name [!=]= "nt"|_winapi|icacls|mklink|(?<![\w.])_junction\(|(?<![\w.])_link\('
)


def windows_tests(root: Path = GRAPH) -> set[str]:
    """Every test function whose body takes a Windows-only path or makes a Windows-only object."""
    out = set()
    for f in sorted((root / "tests").rglob("test_*.py")):
        text = f.read_text(encoding="utf-8")
        tests = [fn for fn in ast.parse(text).body if isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_")]
        for fn in tests:
            if WINDOWS_MARKS.search(ast.get_source_segment(text, fn) or ""):
                out.add(f"{f.relative_to(root).as_posix()}::{fn.name}")
    return out


def test_every_windows_only_test_is_proven_on_the_windows_leg():
    proven = {m.test for m in prove_tests.MUTANTS if m.platform == "win32"}
    found = windows_tests()
    unproven = sorted(found - proven - set(WINDOWS_REVIEWED))
    assert not unproven, f"tests of Windows-only behaviour with no win32 mutant and no reviewed reason: {unproven}"
    assert not set(WINDOWS_REVIEWED) - found, "a reviewed reason for a test that is gone or no longer Windows-only"
    # The detector itself, on the test that went red on Windows (C60) and on a test that is not Windows-only.
    assert "tests/runners/test_codex_probe.py::test_the_windows_root_is_not_owner_only" in found
    assert "tests/test_notify.py::test_a_new_question_publishes_once_with_the_console_link" not in found


def test_ci_writes_test_durations_and_the_time_per_mutant_to_the_job_summary(tmp_path, monkeypatch):
    """The owner wants speed measured (the Windows graph job on PR 2 took 18.2 of its 20 minutes): each
    mutant's seconds and the slowest tests go to the job summary, where they can be read without the log.
    Cannot observe: GitHub rendering the summary."""
    spec = importlib.util.spec_from_file_location("prove_tests_summary", GRAPH / "scripts" / "prove_tests.py")
    assert spec and spec.loader
    pt = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "prove_tests_summary", pt)  # its dataclasses look themselves up there
    spec.loader.exec_module(pt)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert pt.main(["--only", "edges-not-checked"]) == 0
    text = summary.read_text(encoding="utf-8")
    assert "edges-not-checked" in text and re.search(r"\d+\.\d s", text), text
    check = (GRAPH / "scripts" / "check.sh").read_text(encoding="utf-8")
    assert "--durations=" in check and "GITHUB_STEP_SUMMARY" in check


def test_a_change_is_proven_on_every_mutant_of_the_files_it_touches():
    """C76, CI run 48519835156 on d29ae32: a renewal deadline added in a batch hid two older lease mutants,
    and only the batch's new mutants had been run before the push. `--changed BASE` picks every mutant that
    edits a changed file or whose test is in one."""
    pt = prove_tests
    a = pt.Mutant("a", "tests/core/test_x.py::t", [("agentgraph/core/x.py", "x", "y")])
    b = pt.Mutant("b", "tests/core/test_y.py::t", [("agentgraph/core/y.py", "x", "y")])
    assert pt.touching([a, b], {"agentgraph/core/x.py"}) == ["a"]
    assert pt.touching([a, b], {"tests/core/test_y.py"}) == ["b"]
    assert pt.touching([a, b], {"README.md"}) == []


def test_mutants_run_longest_first_by_the_times_the_cache_recorded(tmp_path, monkeypatch):
    """Steering's speed item 1: mutants ran in list order, so the slowest (130 s on Linux CI) could start
    last and set the step's wall time. With a cache, each mutant's last time is kept per platform and the
    longest run first; a mutant with no time yet goes first, as it may be the slowest. With no cache the
    list order is kept."""
    src = tmp_path / "graph"
    src.mkdir()
    (src / "a.py").write_text("one")
    cache = tmp_path / "cache"
    cache.mkdir()
    times = cache / f"times-{sys.platform}.json"
    times.write_text(json.dumps({"quick": 1.0, "slow": 90.0, "gone": 7.0}))
    took = {"quick": 2.0, "slow": 80.0, "new": 5.0}
    order: list[str] = []

    def one(s, m, examples=None):
        order.append(m.name)
        return prove_tests.Result(m.name, "killed", seconds=took[m.name])

    monkeypatch.setattr(prove_tests, "baseline", lambda s, ms: prove_tests.Result("baseline", "ok"))
    monkeypatch.setattr(prove_tests, "run_mutant", one)
    mutants = [Mutant("quick", "t"), Mutant("slow", "t"), Mutant("new", "t")]
    prove_tests.prove(mutants, src, jobs=1, cache=cache)
    assert order == ["new", "slow", "quick"]
    assert json.loads(times.read_text()) == {**took, "gone": 7.0}
    order.clear()
    prove_tests.prove(mutants, src, jobs=1)
    assert order == ["quick", "slow", "new"]


def test_each_mutant_run_keeps_its_own_hypothesis_examples(tmp_path, monkeypatch):
    """Steering's speed item 2: the mailbox machine searched afresh for each `mbx-*` mutant's failure on
    every run. With a cache each mutant's test run gets its own example database, so the failure Hypothesis
    found last time is replayed first; the machine still runs, and a cold cache searches as before. One
    database per mutant, as Hypothesis drops a saved example that no longer fails, which another mutant's
    would not."""
    src = tmp_path / "graph"
    src.mkdir()
    (src / "a.py").write_text("x = 1")
    seen: list[str | None] = []

    def run(cmd, cwd, env, **kw):
        seen.append(env.get("AGENTGRAPH_EXAMPLE_DB"))
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(prove_tests.subprocess, "run", run)
    m = Mutant("mbx-x", "t", [("a.py", "x = 1", "x = 2")])
    prove_tests.run_mutant(src, m, tmp_path / "examples")
    prove_tests.run_mutant(src, m)
    assert seen == [str(tmp_path / "examples" / "mbx-x"), None]


def test_the_mailbox_machine_uses_the_example_database_it_is_given(tmp_path):
    """The other half of speed item 2: the machine's settings take the database the mutant run names."""
    code = (
        "from tests.core import test_mailbox_invariants as t; "
        "print(getattr(t.TestMailboxInvariants.settings.database, 'path', None))"
    )
    env = {**os.environ, "AGENTGRAPH_EXAMPLE_DB": str(tmp_path / "db")}
    out = subprocess.run([sys.executable, "-c", code], cwd=GRAPH, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-800:]
    assert Path(out.stdout.strip()) == tmp_path / "db", out.stdout
