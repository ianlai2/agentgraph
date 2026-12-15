"""check_proofs: the proof verdict, by script (docs/proof-verification-spec.md).

    python scripts/check_proofs.py [--root DIR] [--json]
        [--base REV] [--pr-body FILE] [--review-only]
        [--tlc-timeout S] [--checker-timeout S]
    python scripts/check_proofs.py --any-layout [--root DIR] [--json]

Runs every checker that has files (`lake build` in proofs/lean, `dafny verify` on
proofs/dafny, TLC on each proofs/tla spec with a .cfg and on each seeded bug), the
escape-hatch scan, and the two-way map between proofs/PROPERTIES.md and the files, then
prints one verdict: proved, failed or unreviewed. Exits 0 only on proved.

With --base, each property's statement fingerprint is compared with the base's; a changed
one needs `- Accepted: <id> <fingerprint>` under `## Spec review` in --pr-body, or the
verdict is unreviewed. --review-only does that comparison alone and runs no checker (the
PR-body workflow, which reruns on every edit of the body, runs it so).

--any-layout is for a repository without proofs/PROPERTIES.md (the global Stop hook,
global/hooks/proof-gate.sh, runs it there): every Lean project (a folder with a lakefile),
Dafny file and TLA+ spec with a .cfg found under the root is checked, and the Lean and Dafny
files are scanned for escape hatches. Nothing maps or reviews the properties, so it says
"checked", never proved, and it can't see a TLA+ property its .cfg leaves out, or an axiom
only `#print axioms` would show.

Tools: `lake` (elan), `dafny`, and `java` with tla2tools.jar named by TLA2TOOLS_JAR. A
tool that is needed and missing is a failure, never a pass.

Can't see: whether the code follows the model (the Follows tests do that), what a statement
means in English (the owner reads Reads beside it), a Lean axiom introduced in a way
`#print axioms` doesn't report, or a TLA+ behaviour outside the finite model the .cfg sets.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

PROVED, FAILED, UNREVIEWED = "proved", "failed", "unreviewed"
ID = re.compile(r"P-[a-z]+-[1-9][0-9]*")
ID_COMMENT = {
    "lean": re.compile(r"^\s*--\s*(P-[a-z]+-[1-9][0-9]*)\s*$"),
    "dafny": re.compile(r"^\s*//\s*(P-[a-z]+-[1-9][0-9]*)\s*$"),
    "tla": re.compile(r"^\s*\\\*\s*(P-[a-z]+-[1-9][0-9]*)\s*$"),
}
SUFFIX = {"lean": ".lean", "dafny": ".dfy", "tla": ".tla"}
STANDARD_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})
TLC_DONE = "Model checking completed. No error has been found."
TLC_LIMITS = (
    "OutOfMemoryError",
    "Java heap space",
    "too large",
    "exceeded",
    "Exceeded",
    "Progress was stopped",
    "Model checking was stopped",
)
BUG_HEADER = re.compile(r"^\\\*\s*bug for:\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*$")
BUG_NAME = re.compile(r"^([A-Za-z_][A-Za-z0-9]*)_([A-Za-z_][A-Za-z0-9]*)_([1-9][0-9]*)$")
ACCEPT = re.compile(r"^-\s*Accepted:\s*(.*)$", re.M)


@dataclasses.dataclass(frozen=True)
class Ran:
    """What a checker run gave: its exit code, its output (stdout and stderr together)
    and whether it was stopped at its time limit."""

    code: int
    output: str
    timed_out: bool = False


Runner = Callable[[list[str], Path, float], Ran]
Which = Callable[[str], str | None]


def run_process(cmd: list[str], cwd: Path, timeout: float) -> Ran:
    """Run `cmd` in `cwd`; at `timeout` seconds end it and everything it started."""
    kwargs: dict[str, Any] = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    else:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        **kwargs,
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
        return Ran(proc.returncode, out.decode("utf-8", "replace"))
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        out, _ = proc.communicate()
        return Ran(-1, out.decode("utf-8", "replace"), timed_out=True)


@dataclasses.dataclass
class Tools:
    """How checkers are found and run; tests replace both."""

    run: Runner = run_process
    which: Which = shutil.which
    tla2tools: str | None = dataclasses.field(
        default_factory=lambda: os.environ.get("TLA2TOOLS_JAR")
    )


@dataclasses.dataclass(frozen=True)
class Problem:
    rule: str  # "1".."5", "seeded", "missing tool"
    where: str
    what: str

    def line(self) -> str:
        return f"[rule {self.rule}] {self.where}: {self.what}"


@dataclasses.dataclass(frozen=True)
class Row:
    id: str
    reads: str
    file: str
    tool: str
    covers: str
    follows: str
    text: str  # the row as written, part of the id's fingerprint


@dataclasses.dataclass(frozen=True)
class Statement:
    id: str
    tool: str
    file: str  # relative to the root, posix
    name: str  # the declaration's name (a TLA+ operator, a Lean or Dafny declaration)
    full_name: str  # with its Lean namespace
    text: str  # the statement, comments stripped, whitespace collapsed
    line: int


# ---------------------------------------------------------------- stripping comments


def strip_lean(src: str) -> str:
    """Lean source with comments and string literals blanked (newlines kept, so line
    numbers stay)."""
    return _strip(src, line="--", open_="/-", close="-/", nested=True)


def strip_dafny(src: str) -> str:
    return _strip(src, line="//", open_="/*", close="*/", nested=True)


def strip_tla(src: str) -> str:
    return _strip(src, line="\\*", open_="(*", close="*)", nested=True)


def _strip(src: str, *, line: str, open_: str, close: str, nested: bool) -> str:
    out: list[str] = []
    i, n, depth = 0, len(src), 0
    while i < n:
        if depth:
            if nested and src.startswith(open_, i):
                depth += 1
                i += len(open_)
            elif src.startswith(close, i):
                depth -= 1
                i += len(close)
            else:
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
            continue
        if src.startswith(open_, i):
            depth = 1
            out.append(" " * len(open_))
            i += len(open_)
        elif src.startswith(line, i):
            end = src.find("\n", i)
            end = n if end < 0 else end
            out.append(" " * (end - i))
            i = end
        elif src[i] == '"':
            j = i + 1
            while j < n and src[j] != '"' and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            out.append('"' + " " * (min(j, n) - i - 1) + ('"' if j < n else ""))
            i = j + 1
        else:
            out.append(src[i])
            i += 1
    return "".join(out)


STRIP = {"lean": strip_lean, "dafny": strip_dafny, "tla": strip_tla}


def _squash(text: str) -> str:
    return " ".join(text.split())


# ---------------------------------------------------------------- PROPERTIES.md


def read_properties(root: Path) -> tuple[list[Row], list[Problem]]:
    path = root / "proofs" / "PROPERTIES.md"
    where = "proofs/PROPERTIES.md"
    if not path.is_file():
        return [], [Problem("4", where, "missing: every proof needs a row here")]
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return [], [Problem("4", where, f"can't be read: {e}")]
    rows: list[Row] = []
    problems: list[Problem] = []
    header_seen = False
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in raw.strip().strip("|").split("|")]
        if cells[:1] == ["Id"]:
            header_seen = True
            if cells != ["Id", "Reads", "File", "Tool", "Covers", "Follows"]:
                problems.append(
                    Problem(
                        "4",
                        f"{where}:{n}",
                        "the header must be | Id | Reads | File | Tool | Covers | Follows |",
                    )
                )
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        if len(cells) != 6:
            problems.append(Problem("4", f"{where}:{n}", f"a row needs 6 cells, has {len(cells)}"))
            continue
        id_, reads, file, tool, covers, follows = cells
        if not ID.fullmatch(id_):
            problems.append(Problem("4", f"{where}:{n}", f"{id_!r} is not an id P-<area>-<n>"))
            continue
        if tool not in SUFFIX:
            problems.append(
                Problem("4", f"{where}:{n}", f"{id_}: tool {tool!r} is not lean, dafny or tla")
            )
            continue
        if not reads or "\n" in reads:
            problems.append(Problem("4", f"{where}:{n}", f"{id_}: Reads is empty"))
        rows.append(
            Row(
                id_,
                reads,
                file.strip("`"),
                tool,
                covers.strip("`"),
                follows.strip("`"),
                _squash(raw),
            )
        )
    if not header_seen:
        problems.append(
            Problem(
                "4",
                where,
                "no table with the header | Id | Reads | File | Tool | Covers | Follows |",
            )
        )
    seen: dict[str, int] = {}
    for r in rows:
        seen[r.id] = seen.get(r.id, 0) + 1
    problems += [Problem("4", where, f"{i} has {k} rows") for i, k in seen.items() if k > 1]
    return rows, problems


# ---------------------------------------------------------------- finding statements


def proof_files(root: Path) -> dict[str, list[Path]]:
    proofs = root / "proofs"
    lean_dir = proofs / "lean" / "Proofs"
    tla_dir = proofs / "tla"
    return {
        "lean": sorted(lean_dir.rglob("*.lean")) if lean_dir.is_dir() else [],
        "dafny": sorted((proofs / "dafny").rglob("*.dfy")) if (proofs / "dafny").is_dir() else [],
        "tla": sorted(tla_dir.glob("*.tla")) if tla_dir.is_dir() else [],
    }


def bug_files(root: Path) -> list[Path]:
    bugs = root / "proofs" / "tla" / "bugs"
    return sorted(bugs.glob("*.tla")) if bugs.is_dir() else []


def _rel(root: Path, p: Path) -> str:
    return p.relative_to(root).as_posix()


LEAN_DECL = re.compile(
    r"^\s*(?:@\[[^\]]*\]\s*)?(?:(?:private|protected|noncomputable|nonrec)\s+)*"
    r"(theorem|lemma|def|abbrev|instance|structure|inductive|class|axiom|opaque)\s+([^\s:({\[]+)"
)
DAFNY_DECL = re.compile(
    r"\b(?:ghost\s+|static\s+|opaque\s+|twostate\s+)*"
    r"(lemma|method|function|predicate|datatype|codatatype|type|const|newtype)\s+"
    r"((?:\{:[^}]*\}\s*)*)([A-Za-z_][\w']*)"
)
TLA_DEF = re.compile(r"^([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*==", re.M)
IDENT = re.compile(r"[A-Za-z_][\w'.]*")


def _id_lines(src: str, tool: str) -> list[tuple[int, str]]:
    pattern = ID_COMMENT[tool]
    found = []
    for n, line in enumerate(src.splitlines(), 1):
        m = pattern.match(line)
        if m:
            found.append((n, m.group(1)))
    return found


def _lean_namespace_at(lines: list[str], upto: int) -> str:
    stack: list[str] = []
    for line in lines[:upto]:
        m = re.match(r"^\s*namespace\s+(\S+)", line)
        if m:
            stack.append(m.group(1))
            continue
        m = re.match(r"^\s*end\s+(\S+)\s*$", line)
        if m and stack and stack[-1] == m.group(1):
            stack.pop()
    return ".".join(stack)


def _lean_blocks(stripped: str) -> list[tuple[str, str, int, str]]:
    """Top-level Lean declarations: (kind, name, line, text up to the next declaration)."""
    lines = stripped.splitlines()
    starts = []
    for i, line in enumerate(lines):
        m = LEAN_DECL.match(line)
        if m and not line.startswith((" ", "\t")):
            starts.append((i, m.group(1), m.group(2)))
    blocks = []
    for k, (i, kind, name) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        body = "\n".join(lines[i:end])
        body = re.split(
            r"^\s*(?:end\s+\S+|namespace\s+\S+|open\s.*|section.*)\s*$",
            body,
            maxsplit=1,
            flags=re.M,
        )[0]
        blocks.append((kind, name, i + 1, body))
    return blocks


def _lean_statement(text: str) -> str:
    """A theorem's statement: its text up to the `:=` that starts the proof."""
    depth = 0
    for i, ch in enumerate(text):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0 and text.startswith(":=", i):
            return text[:i]
    return text


