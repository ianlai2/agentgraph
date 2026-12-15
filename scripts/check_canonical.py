"""The committed copy of agentic-starter's checklist is that repository's file at the pinned commit (live).

Checklist item 26: the judges' tests compare the PR template with a committed copy of agentic-starter's
`scripts/governance.py` at the pinned commit, offline, pinned by its git blob id. This check of its own, the
`canonical` job of ci.yml, fetches the file at that commit and fails unless its blob id, and the committed
copy's, are the pinned one. It is the only check that reads the network for the checklist.

It checks the proof checker the same way: `scripts/check_proofs.py` and `docs/proof-verification-spec.md` are
agentic-starter's files at PROOF_SHA, word for word, the committed copies and the fetched files both the pinned
blobs (the template's spec and checker; a copy taken without reading the template was the mistake seen twice,
proof-verification notes, [unverified-template]).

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
PROOF_SHA = "1775275f8baf7cae6509ff533899c13bd2f4f280"  # agentic-starter's branch proof-verification
PROOF_COPIES = {  # path, in both repositories -> its blob id at PROOF_SHA
    "scripts/check_proofs.py": "5d5479c11a11745369fa54d3d69d927064388ea0",
    "docs/proof-verification-spec.md": "2096cbcf5bd688cbfca7cd02782673047ad9e969",
}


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


def copy_problems(live: dict[str, bytes], copies: dict[str, bytes]) -> list[str]:
    """The proof checker's copies: each committed copy and each fetched file must be its pinned blob."""
    out = []
    for path, blob in PROOF_COPIES.items():
        if path not in copies or blob_id(copies[path]) != blob:
            out.append(f"the committed {path} is not the pinned blob {blob[:12]}")
        if path not in live or blob_id(live[path]) != blob:
            out.append(f"agentic-starter's {path} at {PROOF_SHA[:12]} is not the pinned blob {blob[:12]}")
    return out


def main() -> int:
    try:
        with urllib.request.urlopen(URL, timeout=30) as r:
            live = r.read()
        fetched = {}
        for path in PROOF_COPIES:
            with urllib.request.urlopen(f"https://raw.githubusercontent.com/ianlai2/agentic-starter/{PROOF_SHA}/{path}", timeout=30) as r:
                fetched[path] = r.read()
    except OSError as e:
        print(f"canonical: cannot fetch the pinned file ({type(e).__name__})", file=sys.stderr)
        return 1
    found = problems(live, COPY.read_bytes()) + copy_problems(fetched, {p: (ROOT / p).read_bytes() for p in PROOF_COPIES})
    for p in found:
        print(f"canonical: {p}", file=sys.stderr)
    print("canonical: ok" if not found else "canonical: the copy is not the pinned file", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
