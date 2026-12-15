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
from inventory import discovered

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
        assert f"def {name.partition('[')[0]}(" in (ROOT / path).read_text(encoding="utf-8"), m.name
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
    copied in. A link in the index (planted with update-index, so the test needs no right to make links) is
    left out of the copy, never followed (the runner stack tracks its generated skill links); a file the index
    calls regular that is a link on disk stops the harness. Nothing outside is copied either way."""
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
    pj._copy(dest, repo)
    assert not (dest / "leak.txt").exists() and not (dest / "leak.txt").is_symlink()
    assert pj.prove(_m("return 2"), repo) == "killed"  # the control: the harness runs with the link left out
    regular = subprocess.run([*git, "hash-object", "-w", "--stdin"], input="x\n", capture_output=True, text=True, encoding="utf-8", check=True)
    subprocess.run([*git, "update-index", "--add", "--cacheinfo", f"100644,{regular.stdout.strip()},leak.txt"], check=True)
    if (repo / "leak.txt").is_symlink():  # the index says regular, the disk has a link
        again = tmp_path / "again"
        again.mkdir()
        with pytest.raises(pj.CopyError, match="leak.txt is not a regular"):
            pj._copy(again, repo)
        assert not (again / "leak.txt").exists()


def _folder_link(target: Path, link: Path) -> None:
    """A folder that leads elsewhere: a junction on Windows (which needs no right to make), a link elsewhere."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_a_file_under_a_folder_that_leads_outside_is_never_copied(repo, tmp_path):
    """The other vendor's third read of PR 11, row 3: the copy checked only a file's last part, so a tracked file
    under a folder replaced by a link (a junction on Windows) was read from outside the repository. Each file is
    resolved and must lie in the resolved repository; this runs on Linux and on Windows."""
    git = ["git", "-C", str(repo)]
    (repo / "sub").mkdir()
    (repo / "sub" / "f.txt").write_text("the repository's\n", encoding="utf-8", newline="\n")
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "sub"], check=True)
    dest = tmp_path.parent / f"{tmp_path.name}-copy"
    dest.mkdir()
    pj._copy(dest, repo)  # the control: the folder as it is in the repository is copied
    assert (dest / "sub" / "f.txt").read_text(encoding="utf-8") == "the repository's\n"
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    (outside / "f.txt").write_text("not the repository's\n", encoding="utf-8", newline="\n")
    (repo / "sub" / "f.txt").unlink()
    (repo / "sub").rmdir()
    _folder_link(outside, repo / "sub")
    dest = tmp_path.parent / f"{tmp_path.name}-copy2"
    dest.mkdir()
    with pytest.raises(pj.CopyError, match="sub/f.txt does not resolve"):
        pj._copy(dest, repo)
    assert not (dest / "sub" / "f.txt").exists()


def test_only_a_regular_tracked_file_is_copied(repo, tmp_path):
    """Class C of the third read (a protected set kept as a list misses a member): the copy refused the modes
    it knew to be links. It now copies only the modes of a regular file (100644, 100755); a submodule, or any
    other mode, stops it."""
    git = ["git", "-C", str(repo)]
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8", check=True)
    subprocess.run([*git, "update-index", "--add", "--cacheinfo", f"160000,{head.stdout.strip()},vendored"], check=True)
    dest = tmp_path.parent / f"{tmp_path.name}-copy"
    dest.mkdir()
    with pytest.raises(pj.CopyError, match="vendored is not a regular"):
        pj._copy(dest, repo)


def test_a_mutant_never_edits_its_targets_own_test_file(repo):
    """The third read, row 5: a mutant could edit the test it is judged by, so a "kill" could be the test
    changed, not the code caught. The harness compares the target's file before and after the edits."""
    own = pj.Mutant("t", "test_m.py::test_value", [("test_m.py", "def test_value():\n    assert m.f() == 1", "def test_value():\n    assert m.f() == 2")])
    assert pj.prove(own, repo) == "it edits its target's own test file (test_m.py)"
    assert pj.prove(_m("return 2"), repo) == "killed"  # the control: an edit of the code it judges counts


