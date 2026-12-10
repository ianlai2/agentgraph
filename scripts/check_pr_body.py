"""The PR body answers every item of the merge checklist, and has a retro and the per-phase metrics.

The checklist is the template's (.github/pull_request_template.md): each line `- <item> | Answer: | Evidence:`.
The body must hold each item word for word, followed directly by ` | Answer: <pass|fail|inconclusive|n/a> |
Evidence: <text>` (an n/a's evidence is its reason). A missing item, one whose wording differs (words added
included), an answer not on the list or an empty evidence fails. So does a missing or empty `## Retro`, or a
per-phase metric with no value under `## Per-phase metrics`.

    python scripts/check_pr_body.py body.md      # locally
    (CI) python scripts/check_pr_body.py         # reads PR_BODY, in the report workflow

What it cannot observe: whether an answer is true; it reads the evidence as text and follows no link.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / ".github" / "pull_request_template.md"
ANSWERS = ("pass", "fail", "inconclusive", "n/a")
METRICS = ("Review comments", "CI failures by class", "Gate rejections", "Reverts", "Time and tokens per task")
SEP = " | Answer:"


def items(template: Path = TEMPLATE) -> list[str]:
    """The checklist items, in order, from the template."""
    lines = template.read_text(encoding="utf-8").splitlines()
    return [line[2 : line.index(SEP)] for line in lines if line.startswith("- ") and SEP in line]


def _section(body: str, title: str) -> str | None:
    m = re.search(rf"^##\s+{re.escape(title)}\s*$(.*?)(?=^##\s|\Z)", body, re.M | re.S)
    return None if m is None else re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)


def problems(body: str, template: Path = TEMPLATE) -> list[str]:
    out = []
    lines = [line.strip() for line in body.splitlines()]
    for n, item in enumerate(items(template), 1):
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
    return out


def main(argv: list[str]) -> int:
    body = Path(argv[1]).read_text(encoding="utf-8") if len(argv) > 1 else os.environ.get("PR_BODY", "")
    found = problems(body)
    for p in found:
        print(f"pr body: {p}", file=sys.stderr)
    print("pr body: ok" if not found else f"pr body: {len(found)} problem(s)", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
