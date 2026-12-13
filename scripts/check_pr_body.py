"""The PR body answers every item of the merge checklist, and has a retro and the per-phase metrics.

The checklist is the template's (.github/pull_request_template.md): each line `- <item> | Answer: | Evidence:`.
The body must hold each item word for word, followed directly by ` | Answer: <pass|fail|inconclusive|n/a> |
Evidence: <text>` (an n/a's evidence is its reason). A missing item, one whose wording differs (words added
included), an answer not on the list or an empty evidence fails. So does a missing or empty `## Retro`, or a
per-phase metric with no value under `## Per-phase metrics`.

    python scripts/check_pr_body.py body.md      # locally
    (CI) python scripts/check_pr_body.py --base BASE --head HEAD   # reads PR_BODY, in the report workflow

With --base and --head, a PR whose diff changes the banned-pattern log (docs/banned-patterns.md) also needs a
`## Gardener` section saying what it linted and cleaned up, and one that changes a script or workflow that
judges it (JUDGES) names each under `## Changes to what judges this PR` (F53); a diff that cannot be read fails.

What it cannot observe: whether an answer is true; it reads the evidence as text and follows no link.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / ".github" / "pull_request_template.md"
ANSWERS = ("pass", "fail", "inconclusive", "n/a")
METRICS = ("Review comments", "CI failures by class", "Gate rejections", "Reverts", "Time and tokens per task")
SEP = " | Answer:"
PINNED_ITEMS = 35  # items 1 to 35, agentic-starter's canonical copy at its pinned commit
LOG = "docs/banned-patterns.md"
# F53: what judges a PR. report.yml runs the default branch's copies (report-from-base), so a change here judges
# PRs only once it is on the default branch, never its own; a PR that changes one still names it here.
JUDGES = frozenset(
    {
        ".github/workflows/report.yml",
        "scripts/check_report.py",
        "scripts/check_pr_body.py",
        "scripts/check_public_text.py",
        "scripts/check_claims.py",
    }
)
JUDGES_HEADING = "Changes to what judges this PR"
# The repository is public: no body links the agent session page that wrote it (the owner had them removed)
SESSION_PAGE = re.compile(r"claude\.ai/code/session_", re.I)
# Nor does it name a machine's system and version: "a run on Windows", "run from outside the container"
_SYSTEM = r"\b(?:windows|win|macos|mac os x?|os x|ubuntu|debian|fedora|linux)\s*\d+(?:\.\d+)*\b"
MACHINE_SYSTEM = re.compile(rf"{_SYSTEM}(?:\W+\w+){{0,3}}?\W+machines?\b|\bmachines?\b(?:\W+\w+){{0,3}}?\W+{_SYSTEM}", re.I)


def items(template: Path = TEMPLATE) -> list[str]:
    """The checklist items, in order, from the template."""
    lines = template.read_text(encoding="utf-8").splitlines()
    return [line[2 : line.index(SEP)] for line in lines if line.startswith("- ") and SEP in line]


def _section(body: str, title: str) -> str | None:
    m = re.search(rf"^##\s+{re.escape(title)}\s*$(.*?)(?=^##\s|\Z)", body, re.M | re.S)
    return None if m is None else re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)


def problems(
    body: str, template: Path = TEMPLATE, log_changed: bool = False, judges_changed: list[str] | None = None
) -> list[str]:
    out = []
    body = re.sub(r"<!--.*?(?:-->|\Z)", "", body, flags=re.S)  # row 7: what no reader sees answers nothing
    lines = [line.strip() for line in body.splitlines()]
    checklist = items(template)
    if len(checklist) < PINNED_ITEMS:  # codex's whole-PR read of PR 5, row 3.6: no items read is no check
        out.append(
            f"the template's checklist was not read whole: {len(checklist)} items, fewer than the pinned"
            f" canonical copy's {PINNED_ITEMS}; nothing can pass against it"
        )
    for n, item in enumerate(checklist, 1):
        line = next((x for x in lines if x.startswith(f"- {item}{SEP}")), None)
        if line is None:
            head = item[:40]
            if any(x.startswith("- ") and head in x for x in lines):
                out.append(f"checklist item {n} is reworded (keep its wording, then `{SEP} ...`): {item}")
            else:
                out.append(f"checklist item {n} is missing (keep its wording): {item}")
            continue
        rest = line[len(f"- {item}") :]
        parts = {k.strip().lower(): v.strip() for k, _, v in (p.partition(":") for p in rest.split("|")) if k.strip()}
        if parts.get("answer", "").lower() not in ANSWERS:
            out.append(f"checklist item {n} is not answered with one of {', '.join(ANSWERS)}: {item}")
        elif not parts.get("evidence"):
            out.append(f"checklist item {n} has no evidence (a link, a test id, or for n/a the reason): {item}")
    retro = _section(body, "Retro")
    if retro is None or not retro.strip():
        out.append("the PR body needs a `## Retro` section with the retro in it")
    metrics = _section(body, "Per-phase metrics") or ""
    for metric in METRICS:
        if not re.search(rf"^[ \t]*[-*]?[ \t]*{re.escape(metric)}[ \t]*:[ \t]*\S", metrics, re.M):
            out.append(f"per-phase metric '{metric}' has no value under `## Per-phase metrics`")
    gardener = _section(body, "Gardener")
    if log_changed and (gardener is None or not gardener.strip()):
        out.append(f"the PR changes {LOG}, so its body needs a `## Gardener` section: what was linted and cleaned up")
    for n, line in enumerate(body.splitlines(), 1):
        if SESSION_PAGE.search(line):  # never repeat the address: the log of the check is public too
            out.append(f"line {n} holds the address of an agent session page; the repository is public: remove it")
        if MACHINE_SYSTEM.search(line):
            out.append(f"line {n} names a machine's system version; say where it ran without it (a run on Windows)")
    named = _section(body, JUDGES_HEADING) or ""
    for path in judges_changed or []:
        if f"`{path}`" not in named:
            out.append(f"the PR changes {path}, which judges it; name it as `{path}` under `## {JUDGES_HEADING}`")
    return out


def changed(base: str, head: str) -> list[str]:
    """The files the PR changes against its base; raises if git cannot say."""
    r = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...{head}"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return r.stdout.splitlines()


def main(argv: list[str]) -> int:
    args, base, head = argv[1:], None, None
    for flag in ("--base", "--head"):
        if flag in args:
            i = args.index(flag)
            value = args[i + 1] if i + 1 < len(args) else ""
            base, head = (value, head) if flag == "--base" else (base, value)
            del args[i : i + 2]
    body = Path(args[0]).read_text(encoding="utf-8") if args else os.environ.get("PR_BODY", "")
    try:
        files = changed(base or "", head or "") if base or head else []
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"pr body: cannot read what the PR changes ({type(e).__name__})", file=sys.stderr)
        return 1
    found = problems(body, log_changed=LOG in files, judges_changed=sorted(JUDGES & set(files)))
    for p in found:
        print(f"pr body: {p}", file=sys.stderr)
    print("pr body: ok" if not found else f"pr body: {len(found)} problem(s)", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