def _uses(text: str, defs: dict[str, str]) -> str:
    """The definitions `text` refers to, and theirs, in a fixed order."""
    seen: list[str] = []
    todo = [text]
    while todo:
        for word in IDENT.findall(todo.pop()):
            short = word.rsplit(".", 1)[-1]
            for name in (word, short):
                if name in defs and name not in seen:
                    seen.append(name)
                    todo.append(defs[name])
    return "\n".join(f"{n}: {defs[n]}" for n in sorted(seen))


def statements(root: Path) -> tuple[list[Statement], list[Problem]]:
    """Every declaration carrying a P- id comment in a proof file."""
    found: list[Statement] = []
    problems: list[Problem] = []
    files = proof_files(root)
    lean_defs: dict[str, str] = {}
    lean_sources: dict[Path, str] = {}
    for path in files["lean"]:
        stripped = strip_lean(path.read_text(encoding="utf-8"))
        lean_sources[path] = stripped
        for kind, name, _, body in _lean_blocks(stripped):
            if kind in ("def", "abbrev", "structure", "inductive", "class", "instance", "opaque"):
                lean_defs[name.rsplit(".", 1)[-1]] = _squash(body)
    for path in files["lean"]:
        src = path.read_text(encoding="utf-8")
        stripped = lean_sources[path]
        blocks = {line: (kind, name, body) for kind, name, line, body in _lean_blocks(stripped)}
        lines = src.splitlines()
        for n, id_ in _id_lines(src, "lean"):
            nxt = _next_code_line(lines, n)
            if nxt is None or nxt not in blocks or blocks[nxt][0] not in ("theorem", "lemma"):
                problems.append(
                    Problem(
                        "4", f"{_rel(root, path)}:{n}", f"{id_} is not on the line before a theorem"
                    )
                )
                continue
            kind, name, body = blocks[nxt]
            stmt = _squash(_lean_statement(body))
            ns = _lean_namespace_at(lines, nxt - 1)
            full = f"{ns}.{name}" if ns else name
            text = stmt + "\nuses:\n" + _uses(stmt, lean_defs)
            found.append(Statement(id_, "lean", _rel(root, path), name, full, text, nxt))
    for path in files["dafny"]:
        src = path.read_text(encoding="utf-8")
        stripped = strip_dafny(src)
        decls = _dafny_decls(stripped)
        defs = {name: _squash(text) for _, name, _, text in decls}
        by_line = {line: (kind, name, sig) for kind, name, line, sig in _dafny_sigs(stripped)}
        lines = src.splitlines()
        for n, id_ in _id_lines(src, "dafny"):
            nxt = _next_code_line(lines, n)
            if (
                nxt is None
                or nxt not in by_line
                or by_line[nxt][0] not in ("lemma", "method", "function", "predicate")
            ):
                problems.append(
                    Problem(
                        "4",
                        f"{_rel(root, path)}:{n}",
                        f"{id_} is not on the line before a lemma, method or function",
                    )
                )
                continue
            kind, name, sig = by_line[nxt]
            stmt = _squash(sig)
            text = stmt + "\nuses:\n" + _uses(stmt, {k: v for k, v in defs.items() if k != name})
            found.append(Statement(id_, "dafny", _rel(root, path), name, name, text, nxt))
    for path in files["tla"]:
        src = path.read_text(encoding="utf-8")
        lines = src.splitlines()
        cfg = path.with_suffix(".cfg")
        cfg_text = cfg.read_text(encoding="utf-8") if cfg.is_file() else ""
        whole = _squash(strip_tla(src)) + "\ncfg:\n" + _squash(cfg_text)
        for n, id_ in _id_lines(src, "tla"):
            nxt = _next_code_line(lines, n)
            m = TLA_DEF.match(lines[nxt - 1]) if nxt else None
            if m is None or nxt is None:
                problems.append(
                    Problem(
                        "4",
                        f"{_rel(root, path)}:{n}",
                        f"{id_} is not on the line before an operator",
                    )
                )
                continue
            name = m.group(1)
            found.append(Statement(id_, "tla", _rel(root, path), name, name, whole, nxt))
    return found, problems


