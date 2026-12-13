"""The committed copy of agentic-starter's checklist is that repository's file at the pinned commit (live).

Checklist item 26: the judges' tests compare the PR template with a committed copy of agentic-starter's
`scripts/governance.py` at the pinned commit, offline, pinned by its git blob id. This check of its own, the
`canonical` job of ci.yml, fetches the file at that commit and fails unless its blob id, and the committed
copy's, are the pinned one. It is the only check that reads the network for the checklist.

    python3 scripts/check_canonical.py
"""

from __future__ import annotations

import ast
import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANONICAL_SHA = "8cbd90df365d48940f6facb5ca669b4d3dd2bc3b"  # agentic-starter, items 34 (reworded) and 35
CANONICAL_BLOB = "05afeae9d99bf05d500c8aafd16b0b824036ca48"  # its scripts/governance.py at that commit
COPY = ROOT / "tests" / "repo" / "fixtures" / "canonical" / "governance-8cbd90d.py"
URL = f"https://raw.githubusercontent.com/ianlai2/agentic-starter/{CANONICAL_SHA}/scripts/governance.py"


def blob_id(data: bytes) -> str:
    """The id git gives these bytes as a file."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def checklist(source: str) -> list[str]:
    """The items of PR_CHECKLIST in a governance.py source, in order."""
    node = next(
        n.value
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "PR_CHECKLIST" for t in n.targets)
    )
    text = max((c.value for c in ast.walk(node) if isinstance(c, ast.Constant) and isinstance(c.value, str)), key=len)
    return [line[2:] for line in text.splitlines() if line.startswith("- ")]


def problems(live: bytes, copy: bytes) -> list[str]:
    out = []
    if blob_id(copy) != CANONICAL_BLOB:
        out.append(f"the committed copy is blob {blob_id(copy)[:12]}, not the pinned {CANONICAL_BLOB[:12]}")
    if blob_id(live) != CANONICAL_BLOB:
        out.append(f"agentic-starter's file at {CANONICAL_SHA[:12]} is blob {blob_id(live)[:12]}, not the pinned {CANONICAL_BLOB[:12]}")
    return out


def main() -> int:
    try:
        with urllib.request.urlopen(URL, timeout=30) as r:
            live = r.read()
    except OSError as e:
        print(f"canonical: cannot fetch the pinned file ({type(e).__name__})", file=sys.stderr)
        return 1
    found = problems(live, COPY.read_bytes())
    for p in found:
        print(f"canonical: {p}", file=sys.stderr)
    print("canonical: ok" if not found else "canonical: the copy is not the pinned file", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
