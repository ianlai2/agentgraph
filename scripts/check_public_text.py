"""Public text: the repo is public, so what a PR adds, and its body, carry no local user path, no email address
and no reference to whose machine ran something.

Found: a home directory with a user name in it (Linux, macOS, Windows; a CI runner's and a test's placeholder names are fine), the root user's
home, an email address (but for a commit trailer's no-reply address, git's SSH address and the reserved example
domains; a version pin like `pkg@1.2.3` is no address), and the phrases that say whose machine ran something. Write "a run on Windows", and an owner's decision
in your own words.

    python scripts/check_public_text.py --base BASE [--head HEAD] [body.md]   # the diff's added lines and a body
    (CI) python scripts/check_public_text.py --base BASE --head HEAD          # the body from PR_BODY

What it cannot observe: names of people or machines, an owner's words paraphrased or quoted without a marker,
commit messages, comments on the PR, and history before the PR's base. The diff is read as text (a file git
takes for binary included) and with no renames (a moved file's lines are read as added).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

# user names that stand for nobody, as tests write them: a CI runner, and one-letter or generic placeholders
PLACEHOLDER = r"(?:runner|x|u|someone|example)"
MACHINE = r"(?:PC|laptop|machine|computer|desktop|workstation)"
PATTERNS = (  # a home folder named with or without a slash after it (the adversarial self-read: a slashless one)
    ("a local user path", re.compile(rf"(?<![\w.])/(?:var/)?home/(?!{PLACEHOLDER}\b)[A-Za-z0-9_-][A-Za-z0-9._-]*")),  # not a dot-folder
    ("a local user path", re.compile(rf"(?<![\w.])(?:/mnt/[A-Za-z])?/Users/(?!{PLACEHOLDER}\b)[A-Za-z0-9_-][A-Za-z0-9._-]*")),
    ("a local user path", re.compile(rf"\b[A-Za-z]:\\+Users\\+(?!{PLACEHOLDER}\\)[^\\\s]+", re.I)),
    ("a local user path", re.compile(r"(?<![\w.])/r[o]ot/")),
    ("a local user path", re.compile(rf"(?<![\w.~])~(?!{PLACEHOLDER}/)[A-Za-z][\w.-]*/")),  # a tilde path: a user's home by name
    ("an email address", re.compile(r"\b[\w.+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b")),
    ("whose machine it was", re.compile(rf"\b(my|your|his|her|their)\s+{MACHINE}\b", re.I)),
    ("whose machine it was", re.compile(rf"\b(the\s+)?(user|owner)['’]s\s+{MACHINE}\b", re.I)),
)
# a commit trailer's address, git's SSH address, and the domains reserved for examples (RFC 2606)
ALLOWED_MAIL = re.compile(
    r"^(noreply@anthropic\.com|git@github\.com|[\w.+-]+@(example\.(com|org|net)|[\w.-]+\.(invalid|test|example)))$", re.I
)


def problems(text: str, where: str) -> list[str]:
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for what, pat in PATTERNS:
            for m in pat.finditer(line):
                if what == "an email address" and ALLOWED_MAIL.match(m.group(0)):
                    continue
                out.append(f"{where}:{n}: {what} (write it out of public text)")
                break
    return out


_HUNK = re.compile(r"@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def git_path(shown: str) -> str:
    """A path as git shows it in a diff header, decoded. The other vendor's second read of PR 11, row 8: git
    quotes a name with a byte outside printable ASCII (or a quote, a backslash or a control character) as a
    C string, `"b/openspec/changes/\\303\\251/notes.md"`, and the quoted form was taken as the path, so a
    claim in that notes.md was never read. A quoted name is decoded exactly, or refused."""
    if not shown.startswith('"'):
        return shown
    if len(shown) < 2 or not shown.endswith('"'):
        raise ValueError(f"a quoted path that does not end: {shown[:80]!r}")
    body, out, i = shown[1:-1], bytearray(), 0
    while i < len(body):
        if body[i] != "\\":
            if body[i] == '"':
                raise ValueError(f"a quote inside a quoted path: {shown[:80]!r}")
            out += body[i].encode("utf-8")
            i += 1
        elif body[i + 1 : i + 2] in _ESCAPES:
            out.append(_ESCAPES[body[i + 1]])
            i += 2
        elif re.fullmatch(r"[0-3][0-7]{2}", body[i + 1 : i + 4]):
            out.append(int(body[i + 1 : i + 4], 8))
            i += 4
        else:
            raise ValueError(f"an escape this reader does not read in a quoted path: {shown[:80]!r}")
    return out.decode("utf-8")  # a name that is not UTF-8 raises (UnicodeDecodeError is a ValueError)


def added_lines(diff: str) -> list[tuple[str, int, str]]:
    """(path, line of the new file, text) for each line a unified diff adds. The other vendor's whole read of
    PR 11, row 6: a header is read only where one stands, after `diff --git` and before the first hunk, and a
    hunk's lines by its counts, so an added line that begins `++ ` (shown `+++ `) is an added line, never a
    header. A diff this does not read fails, rather than being passed over."""
    out: list[tuple[str, int, str]] = []
    path, line, old, new, header = "?", 0, 0, 0, False
    for n, raw in enumerate(diff.removesuffix("\n").split("\n") if diff else [], 1):  # git's lines end at \n only
        if old or new:  # inside a hunk: its lines, by count
            if raw.startswith("+") and new:
                out.append((path, line, raw[1:]))
                line, new = line + 1, new - 1
            elif raw.startswith("-") and old:
                old -= 1
            elif raw.startswith(" ") and old and new:
                line, old, new = line + 1, old - 1, new - 1
            elif not raw.startswith("\\"):  # "\ No newline at end of file" belongs to the line before it
                raise ValueError(f"diff line {n}: a hunk line this reader does not read: {raw[:80]!r}")
        elif raw.startswith("diff --git "):
            path, header = "?", True
        elif header and raw.startswith("+++ "):
            shown = git_path(raw[4:].removesuffix("\t"))  # row 8: a quoted name decoded, never kept quoted
            path = shown[2:] if shown.startswith("b/") else shown
        elif (m := _HUNK.match(raw)) and path != "?":  # a hunk of the file whose header was read
            old, line, new = int(m[1] or 1), int(m[2]), int(m[3] or 1)
            header = False
        elif not header and not raw.startswith("\\"):
            raise ValueError(f"diff line {n}: a line outside any file or hunk: {raw[:80]!r}")
    if old or new:
        raise ValueError("the diff ends inside a hunk")
    return out


def check_diff(base: str, head: str, cwd: Path | None = None) -> list[str]:
    """Problems in the lines the diff from `base` to `head` adds, by file and line of the new file."""
    diff = subprocess.run(
        ["git", "diff", "--text", "--no-renames", "--unified=0", "--no-color", "--no-ext-diff", base, head],
        cwd=cwd, check=True, capture_output=True,
    ).stdout.decode("utf-8", errors="replace")  # fmt: skip  # bytes: text mode would read a lone CR as a line end
    out = []
    for path, line, text in added_lines(diff):
        out += [p.replace("diff:1:", f"{path}:{line}:") for p in problems(text, "diff")]
    return out


def main(argv: list[str]) -> int:
    args = argv[1:]
    base = args[args.index("--base") + 1] if "--base" in args[:-1] else None
    head = args[args.index("--head") + 1] if "--head" in args[:-1] else "HEAD"
    flags = ("--base", "--head")
    rest = [a for i, a in enumerate(args) if a not in flags and (i == 0 or args[i - 1] not in flags)]
    body = Path(rest[0]).read_text(encoding="utf-8") if rest else os.environ.get("PR_BODY", "")
    if not body.strip():  # checklist item 16: an empty input is no pass (a workflow that lost the body)
        print("public text: no PR body to read", file=sys.stderr)
        return 1
    found = problems(body, "PR body")
    if base:
        found += check_diff(base, head)
    for p in found:
        print(f"public text: {p}", file=sys.stderr)
    print("public text: ok" if not found else f"public text: {len(found)} problem(s)", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