def _next_code_line(lines: list[str], after: int) -> int | None:
    for k in range(after, len(lines)):
        if lines[k].strip():
            return k + 1
    return None


def _dafny_decls(stripped: str) -> list[tuple[str, str, int, str]]:
    """Dafny declarations with their whole text (to the next declaration)."""
    ms = list(DAFNY_DECL.finditer(stripped))
    out = []
    for k, m in enumerate(ms):
        end = ms[k + 1].start() if k + 1 < len(ms) else len(stripped)
        line = stripped.count("\n", 0, m.start()) + 1
        out.append((m.group(1), m.group(3), line, stripped[m.start() : end]))
    return out


def _dafny_sigs(stripped: str) -> list[tuple[str, str, int, str]]:
    """Each declaration's signature: its text up to its body's `{` (attributes skipped),
    or all of it when it has no body."""
    out = []
    for kind, name, line, text in _dafny_decls(stripped):
        body = _dafny_body_start(text)
        out.append((kind, name, line, text if body is None else text[:body]))
    return out


def _dafny_body_start(text: str) -> int | None:
    depth = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if text.startswith("{:", i):
            close = text.find("}", i)
            i = len(text) if close < 0 else close + 1
            continue
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "{" and depth == 0:
            return i
        i += 1
    return None


# ---------------------------------------------------------------- rule 2: escape hatches


def allowlist(root: Path) -> set[str]:
    path = root / "proofs" / "axioms-allowlist.txt"
    if not path.is_file():
        return set()
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        name = line.split("#", 1)[0].strip()
        if name:
            names.add(name)
    return names


def scan(root: Path, rows: list[Row]) -> list[Problem]:
    problems: list[Problem] = []
    allowed = allowlist(root)
    files = proof_files(root)
    for path in files["lean"]:
        problems += scan_lean(root, path, allowed)
    for path in files["dafny"]:
        problems += scan_dafny(root, path)
    return problems + _scan_tla_cfgs(root, rows)


