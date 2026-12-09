"""A PR report may say "Ready to merge: yes" only beside a green full CI run of the PR's head (C46).

The report names the run on a line `Full CI: run <id> ...`. In CI (the `report` job) this script reads
the PR body from the event, then asks the GitHub API for that run and its jobs: it must be for the PR's
head commit, have concluded `success`, and include every full job, the Windows leg among them. A
report that says "ready" without such a run fails the check. Without a token (locally) it checks only
that the line is there.

    python scripts/check_report.py body.md            # offline: the line is there
    (CI) PR_BODY, HEAD_SHA, GITHUB_REPOSITORY, GITHUB_TOKEN set: the run is checked too
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

READY = re.compile(r"ready to merge:\**\s*yes", re.IGNORECASE)
RUN = re.compile(r"full CI:\**\s*run\s+(\d+)", re.IGNORECASE)
FULL_JOBS = frozenset({"graph (ubuntu-latest)", "graph (windows-latest)", "vendored", "docker", "openspec"})


def problems(body: str, run: dict | None = None, jobs: list[dict] | None = None, head: str | None = None) -> list[str]:
    """Why `body` may not say it is ready to merge; empty if it may (or doesn't say so)."""
    if not READY.search(body):
        return []
    m = RUN.search(body)
    if not m:
        return ["the report says 'Ready to merge: yes' without a 'Full CI: run <id>' line"]
    if run is None:
        return []
    out = []
    if head and run.get("head_sha") != head:
        out.append(f"full CI run {m.group(1)} is for {str(run.get('head_sha'))[:7]}, not the PR head {head[:7]}")
    if run.get("conclusion") != "success":
        out.append(f"full CI run {m.group(1)} concluded {run.get('conclusion')!r}, not 'success'")
    green = {j.get("name") for j in jobs or [] if j.get("conclusion") == "success"}
    if missing := sorted(FULL_JOBS - green):
        out.append(f"full CI run {m.group(1)} has no green {', '.join(missing)}")
    return out


def _get(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def main(argv: list[str]) -> int:
    body = Path(argv[1]).read_text(encoding="utf-8") if len(argv) > 1 else os.environ.get("PR_BODY", "")
    token, repo, head = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY"), os.environ.get("HEAD_SHA")
    found = problems(body)
    m = RUN.search(body)
    if not found and READY.search(body) and m and token and repo:
        api = f"https://api.github.com/repos/{repo}/actions/runs/{m.group(1)}"
        found = problems(body, _get(api, token), _get(api + "/jobs?per_page=100", token)["jobs"], head)
    for p in found:
        print(f"report: {p}", file=sys.stderr)
    print("report: ok" if not found else "report: not ready", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