def test_no_judge_mutant_edits_its_target_and_each_that_edits_a_test_says_what_it_proves():
    """Row 5, over the real list: no mutant edits its target's file; one that edits another test file changes
    that test's input to its target (the meta-test reads it), and says so in `proves`; no other mutant does."""
    edits_a_test = []
    for m in discovered(pj.MUTANTS, "the judge mutants"):
        files = {f for f, _, _ in m.edits}
        assert m.target.partition("::")[0] not in files, m.name
        assert bool(m.proves) == any(Path(f).name.startswith("test_") for f in files), m.name
        edits_a_test += [m.name] if m.proves else []
    assert edits_a_test, "the control: the class has a member, so the rule is tried"


def test_the_target_runs_with_a_named_minimum_of_the_environment(repo, monkeypatch):
    """Checklist item 23: the harness ran the target with the whole inherited environment, a token included. It
    now passes only the variables it names (what Python, git and a temp folder need on either system), with an
    empty home of its own and no system git configuration (the adversarial self-read: HOME passed the user's git
    configuration, a credential helper's included)."""
    monkeypatch.setenv("GITHUB_TOKEN", "planted")
    monkeypatch.setenv("PJ_PLANTED", "planted")
    home = Path(os.environ.get("HOME") or os.environ.get("USERPROFILE") or ".")
    (repo / "test_env.py").write_text(
        "import os\n\n\ndef test_env():\n    assert 'GITHUB_TOKEN' not in os.environ\n    assert 'PJ_PLANTED' not in os.environ\n"
        "    assert 'PATH' in os.environ\n"
        "    from pathlib import Path\n"
        f"    assert Path.home() != Path({str(home)!r}) and list(Path.home().iterdir()) == []\n"
        "    assert os.environ['GIT_CONFIG_NOSYSTEM'] == '1'\n",
        encoding="utf-8",
        newline="\n",
    )
    rc, found = pj._run(repo, "test_env.py::test_env")
    assert (rc, found) == (0, [("passed", "")])
    assert set(pj.KEPT_ENV) >= {"PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR"}
    assert not set(pj.KEPT_ENV) & {"HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"}


def test_the_exception_type_is_read_from_pytests_own_crash_line(tmp_path):
    """The adversarial self-read of PR 11, finding 15, reproduced on real pytest output: the type is read from
    the last line of each failure, which is pytest's own `path:line: Type`, so a message that holds such a line
    does not forge it; a type the reader cannot name (an exception group) is not a counted one; and each case
    of a parametrized target is read, so one case that fails by a NameError refuses the kill whatever the others."""
    (tmp_path / "test_f.py").write_text(
        "import pytest\n"
        "def test_msg(): raise ValueError('x\\nfoo.py:1: AssertionError')\n"
        "def test_group(): raise ExceptionGroup('g', [AssertionError('a')])\n"
        "@pytest.mark.parametrize('n', [1, 2])\n"
        "def test_cases(n): assert n == 1 if n == 1 else undefined_name\n",
        encoding="utf-8",
    )
    rc, found = pj._run(tmp_path, "test_f.py")
    assert rc == 1
    assert ("failure", "ValueError") in found and ("failure", "AssertionError") not in found
    assert ("passed", "") in found and ("failure", "NameError") in found
    assert not {t for _, t in found} & pj.COUNTED - {""}, found


def test_the_copys_git_never_names_where_it_was_copied_from(repo, tmp_path):
    """The adversarial self-read of PR 11, finding 14: the copy's git was filled by fetching from the
    repository's path, and FETCH_HEAD and the fetched refs' logs kept that path, which the target could read and
    print. Nothing under the copy's .git names it."""
    dest = tmp_path.parent / f"{tmp_path.name}-copy"
    dest.mkdir()
    pj._copy(dest, repo)
    assert subprocess.run(["git", "-C", str(dest), "rev-parse", "HEAD"], capture_output=True, check=True).stdout  # the control
    # in either separator form and either case (git on Windows may write the path it was given with `/`)
    where = {f(str(p)).encode() for p in (repo, repo.resolve()) for f in (str, lambda x: x.replace("\\", "/"))}
    where |= {w.lower() for w in where}
    files = discovered([p for p in (dest / ".git").rglob("*") if p.is_file()], "the copy's git files")
    named = [p for p in files if any(w in p.read_bytes() or w in p.read_bytes().lower() for w in where)]
    assert named == [], [p.relative_to(dest).as_posix() for p in named]