def scan_lean(root: Path, path: Path, allowed: set[str]) -> list[Problem]:
    """Rule 2 in one Lean file, comments and strings aside."""
    problems: list[Problem] = []
    stripped = strip_lean(path.read_text(encoding="utf-8"))
    for n, line in enumerate(stripped.splitlines(), 1):
        where = f"{_rel(root, path)}:{n}"
        for word in ("sorry", "admit", "native_decide"):
            if re.search(rf"(?<![\w.']){word}(?![\w'])", line):
                problems.append(Problem("2", where, f"`{word}` is an escape hatch"))
        m = re.match(
            r"^\s*(?:@\[[^\]]*\]\s*)?(?:(?:private|protected|noncomputable)\s+)*"
            r"axiom\s+([^\s:({\[]+)",
            line,
        )
        if m and m.group(1).rsplit(".", 1)[-1] not in allowed and m.group(1) not in allowed:
            problems.append(
                Problem("2", where, f"axiom {m.group(1)} is not in proofs/axioms-allowlist.txt")
            )
    return problems


def scan_dafny(root: Path, path: Path) -> list[Problem]:
    """Rule 2 in one Dafny file, comments and strings aside."""
    problems: list[Problem] = []
    stripped = strip_dafny(path.read_text(encoding="utf-8"))
    for n, line in enumerate(stripped.splitlines(), 1):
        where = f"{_rel(root, path)}:{n}"
        if re.search(r"(?<![\w'])assume(?![\w'])", line):
            problems.append(Problem("2", where, "`assume` is an escape hatch"))
        for pat, what in (
            (r"\{:\s*axiom\b", "{:axiom}"),
            (r"\{:\s*verify\s+false\s*\}", "{:verify false}"),
            (r"\{:\s*extern\b", "{:extern}"),
        ):
            if re.search(pat, line):
                problems.append(Problem("2", where, f"`{what}` is an escape hatch"))
    for kind, name, line_no, text in _dafny_decls(stripped):
        if kind in ("lemma", "method", "function", "predicate") and (
            _dafny_body_start(text) is None
        ):
            problems.append(
                Problem(
                    "2",
                    f"{_rel(root, path)}:{line_no}",
                    f"{kind} {name} has no body: it is assumed, not proved",
                )
            )
    return problems


def _scan_tla_cfgs(root: Path, rows: list[Row]) -> list[Problem]:
    problems: list[Problem] = []
    for row in rows:
        if row.tool != "tla":
            continue
        cfg = (root / row.file).with_suffix(".cfg")
        names = cfg_properties(cfg)
        stmt = [s for s in _tla_ids(root / row.file) if s[1] == row.id]
        op = stmt[0][0] if stmt else None
        if op is not None and op not in names:
            problems.append(
                Problem(
                    "2",
                    _rel(root, cfg) if cfg.exists() else row.file,
                    f"{row.id} ({op}) is not under INVARIANT or PROPERTY "
                    "in the .cfg: defined but never checked",
                )
            )
    return problems


def _tla_ids(path: Path) -> list[tuple[str, str]]:
    if not path.is_file():
        return []
    src = path.read_text(encoding="utf-8")
    lines = src.splitlines()
    out = []
    for n, id_ in _id_lines(src, "tla"):
        nxt = _next_code_line(lines, n)
        m = TLA_DEF.match(lines[nxt - 1]) if nxt else None
        if m:
            out.append((m.group(1), id_))
    return out


def cfg_properties(
    cfg: Path, kinds: Iterable[str] = ("INVARIANT", "INVARIANTS", "PROPERTY", "PROPERTIES")
) -> set[str]:
    """The names a TLC .cfg checks under the given keywords."""
    if not cfg.is_file():
        return set()
    words = strip_tla(cfg.read_text(encoding="utf-8")).split()
    keywords = {
        "INIT",
        "NEXT",
        "SPECIFICATION",
        "INVARIANT",
        "INVARIANTS",
        "PROPERTY",
        "PROPERTIES",
        "CONSTANT",
        "CONSTANTS",
        "CONSTRAINT",
        "CONSTRAINTS",
        "ACTION_CONSTRAINT",
        "ACTION_CONSTRAINTS",
        "SYMMETRY",
        "VIEW",
        "CHECK_DEADLOCK",
        "ALIAS",
        "POSTCONDITION",
    }
    wanted = set(kinds)
    names: set[str] = set()
    current = ""
    for w in words:
        if w in keywords:
            current = w
        elif current in wanted:
            names.add(w)
    return names


# ---------------------------------------------------------------- rule 4: the map


def check_map(root: Path, rows: list[Row], stmts: list[Statement]) -> list[Problem]:
    problems: list[Problem] = []
    where = "proofs/PROPERTIES.md"
    by_id: dict[str, list[Statement]] = {}
    for s in stmts:
        by_id.setdefault(s.id, []).append(s)
    for id_, ss in by_id.items():
        if len(ss) > 1:
            places = ", ".join(f"{s.file}:{s.line}" for s in ss)
            problems.append(Problem("4", places, f"{id_} is on more than one statement"))
    row_ids = {r.id for r in rows}
    for r in rows:
        path = root / r.file
        if not r.file.startswith("proofs/") or not path.is_file():
            problems.append(Problem("4", where, f"{r.id}: file {r.file} doesn't exist"))
            continue
        if path.suffix != SUFFIX[r.tool]:
            problems.append(Problem("4", where, f"{r.id}: {r.file} is not a {r.tool} file"))
        mine = [s for s in by_id.get(r.id, []) if s.file == r.file]
        if not mine:
            problems.append(
                Problem(
                    "4",
                    where,
                    f"{r.id}: {r.file} has no statement with the id comment on the line before it",
                )
            )
        covers = r.covers.split("::", 1)
        if not r.covers or not (root / covers[0]).exists():
            problems.append(
                Problem("4", where, f"{r.id}: covers {r.covers!r}, which doesn't exist")
            )
        elif len(covers) == 2 and not _defines(root / covers[0], covers[1]):
            problems.append(Problem("4", where, f"{r.id}: {covers[0]} defines no {covers[1]}"))
        if r.follows not in ("—", "-"):
            test = r.follows.split("::", 1)
            if (
                len(test) != 2
                or not (root / test[0]).is_file()
                or not _defines(root / test[0], test[1])
            ):
                problems.append(
                    Problem(
                        "4",
                        where,
                        f"{r.id}: follows {r.follows!r}, which is not a test that exists",
                    )
                )
    for s in stmts:
        if s.id not in row_ids:
            problems.append(
                Problem("4", f"{s.file}:{s.line}", f"{s.id} has no row in proofs/PROPERTIES.md")
            )
    files = proof_files(root)
    holding = {s.file for s in stmts}
    for tool in ("lean", "dafny", "tla"):
        for path in files[tool]:
            if _rel(root, path) not in holding:
                problems.append(
                    Problem(
                        "4",
                        _rel(root, path),
                        "holds no property (no P- id comment before a statement)",
                    )
                )
    return problems


