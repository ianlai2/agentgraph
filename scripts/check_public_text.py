"""Public text: the repo is public, so what a PR adds, and its body, carry no local user path, no email address
and no reference to whose machine ran something.

Found: a home directory with a user name in it (Linux, macOS, Windows; a CI runner's and a test's placeholder names are fine), the root user's
home, an email address (but for a commit trailer's no-reply address, git's SSH address and the reserved example
domains; a version pin like `pkg@1.2.3` is no address), and the phrases that name the owner's machine. Write "a run on Windows", and an owner's decision
in your own words.

    python scripts/check_public_text.py --base BASE [--head HEAD] [body.md]   # the diff's added lines and a body
    (CI) python scripts/check_public_text.py --base BASE --head HEAD          # the body from PR_BODY

What it cannot observe: names of people or machines, an owner's words paraphrased or quoted without a marker,
binary files, commit messages, comments on the PR, and history before the PR's base.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

# user names that stand for nobody, as tests write them: a CI runner, and one-letter or generic placeholders
PLACEHOLDER = r"(?:runner|x|u|someone|example)"
PATTERNS = (
    ("a local user path", re.compile(rf"(?<![\w.])/home/(?!{PLACEHOLDER}/)[A-Za-z0-9._-]+/")),
    ("a local user path", re.compile(rf"(?<![\w.])/Users/(?!{PLACEHOLDER}/)[A-Za-z0-9._ -]+/")),
    ("a local user path", re.compile(rf"\b[A-Za-z]:\\+Users\\+(?!{PLACEHOLDER}\\)[^\\\s]+", re.I)),
    ("a local user path", re.compile(r"(?<![\w.])/r[o]ot/")),
    ("an email address", re.compile(r"\b[\w.+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}\b")),
    ("whose machine it was", re.compile(r"\b(my|your)\s+PC\b", re.I)),
    ("whose machine it was", re.compile(r"\bthe\s+user['’]s\s+PC\b", re.I)),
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


def added_lines(diff: str) -> list[tuple[str, int, str]]:
    """(path, line of the new file, text) for each line a unified diff adds. The other vendor's whole read of
    PR 11, row 6: a header is read only where one stands, after `diff --git` and before the first hunk, and a
    hunk's lines by its counts, so an added line that begins `++ ` (shown `+++ `) is an added line, never a
    header. A diff this does not read fails, rather than being passed over."""
    out: list[tuple[str, int, str]] = []
    path, line, old, new, header = "?", 0, 0, 0, False
    for n, raw in enumerate(diff.splitlines(), 1):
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
            path = raw[6:] if raw.startswith("+++ b/") else raw[4:]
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
        ["git", "diff", "--unified=0", "--no-color", "--no-ext-diff", base, head],
        cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout  # fmt: skip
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
    found = problems(body, "PR body")
    if base:
        found += check_diff(base, head)
    for p in found:
        print(f"public text: {p}", file=sys.stderr)
    print("public text: ok" if not found else f"public text: {len(found)} problem(s)", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
