"""Class B (the twice rule): every repo test over a discovered list uses `inventory.discovered`, which fails on
an empty list. What this cannot observe: a list discovered by a call it does not know as a listing (inventory's
LISTINGS and GIT_LISTINGS name them)."""

from __future__ import annotations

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