def _defines(path: Path, name: str) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    bare = re.escape(name.split("[", 1)[0])
    return bool(
        re.search(
            rf"^\s*(?:async\s+)?def\s+{bare}\s*\(|^\s*class\s+{bare}\b"
            rf"|^{bare}\s*\(\)\s*\{{",
            text,
            re.M,
        )
    )


# ---------------------------------------------------------------- rules 1 and 3: checkers


@dataclasses.dataclass
class Checked:
    problems: list[Problem] = dataclasses.field(default_factory=list)
    notes: list[str] = dataclasses.field(default_factory=list)
    versions: dict[str, str] = dataclasses.field(default_factory=dict)


def _tail(output: str, k: int = 12) -> str:
    lines = [ln for ln in output.splitlines() if ln.strip()]
    return "\n      ".join(lines[-k:]) if lines else "(no output)"


def run_lean(root: Path, tools: Tools, stmts: list[Statement], timeout: float) -> Checked:
    project = root / "proofs" / "lean"
    if not project.is_dir():
        return Checked()
    got, lake = lake_build(project, "proofs/lean", tools, timeout)
    if lake is None or got.problems:
        return got
    lean_stmts = [s for s in stmts if s.tool == "lean"]
    if lean_stmts:
        got.problems += _lean_axioms(root, project, lake, tools, lean_stmts, timeout)
    ver = tools.run([lake, "env", "lean", "--version"], project, 120)
    got.versions["lean"] = _first_version(ver.output)
    got.versions["mathlib"] = _mathlib_rev(project)
    return got


def lake_build(
    project: Path, where: str, tools: Tools, timeout: float
) -> tuple[Checked, str | None]:
    """`lake build` in one Lean project (rules 1 and 2): the problems, and lake's path once
    the build passed."""
    got = Checked()
    if not ((project / "lakefile.toml").is_file() or (project / "lakefile.lean").is_file()):
        got.problems.append(Problem("1", where, "no lakefile.toml or lakefile.lean"))
        return got, None
    lake = tools.which("lake")
    if lake is None:
        got.problems.append(
            Problem(
                "missing tool",
                where,
                "lake (elan) is not installed: the Lean proofs can't be checked",
            )
        )
        return got, None
    ran = tools.run([lake, "build"], project, timeout)
    if ran.timed_out:
        got.problems.append(Problem("1", where, f"lake build stopped at {timeout:g} s"))
        return got, None
    if ran.code != 0:
        got.problems.append(Problem("1", where, "lake build failed:\n      " + _tail(ran.output)))
        return got, None
    if "declaration uses 'sorry'" in ran.output:
        got.problems.append(
            Problem("2", where, "lake build reports a declaration that uses 'sorry'")
        )
    got.notes.append(f"lean: lake build exited 0 in {where}")
    return got, lake


def _lean_axioms(
    root: Path, project: Path, lake: str, tools: Tools, stmts: list[Statement], timeout: float
) -> list[Problem]:
    """`#print axioms` for each property: only Lean's standard axioms and allowlisted ones."""
    libs = _lean_libs(project)
    allowed = STANDARD_AXIOMS | allowlist(root)
    probe = project / ".check_proofs_axioms.lean"
    imports = "\n".join(f"import {lib}" for lib in libs)
    prints = "\n".join(f"#print axioms {s.full_name}" for s in stmts)
    probe.write_text(f"{imports}\n{prints}\n", encoding="utf-8")
    try:
        ran = tools.run([lake, "env", "lean", probe.name], project, timeout)
    finally:
        probe.unlink(missing_ok=True)
    if ran.timed_out or ran.code != 0:
        return [
            Problem(
                "1",
                "proofs/lean",
                "`#print axioms` on the properties failed:\n      " + _tail(ran.output),
            )
        ]
    problems = []
    for s in stmts:
        m = re.search(rf"'{re.escape(s.full_name)}' depends on axioms: \[([^\]]*)\]", ran.output)
        if m is None:
            if f"'{s.full_name}' does not depend on any axioms" in ran.output:
                continue
            problems.append(
                Problem("1", s.file, f"{s.id}: `#print axioms {s.full_name}` gave no answer")
            )
            continue
        used = {a.strip() for a in m.group(1).split(",") if a.strip()}
        extra = sorted(used - allowed)
        if extra:
            problems.append(
                Problem(
                    "2",
                    s.file,
                    f"{s.id} rests on axioms {', '.join(extra)}"
                    + (" (sorryAx is a sorry)" if "sorryAx" in extra else ""),
                )
            )
    return problems


def _lean_libs(project: Path) -> list[str]:
    toml = project / "lakefile.toml"
    if toml.is_file():
        names = re.findall(
            r'^\[\[lean_lib\]\]\s*\nname\s*=\s*"([^"]+)"', toml.read_text(encoding="utf-8"), re.M
        )
        if names:
            return names
    lean = project / "lakefile.lean"
    if lean.is_file():
        names = re.findall(r"lean_lib\s+«?([\w.]+)»?", lean.read_text(encoding="utf-8"))
        if names:
            return names
    return ["Proofs"]


