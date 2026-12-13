"""One helper for every test over a discovered list (files found by a glob or by git, revisions in the history).

The other vendor's two reads of PR 11 found the same class twice: a test over a discovered list passed when the
list was empty (the report workflow's job inventory; then the change documents under openspec/). By the twice
rule there is one check at the highest layer: every such list goes through `discovered`, which fails on an empty
one, and tests/repo/test_inventory.py finds every discovery call in the repo tests and fails on one that does not.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
from typing import TypeVar

T = TypeVar("T")

# Calls that discover what a test then goes over: the file system's listings, and git's listings of files,
# commits and refs
# (the adversarial self-read of PR 11 found iglob, Path.walk, a git command in one string or through a helper,
# `git diff --name-only`, and a fallback after the listing, `discovered(listing or [...])`, each unseen)
LISTINGS = frozenset({"glob", "iglob", "rglob", "iterdir", "listdir", "scandir", "walk"})
GIT_LISTINGS = frozenset({"ls-files", "ls-tree", "log", "rev-list", "for-each-ref"})
NAME_LISTS = frozenset({"--name-only", "--name-status"})  # `git diff` lists files with either


def discovered(items: Iterable[T], what: str) -> list[T]:
    """The items, as a list; an empty one fails, so a test over it can never pass having observed nothing."""
    found = list(items)
    assert found, f"{what}: the list is empty, so a test over it would observe nothing"
    return found


def _is_listing(call: ast.Call) -> bool:
    name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
    if name == "walk":  # os.walk and Path.walk list files; ast.walk walks a syntax tree
        return getattr(getattr(call.func, "value", None), "id", "") != "ast"
    if name in LISTINGS:
        return True
    if name == "discovered":  # the helper itself, whose argument is the listing
        return False
    strings = [n.value for a in call.args for n in ast.walk(a) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    words = {w for s in strings for w in s.split()}  # a command in one string, for a shell, read word by word
    runs_git = name in ("run", "check_output", "Popen") or "git" in name.lower() or "git" in words
    return runs_git and bool(words & GIT_LISTINGS or ("diff" in words and words & NAME_LISTS))


def unguarded(source: str) -> list[int]:
    """The line of each discovery call in `source` that is not inside a call of `discovered`."""
    tree = ast.parse(source)
    parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _is_listing(node)):
            continue
        up, inside = parent.get(node), False
        while up is not None and not isinstance(up, (ast.stmt, ast.BoolOp, ast.IfExp)):  # no fallback in between
            if isinstance(up, ast.Call) and getattr(up.func, "id", getattr(up.func, "attr", "")) == "discovered":
                inside = True
                break
            up = parent.get(up)
        if not inside:
            out.append(node.lineno)
    return out
