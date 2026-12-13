"""Item 35: the harness that decides whether a judge's mutant counts is itself under test. On a small repository
it counts a mutant only when the target passes unchanged and then fails by an assertion (or by an exception the
mutant names), and refuses a name error, a set-up error, a target that fails unchanged or does not run and pass
unchanged (a skip, an xfail), a survivor, an anchor that is not in its file exactly once, and a repository with a
tracked link."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import ROOT

_spec = importlib.util.spec_from_file_location("prove_judges", ROOT / "scripts" / "prove_judges.py")
assert _spec and _spec.loader
pj = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = pj  # its dataclass looks the module up there
_spec.loader.exec_module(pj)

CODE = "def f():\n    return 1\n"
TESTS = """import pytest
import m


@pytest.fixture
def ready():
    assert m.f() == 1


def test_value():
    assert m.f() == 1


def test_with_fixture(ready):
    pass


def test_wrong():
    assert m.f() == 2


def test_skips_unless_changed():
    if m.f() == 1:
        pytest.skip("unchanged")
    assert m.f() == 1


@pytest.mark.xfail(strict=False)
def test_expected_to_fail():
    assert m.f() == 2
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "m.py").write_text(CODE, encoding="utf-8", newline="\n")
    (tmp_path / "test_m.py").write_text(TESTS, encoding="utf-8", newline="\n")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "c"]):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)
    return tmp_path


def _m(edit: str, target: str = "test_m.py::test_value", expect: frozenset[str] = frozenset()):
    return pj.Mutant("t", target, [("m.py", "return 1", edit)], expect)


def test_a_mutant_counts_only_when_its_target_fails_by_an_assertion(repo):
    assert pj.prove(_m("return 2"), repo) == "killed"
    assert pj.prove(_m("return undefined_name"), repo) == "failed by NameError, not an assertion"
    assert pj.prove(_m("return 1 if True else 0"), repo) == "survived"


def test_a_named_exception_counts_only_for_the_mutant_that_names_it(repo):
    raising = "raise ValueError('x')"
    assert pj.prove(_m(raising, expect=frozenset({"ValueError"})), repo) == "killed"
    assert pj.prove(_m(raising), repo) == "failed by ValueError, not an assertion"


def test_a_set_up_error_or_a_target_failing_unchanged_never_counts(repo):
    assert pj.prove(_m("return 2", "test_m.py::test_with_fixture"), repo).startswith("not by a test's failure")
    assert pj.prove(_m("return 2", "test_m.py::test_wrong"), repo).startswith("the target does not pass unchanged")


def test_an_anchor_not_in_its_file_exactly_once_is_refused(repo):
    gone = pj.Mutant("t", "test_m.py::test_value", [("m.py", "return 3", "return 2")])
    assert pj.prove(gone, repo) == "its anchor is in m.py 0 times, not once"


def test_every_judge_mutant_names_a_target_that_exists_and_an_anchor_found_once():
    for m in pj.MUTANTS:
        path, _, name = m.target.partition("::")
        assert f"def {name}(" in (ROOT / path).read_text(encoding="utf-8"), m.name
        for file, old, _ in m.edits:
            assert (ROOT / file).read_text(encoding="utf-8").count(old) == 1, (m.name, file)


@pytest.mark.parametrize("target", ["test_m.py::test_skips_unless_changed", "test_m.py::test_expected_to_fail"])
def test_a_target_that_did_not_run_and_pass_unchanged_never_counts(repo, target):
    """The other vendor's second read of PR 11, row 6 (item 35): a target that skipped unchanged exited 0, and
    the mutant that made it run and fail counted as killed. The unchanged run must hold a passing case and no
    skipped or expected-to-fail one. The control: the same edit kills a target that passed unchanged."""
    assert pj.prove(_m("return 2"), repo) == "killed"
    assert pj.prove(_m("return 2", target), repo).startswith("the target did not run and pass unchanged")


def test_a_tracked_link_is_never_followed_or_copied(repo, tmp_path):
    """Row 7: a link tracked in the repository was followed by the copy and its target, outside the repository,
    copied in. A link in the index (planted with update-index, so the test needs no right to make links) or on
    disk stops the harness, and nothing outside is copied."""
    outside = tmp_path / "outside.txt"
    outside.write_text("not the repository's\n", encoding="utf-8", newline="\n")
    git = ["git", "-C", str(repo)]
    blob = subprocess.run([*git, "hash-object", "-w", "--stdin"], input=str(outside), capture_output=True, text=True, encoding="utf-8", check=True)
    subprocess.run([*git, "update-index", "--add", "--cacheinfo", f"120000,{blob.stdout.strip()},leak.txt"], check=True)
    try:
        os.symlink(outside, repo / "leak.txt")
    except OSError:  # no right to make a link here: the index entry alone is the case
        pass
    dest = tmp_path / "copy"
    dest.mkdir()
    with pytest.raises(pj.CopyError, match="leak.txt"):
        pj._copy(dest, repo)
    assert not (dest / "leak.txt").exists()
    assert pj.prove(_m("return 2"), repo).startswith("the repository was not copied: leak.txt")