def _mathlib_rev(project: Path) -> str:
    manifest = project / "lake-manifest.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for p in data.get("packages", []):
            if p.get("name") == "mathlib":
                return str(p.get("inputRev") or p.get("rev"))
    except (OSError, ValueError, AttributeError):
        pass
    return "none"


def _first_version(text: str) -> str:
    m = re.search(r"\d+\.\d+\.\d+", text)
    return m.group(0) if m else "unknown"


def run_dafny(root: Path, tools: Tools, timeout: float) -> Checked:
    return dafny_verify(root, proof_files(root)["dafny"], "proofs/dafny", tools, timeout)


def dafny_verify(
    root: Path, files: list[Path], where: str, tools: Tools, timeout: float
) -> Checked:
    """`dafny verify` on `files`, run from `root` (rule 1)."""
    got = Checked()
    if not files:
        return got
    dafny = tools.which("dafny")
    if dafny is None:
        got.problems.append(
            Problem(
                "missing tool",
                where,
                "dafny is not installed: the Dafny proofs can't be checked",
            )
        )
        return got
    cmd = [dafny, "verify", *(_rel(root, f) for f in files)]
    ran = tools.run(cmd, root, timeout)
    if ran.timed_out:
        got.problems.append(Problem("1", where, f"dafny verify stopped at {timeout:g} s"))
        return got
    done = re.search(r"finished with \d+ verified, 0 errors", ran.output)
    if ran.code != 0 or done is None:
        got.problems.append(
            Problem("1", where, f"dafny verify exited {ran.code}:\n      " + _tail(ran.output))
        )
        return got
    got.notes.append("dafny: " + done.group(0))
    ver = tools.run([dafny, "--version"], root, 120)
    got.versions["dafny"] = _first_version(ver.output)
    return got


def _tlc(tools: Tools, java: str, jar: str, spec: Path, timeout: float) -> Ran:
    with tempfile.TemporaryDirectory(prefix="tlc-") as meta:
        cmd = [
            java,
            "-XX:+UseParallelGC",
            "-cp",
            jar,
            "tlc2.TLC",
            "-workers",
            "1",
            "-metadir",
            meta,
            "-config",
            spec.with_suffix(".cfg").name,
            spec.name,
        ]
        return tools.run(cmd, spec.parent, timeout)


def _tla_tools(tools: Tools, where: str, got: Checked) -> tuple[str | None, str | None]:
    java = tools.which("java")
    jar = tools.tla2tools
    if java is None or not jar or not Path(jar).is_file():
        what = "java" if java is None else "tla2tools.jar (set TLA2TOOLS_JAR)"
        got.problems.append(
            Problem(
                "missing tool",
                where,
                f"{what} is not installed: the TLA+ specs can't be checked",
            )
        )
        return None, None
    return java, jar


def tlc_spec(
    tools: Tools, java: str, jar: str, spec: Path, where: str, timeout: float, got: Checked
) -> None:
    """TLC on one spec with its .cfg (rules 1 and 3): only a finished search passes."""
    ran = _tlc(tools, java, jar, spec, timeout)
    if ran.timed_out:
        got.problems.append(
            Problem(
                "3",
                where,
                f"TLC stopped at the time limit ({timeout:g} "
                "s): an unfinished search proves nothing",
            )
        )
    elif any(s in ran.output for s in TLC_LIMITS) and TLC_DONE not in ran.output:
        got.problems.append(
            Problem("3", where, "TLC hit a limit before it finished:\n      " + _tail(ran.output))
        )
    elif ran.code != 0 or TLC_DONE not in ran.output:
        got.problems.append(
            Problem("1", where, f"TLC exited {ran.code}:\n      " + _tail(ran.output))
        )
    else:
        got.notes.append(f"tla: {where}: {TLC_DONE}")


def run_tla(root: Path, tools: Tools, timeout: float) -> Checked:
    got = Checked()
    specs = proof_files(root)["tla"]
    bugs = bug_files(root)
    if not specs and not bugs:
        return got
    java, jar = _tla_tools(tools, "proofs/tla", got)
    if java is None or jar is None:
        return got
    invariants: dict[str, set[str]] = {}
    for spec in specs:
        where = _rel(root, spec)
        cfg = spec.with_suffix(".cfg")
        if not cfg.is_file():
            got.problems.append(Problem("1", where, "has no .cfg, so TLC checks nothing in it"))
            continue
        invariants[spec.stem] = cfg_properties(cfg, ("INVARIANT", "INVARIANTS"))
        tlc_spec(tools, java, jar, spec, where, timeout, got)
    seeded: dict[tuple[str, str], int] = {}
    for bug in bugs:
        where = _rel(root, bug)
        first = bug.read_text(encoding="utf-8").splitlines()[:1]
        header = BUG_HEADER.match(first[0]) if first else None
        named = BUG_NAME.match(bug.stem)
        if header is None or named is None or (named.group(1), named.group(2)) != header.groups():
            got.problems.append(
                Problem(
                    "seeded",
                    where,
                    "a bug spec is named "
                    "<Spec>_<Invariant>_<k>.tla and starts with "
                    "\\* bug for: <Spec>.<Invariant>",
                )
            )
            continue
        spec_name, inv = header.groups()
        if not bug.with_suffix(".cfg").is_file():
            got.problems.append(Problem("seeded", where, "has no .cfg"))
            continue
        ran = _tlc(tools, java, jar, bug, timeout)
        if ran.timed_out:
            got.problems.append(
                Problem(
                    "3", where, f"TLC stopped at the time limit ({timeout:g} s) on a seeded bug"
                )
            )
        elif f"Invariant {inv} is violated" in ran.output:
            seeded[(spec_name, inv)] = seeded.get((spec_name, inv), 0) + 1
            got.notes.append(f"tla: {where}: TLC rejects it ({inv} violated), as it must")
        else:
            got.problems.append(
                Problem(
                    "seeded",
                    where,
                    f"TLC must report {inv} violated, and didn't:\n      " + _tail(ran.output),
                )
            )
    for spec_name, invs in sorted(invariants.items()):
        for inv in sorted(invs):
            if (spec_name, inv) not in seeded:
                got.problems.append(
                    Problem(
                        "seeded",
                        f"proofs/tla/{spec_name}.tla",
                        f"invariant {inv} has no seeded bug TLC rejects "
                        f"(proofs/tla/bugs/{spec_name}_{inv}_1.tla)",
                    )
                )
    ver = tools.run([java, "-cp", jar, "tlc2.TLC", "-version"], root, 120)
    got.versions["tla2tools"] = _first_version(ver.output)
    return got


