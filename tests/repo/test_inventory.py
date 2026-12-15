"""Class B (the twice rule): every repo test over a discovered list uses `inventory.discovered`, which fails on
an empty list. What this cannot observe: a list discovered by a call it does not know as a listing (inventory's
LISTINGS and GIT_LISTINGS name them)."""

from __future__ import annotations

import ast

import pytest
from conftest import ROOT
from inventory import discovered, unguarded

LEAKY = '''
def test_every_file():
    for f in ROOT.rglob("*.md"):
        assert f
    files = subprocess.run(["git", "ls-files", "openspec"], capture_output=True, text=True, encoding="utf-8").stdout.split()
    assert all(files)
'''
GUARDED = '''
def test_every_file():
    for f in discovered(ROOT.rglob("*.md"), "markdown files"):
        assert f
    files = discovered(subprocess.run(["git", "ls-files", "-z"], capture_output=True).stdout.split(b"\\0"), "files")
'''


def test_an_empty_discovered_list_fails():
    assert discovered(iter([1]), "one") == [1]
    with pytest.raises(AssertionError, match="observe nothing"):
        discovered(iter([]), "nothing")


def test_the_finder_sees_a_listing_outside_the_helper():
    """The meta-test's control: both kinds of listing are found outside the helper, and neither inside it."""
    assert unguarded(LEAKY) == [3, 5]
    assert unguarded(GUARDED) == []


def test_the_finder_sees_each_listing_the_adversarial_read_found_unseen():
    """The adversarial self-read of PR 11: iglob, Path.walk, a git listing in one shell string or through a
    helper, `git diff --name-only`, and a fallback after the listing inside the helper were each unseen."""
    for source in ("import glob\nx = glob.iglob('*')\n", "x = ROOT.walk()\n", "subprocess.run('git ls-files x', shell=True)\n",
                   "_git(ROOT, 'ls-files')\n", "subprocess.run(['git', 'diff', '--name-only', 'a', 'b'])\n",
                   "x = discovered(os.listdir(d) or ['x'], 'w')\n"):
        assert unguarded(source), source
    assert unguarded("import ast\nx = ast.walk(t)\n") == []  # the control: a syntax tree is no listing
    assert unguarded("x = discovered(subprocess.run(['git', 'ls-files']).stdout.split(), 'w')\n") == []


def test_every_test_over_a_discovered_list_uses_the_helper():
    files = discovered((ROOT / "tests" / "repo").glob("*.py"), "the repo tests' files")
    found = {f.name: lines for f in files if (lines := unguarded(f.read_text(encoding="utf-8")))}
    assert not found, f"a discovered list not checked for being empty (file: lines): {found}"


def test_every_child_but_git_is_read_with_an_error_policy():
    """The code-page class, seen twice (the second read's sweep named UTF-8 on every text-mode read; then
    tests/repo/test_empty_input.py read a script's output as strict UTF-8 and the Windows leg's child wrote an
    em dash in its code page). A child whose output is read as text, other than git, names `errors=`. Read from
    the code of scripts/ and tests/repo; git is a call whose argument list starts with "git" or a list named in
    the same file that does. What it cannot observe: a command list built some other way counts as not git."""
    files = discovered([*(ROOT / "scripts").glob("*.py"), *(ROOT / "tests" / "repo").glob("*.py")], "the judges' code")
    bare = []
    for f in files:
        tree = ast.parse(f.read_text(encoding="utf-8"))

        def starts_with_git(node: ast.AST | None) -> bool:
            if not (isinstance(node, ast.List) and node.elts):
                return False
            first = node.elts[0]
            first = first.value if isinstance(first, ast.Starred) else first
            return (isinstance(first, ast.Constant) and first.value == "git") or (
                isinstance(first, ast.Name) and first.id in gits
            )

        gits: set[str] = set()
        for _ in range(2):  # a list built on another list of git's
            gits |= {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) and starts_with_git(n.value)
                     for t in n.targets if isinstance(t, ast.Name)}
        for n in ast.walk(tree):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                    and n.func.value.id == "subprocess" and n.func.attr in ("run", "check_output", "Popen")):
                continue
            kw = {k.arg for k in n.keywords}
            arg = n.args[0] if n.args else None
            git = starts_with_git(arg) or (isinstance(arg, ast.Name) and arg.id in gits)
            if kw & {"text", "encoding", "universal_newlines"} and "errors" not in kw and not git:
                bare.append(f"{f.relative_to(ROOT).as_posix()}:{n.lineno}")
    assert bare == [], bare


def bare_bash(source: str) -> list[int]:
    """The lines of `source` that start a child whose program is the bare word "bash"."""
    lines = []
    for n in ast.walk(ast.parse(source)):
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "subprocess" and n.func.attr in ("run", "check_output", "check_call", "call", "Popen")):
            continue
        arg = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "args"), None)
        first = arg.elts[0] if isinstance(arg, (ast.List, ast.Tuple)) and arg.elts else arg
        if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value.split(" ", 1)[0] == "bash":
            lines.append(n.lineno)
    return lines


def test_no_judge_starts_bash_by_its_bare_name():
    """[windows-only], seen twice in tests/repo/test_ci_cost.py (proof-verification notes, P8): on Windows a bare
    "bash" finds System32's (WSL) before the Git bash CI's steps run, so a child started that way runs another
    shell or none (CI run 49500520486 on e1e365e, then CI run 49503420169 on 488cad5). The judges start the bash on
    PATH (`shutil.which("bash")`). Read from the code of scripts/ and tests/repo, with a control. What it cannot
    observe: a program name built at run time, or a child started through another module."""
    assert bare_bash('import subprocess\nsubprocess.run(["bash", "-c", "x"])\nsubprocess.run("bash x", shell=True)\n') == [2, 3]
    assert bare_bash('import shutil, subprocess\nsubprocess.run([shutil.which("bash") or "bash", "x"])\n') == []
    files = discovered([*(ROOT / "scripts").glob("*.py"), *(ROOT / "tests" / "repo").glob("*.py")], "the judges' code")
    found = [f"{f.relative_to(ROOT).as_posix()}:{n}" for f in files for n in bare_bash(f.read_text(encoding="utf-8"))]
    assert found == [], found
