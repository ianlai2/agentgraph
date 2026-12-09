"""3.12 The mutant prover reports missing targets and surviving mutants, and exits non-zero for either."""

import importlib.util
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