# ---------------------------------------------------------------- rule 5: statement review


def fingerprints(root: Path) -> dict[str, str]:
    """Each property's fingerprint: sha256 of its statement, the definitions it uses and its
    PROPERTIES.md row, first 8 hex digits. `axioms` stands for the allowlist."""
    rows, _ = read_properties(root)
    stmts, _ = statements(root)
    by_id = {r.id: r for r in rows}
    out: dict[str, str] = {}
    ids = sorted({r.id for r in rows} | {s.id for s in stmts})
    for id_ in ids:
        parts = [f"row: {by_id[id_].text}" if id_ in by_id else "row: none"]
        parts += [f"{s.file}: {s.text}" for s in stmts if s.id == id_]
        out[id_] = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:8]
    allowed = sorted(allowlist(root))
    if allowed:
        out["axioms"] = hashlib.sha256("\n".join(allowed).encode("utf-8")).hexdigest()[:8]
    return out


def base_tree(root: Path, base: str, into: Path) -> None:
    """Write the base's proofs/ into `into` (nothing when the base has none)."""
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-tree", "-r", "--name-only", base, "--", "proofs"],
        capture_output=True,
    )
    if listed.returncode != 0:
        raise SystemExit(
            f"check_proofs: can't read the base {base!r}: "
            + listed.stderr.decode("utf-8", "replace").strip()
        )
    if not listed.stdout.strip():
        return
    tar = subprocess.run(
        ["git", "-C", str(root), "archive", "--format=tar", base, "--", "proofs"],
        capture_output=True,
        check=True,
    )
    with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as t:
        t.extractall(into, filter="data")


def changed(root: Path, base: str) -> dict[str, str]:
    """Ids whose fingerprint differs from the base's: id -> new fingerprint ("removed" for
    an id the head no longer has)."""
    head = fingerprints(root)
    with tempfile.TemporaryDirectory(prefix="proofs-base-") as tmp:
        base_tree(root, base, Path(tmp))
        old = fingerprints(Path(tmp))
    out = {i: f for i, f in head.items() if old.get(i) != f}
    out.update({i: "removed" for i in old if i not in head})
    return dict(sorted(out.items()))


def accepted(body: str) -> dict[str, set[str]]:
    """The accepts under `## Spec review`: id -> fingerprints."""
    m = re.search(r"^## Spec review[ \t]*\n(.*?)(?=^## |\Z)", body, re.M | re.S)
    if m is None:
        return {}
    out: dict[str, set[str]] = {}
    for line in ACCEPT.findall(m.group(1)):
        for item in line.split(","):
            words = item.split()
            if len(words) == 2 and (ID.fullmatch(words[0]) or words[0] == "axioms"):
                out.setdefault(words[0], set()).add(words[1])
    return out


def review(root: Path, base: str, body: str | None) -> tuple[dict[str, str], list[str]]:
    """The changed statements, and those among them with no accept for their fingerprint."""
    diff = changed(root, base)
    accepts = accepted(body or "")
    missing = [i for i, f in diff.items() if f not in accepts.get(i, set())]
    return diff, missing


# ---------------------------------------------------------------- the verdict


@dataclasses.dataclass
class Verdict:
    verdict: str
    problems: list[Problem]
    notes: list[str]
    versions: dict[str, str]
    properties: list[dict[str, str]]
    changed: dict[str, str] | None
    unaccepted: list[str]

    def as_json(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "problems": [dataclasses.asdict(p) for p in self.problems],
            "notes": self.notes,
            "versions": self.versions,
            "properties": self.properties,
            "changed": self.changed,
            "unaccepted": self.unaccepted,
        }

    def text(self) -> str:
        lines = [f"check_proofs: {self.verdict}"]
        lines += [f"  {n}" for n in self.notes]
        if self.properties:
            lines.append("  properties:")
            lines += [
                f"    {p['id']} ({p['tool']}, {p['file']}) fingerprint {p['fingerprint']}"
                for p in self.properties
            ]
        if self.versions:
            lines.append(
                "  checker versions: "
                + ", ".join(f"{k} {v}" for k, v in sorted(self.versions.items()))
            )
        if self.changed is not None:
            lines.append(
                "  statements changed since the base: "
                + (", ".join(f"{i} {f}" for i, f in self.changed.items()) or "none")
            )
        if self.unaccepted:
            lines.append(
                "  no owner's accept under ## Spec review for: "
                + ", ".join(f"{i} {(self.changed or {}).get(i, '')}" for i in self.unaccepted)
            )
        if self.problems:
            lines.append("  problems:")
            lines += [f"    {p.line()}" for p in self.problems]
        return "\n".join(lines)


def has_proofs(root: Path) -> bool:
    files = proof_files(root)
    return (
        (root / "proofs" / "lean").is_dir()
        or any(files.values())
        or bool(bug_files(root))
        or (root / "proofs" / "PROPERTIES.md").is_file()
    )


def check(
    root: Path,
    *,
    tools: Tools | None = None,
    base: str | None = None,
    body: str | None = None,
    tlc_timeout: float = 600,
    checker_timeout: float = 3600,
    review_only: bool = False,
) -> Verdict:
    tools = tools or Tools()
    problems: list[Problem] = []
    notes: list[str] = []
    versions: dict[str, str] = {}
    if not has_proofs(root) and not review_only:
        problems.append(
            Problem("4", "proofs/", "no proofs: there is nothing to check, so nothing is proved")
        )
        return Verdict(FAILED, problems, notes, versions, [], None, [])
    rows, row_problems = read_properties(root)
    stmts, stmt_problems = statements(root)
    if not review_only:
        problems += row_problems + stmt_problems
        problems += scan(root, rows)
        problems += check_map(root, rows, stmts)
        if not rows and not stmts:
            problems.append(Problem("4", "proofs/PROPERTIES.md", "lists no property"))
        for got in (
            run_lean(root, tools, stmts, checker_timeout),
            run_dafny(root, tools, checker_timeout),
            run_tla(root, tools, tlc_timeout),
        ):
            problems += got.problems
            notes += got.notes
            versions.update(got.versions)
    prints = fingerprints(root)
    props = [
        {"id": r.id, "tool": r.tool, "file": r.file, "fingerprint": prints.get(r.id, "none")}
        for r in rows
    ]
    diff: dict[str, str] | None = None
    unaccepted: list[str] = []
    if base is not None:
        diff, unaccepted = review(root, base, body)
    if problems:
        verdict = FAILED
    elif unaccepted:
        verdict = UNREVIEWED
    else:
        verdict = PROVED
    return Verdict(verdict, problems, notes, versions, props, diff, unaccepted)


# ------------------------------------------------- any layout: the global Stop hook's check

PRUNE = frozenset(
    {".git", ".lake", "lake-packages", "node_modules", ".venv", "venv", ".worktrees", ".tox"}
)
CHECKED = "checked"


@dataclasses.dataclass(frozen=True)
class Found:
    """Proof files anywhere under a root: Lean projects (folders with a lakefile), Dafny
    files, and TLA+ specs with a .cfg beside them."""

    lean: list[Path]
    dafny: list[Path]
    tla: list[Path]

    def __bool__(self) -> bool:
        return bool(self.lean or self.dafny or self.tla)


def find_proofs(root: Path) -> Found:
    lean: list[Path] = []
    dafny: list[Path] = []
    tla: list[Path] = []
    for here, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in PRUNE)
        folder = Path(here)
        if "lakefile.toml" in files or "lakefile.lean" in files:
            lean.append(folder)
        for name in sorted(files):
            if name.endswith(".dfy"):
                dafny.append(folder / name)
            elif name.endswith(".tla") and (folder / name).with_suffix(".cfg").is_file():
                tla.append(folder / name)
    return Found(lean, dafny, tla)


def _lean_sources(project: Path) -> list[Path]:
    out = []
    for here, dirs, files in os.walk(project):
        dirs[:] = sorted(d for d in dirs if d not in PRUNE)
        out += [Path(here) / f for f in sorted(files) if f.endswith(".lean")]
    return out


def check_any_layout(
    root: Path,
    *,
    tools: Tools | None = None,
    tlc_timeout: float = 600,
    checker_timeout: float = 3600,
) -> Verdict:
    """For a repository without proofs/PROPERTIES.md: every checker on what it finds (rules
    1 and 3) and the escape-hatch scan (rule 2). With no property list nothing is mapped or
    reviewed, so the best this gives is "checked", never proved."""
    tools = tools or Tools()
    found = find_proofs(root)
    problems: list[Problem] = []
    notes: list[str] = ["no proofs/PROPERTIES.md: no property is mapped, so this is not proved"]
    versions: dict[str, str] = {}
    if not found:
        notes.append("no proof files found")
        return Verdict(CHECKED, problems, notes, versions, [], None, [])
    allowed = allowlist(root)
    for project in found.lean:
        where = _rel(root, project) if project != root else "."
        for src in _lean_sources(project):
            problems += scan_lean(root, src, allowed)
        got, _ = lake_build(project, where, tools, checker_timeout)
        problems += got.problems
        notes += got.notes
    for path in found.dafny:
        problems += scan_dafny(root, path)
    got = dafny_verify(root, found.dafny, "dafny", tools, checker_timeout)
    problems += got.problems
    notes += got.notes
    if found.tla:
        tla_got = Checked()
        java, jar = _tla_tools(tools, "tla", tla_got)
        if java is not None and jar is not None:
            for spec in found.tla:
                tlc_spec(tools, java, jar, spec, _rel(root, spec), tlc_timeout, tla_got)
        problems += tla_got.problems
        notes += tla_got.notes
    return Verdict(FAILED if problems else CHECKED, problems, notes, versions, [], None, [])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="check_proofs", description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=Path.cwd())
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--base", help="a revision: statements changed since it need an accept")
    ap.add_argument("--pr-body", type=Path, help="the PR body, read for ## Spec review")
    ap.add_argument(
        "--review-only",
        action="store_true",
        help="only compare statements with --base and the accepts; run no checker",
    )
    ap.add_argument(
        "--any-layout",
        action="store_true",
        help="no proofs/PROPERTIES.md: run the checkers on what is found anywhere, and the"
        " scan; passes as checked, never proved",
    )
    ap.add_argument("--tlc-timeout", type=float, default=600)
    ap.add_argument("--checker-timeout", type=float, default=3600)
    args = ap.parse_args(argv)
    if args.review_only and args.base is None:
        ap.error("--review-only needs --base")
    body = None
    if args.pr_body is not None:
        try:
            body = args.pr_body.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            print(f"check_proofs: can't read the PR body: {e}", file=sys.stderr)
            return 2
    root = args.root.resolve()
    if args.any_layout:
        found = check_any_layout(
            root, tlc_timeout=args.tlc_timeout, checker_timeout=args.checker_timeout
        )
        print(json.dumps(found.as_json(), indent=1) if args.json else found.text())
        return 0 if found.verdict == CHECKED else 1
    v = check(
        root,
        base=args.base,
        body=body,
        tlc_timeout=args.tlc_timeout,
        checker_timeout=args.checker_timeout,
        review_only=args.review_only,
    )
    if args.review_only and v.verdict == PROVED:
        v.verdict = "reviewed"
    print(json.dumps(v.as_json(), indent=1) if args.json else v.text())
    return 0 if v.verdict in (PROVED, "reviewed") else 1


if __name__ == "__main__":
    sys.exit(main())
