"""The proof checker: runs TLC, Dafny and Lean over a checkout's `proofs/` and gives one verdict.

The rules are docs/proof-verification-spec.md's (agentic-starter's spec, copied word for word); this is
agentgraph's implementation of its `scripts/check_proofs.py`, to the same interface: `check_proofs [--root
DIR] [--json] [--base REF] [--pr-body FILE] [--tlc-timeout S]`. The prover node runs it read-only on the
handed-off commit; CI runs it through graph/scripts/check_proofs.py. The checkers run on a copy of
`proofs/`, so the checkout is never written.

1. Every checker with files exits 0: `lake build` if proofs/lean exists; `dafny verify` on every
   proofs/dafny file; TLC on every proofs/tla `.tla` and its `.cfg`, which must end "Model checking
   completed. No error has been found.", exit 0 and report no property violated (with `-continue`, TLC
   says both even when one is). A checker that is needed and not given is a failure ("missing tool").
2. No escape hatch, comments and strings ignored: Lean `sorry`, `admit`, `native_decide`, an `axiom` not
   in proofs/axioms-allowlist.txt, the message "declaration uses 'sorry'"; Dafny `assume`, `{:axiom}`,
   `{:verify false}`, `{:extern}`, a body-less lemma, method or function; a TLA+ property PROPERTIES.md
   lists that its file's `.cfg` does not name under INVARIANT or PROPERTY.
3. TLC must finish: a timeout, states left on its queue, or more distinct states than the cfg's
   `\\* bound:` (its stated limit) is a FAIL.
4. PROPERTIES.md (`| Id | Reads | File | Tool | Covers | Follows |`) and the files map both ways: each row
   names a file of its tool with a declaration whose line before it carries the id, code that exists and
   names the id back, and, unless the proved file is the code itself, a test that exists; every id comment
   has a row; every proof file (bug specs aside) holds a property; an id is in one row and one file.
   Each TLA+ invariant has a seeded-bug spec, proofs/tla/bugs/<Spec>_<Invariant>_<k>.tla (first line
   `\\* bug for: <Spec>.<Invariant>`, then the spec itself under the bug's name with every module of
   proofs/tla it extends written in (`seed_module`), so TLC runs it alone in bugs/ as the template's
   checker does; its cfg the spec's but for `BUG`) that TLC rejects for that invariant alone, while the
   spec without the bug holds it.
5. With `--base`, every statement changed since the base (by its fingerprint: the declaration, for TLA+
   with its cfg and the operators both use, for Dafny its signature with requires and ensures and the
   functions it uses, for Lean the statement up to `:=` with the defs it uses and the axiom allowlist; and
   its PROPERTIES.md row) needs `- Accepted: <id> <fingerprint>, ...` under `## Spec review` in the file
   `--pr-body` names. A line in a PR body does not show who wrote it.

Verdicts: `proved` (rules 1 to 4, and 5 when a base is given), `failed`, `unreviewed` (everything checks
but a changed statement is not accepted). Only `proved` is done; the exit status is 0 only for it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

PROVED, FAILED, UNREVIEWED = "proved", "failed", "unreviewed"
SPEC_REVIEW = "## Spec review"
TOOLS = ("tla", "dafny", "lean")
NONE_CELLS = {"—", "-", "–", ""}
ID = re.compile(r"P-[a-z]+-[1-9][0-9]*")
_ID_COMMENT = {
    "tla": re.compile(r"^\s*\\\*\s*(P-[A-Za-z0-9-]+)\s*$"),
    "dafny": re.compile(r"^\s*//\s*(P-[A-Za-z0-9-]+)\s*$"),
    "lean": re.compile(r"^\s*--\s*(P-[A-Za-z0-9-]+)\s*$"),
}
_DECL = {
    "tla": re.compile(r"^([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*=="),
    "dafny": re.compile(
        r"^\s*(?:(?:ghost|static|opaque|twostate|least|greatest)\s+)*"
        r"(?:lemma|method|function|predicate)\s+(?:method\s+)?(?:\{:[^}]*\}\s*)*([A-Za-z_][\w']*)"
    ),
    "lean": re.compile(
        r"^\s*(?:@\[[^\]]*\]\s*)?(?:(?:private|protected|noncomputable)\s+)*(?:theorem|lemma)\s+([\w.'?!]+)"
    ),
}
_STATES = re.compile(r"([\d,]+) states generated, ([\d,]+) distinct states found, ([\d,]+) states left on queue")
_VIOLATED = re.compile(r"(?:Invariant|Action property|Temporal property|Property) (\w+) is violated")
_TEMPORAL = re.compile(r"Temporal properties were violated")
_TLC_VERSION = re.compile(r"TLC2 Version ([^\s(]+)")
_DONE = "Model checking completed. No error has been found."
_DAFNY = re.compile(r"finished with (\d+) verified, (\d+) errors?")
_CFG_KEYS = re.compile(
    r"^\s*(SPECIFICATION|INIT|NEXT|CONSTANTS?|INVARIANTS?|PROPERTY|PROPERTIES|SYMMETRY|VIEW|CHECK_DEADLOCK"
    r"|CONSTRAINTS?|ACTION_CONSTRAINTS?|ALIAS|POSTCONDITION)\b"
)
_DFY_STOP = re.compile(
    r"(?:lemma|method|function|predicate|datatype|class|trait|module|const|var|type|import|include)\b"
)


@dataclass
class Model:
    """One TLC run: a spec and its cfg, what it checks, and what TLC said."""

    spec: str
    checks: list[str]
    bug_for: str | None = None  # for a seeded bug: the invariant TLC must report violated
    bound: int | None = None
    result: str = ""  # "no error", "violated <names>", "rejected (<name> violated)" or why it did not count
    violated: list[str] = field(default_factory=list)
    distinct: int | None = None
    generated: int | None = None
    finished: bool = False  # TLC searched every state within the bound (a violation found on the way included)
    ok: bool = False  # a spec: finished within its bound, nothing violated; a bug: rejected for its invariant


@dataclass
class Report:
    verdict: str = FAILED
    problems: list[str] = field(default_factory=list)
    properties: dict[str, str] = field(default_factory=dict)  # id -> proved | failed | unreviewed
    models: list[Model] = field(default_factory=list)
    dafny: dict[str, str] = field(default_factory=dict)  # file -> "N verified" or why it failed
    lean: str = ""
    checkers: dict[str, str] = field(default_factory=dict)  # tool -> version, as the tool said it
    fingerprints: dict[str, str] = field(default_factory=dict)  # id -> 8 hex digits
    changed: list[str] = field(default_factory=list)  # ids whose statement changed since the base
    accepted: list[str] = field(default_factory=list)  # changed ids the PR body accepts at their fingerprint


# ---- reading the files, comments and strings blanked ---------------------------------------------------


def _blank(text: str, line: str, block: tuple[str, str]) -> str:
    """`text` with every comment (nested blocks too) and string literal made spaces; newlines are kept."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text.startswith(line, i):
            j = text.find("\n", i)
            j = n if j < 0 else j
        elif text.startswith(block[0], i):
            depth, j = 1, i + len(block[0])
            while j < n and depth:
                if text.startswith(block[0], j):
                    depth, j = depth + 1, j + len(block[0])
                elif text.startswith(block[1], j):
                    depth, j = depth - 1, j + len(block[1])
                else:
                    j += 1
        elif text[i] == '"':
            j = i + 1
            while j < n and text[j] not in '"\n':
                j += 2 if text[j] == "\\" else 1
            j = min(j + 1, n)
        else:
            out.append(text[i])
            i += 1
            continue
        out.append(re.sub(r"[^\n]", " ", text[i:j]))
        i = j
    return "".join(out)


def code_of(path: Path) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    comments = {".dfy": ("//", ("/*", "*/")), ".lean": ("--", ("/-", "-/")), ".tla": ("\\*", ("(*", "*)"))}
    if path.suffix in comments:
        line, block = comments[path.suffix]
        return _blank(text, line, block)
    return text


def read_cfg(path: Path) -> tuple[list[str], int | None, dict[str, str], list[str]]:
    """A cfg's checked properties, its `\\* bound:`, its constants and the other names it uses."""
    checks: list[str] = []
    consts: dict[str, str] = {}
    names: list[str] = []
    bound = None
    key = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        if m := re.match(r"^\\\*\s*bound:\s*(\d+)\s*$", raw):
            bound = int(m.group(1))
        line = raw.split("\\*", 1)[0]
        if m := _CFG_KEYS.match(line):
            key = {"INVARIANTS": "INVARIANT", "PROPERTIES": "PROPERTY", "CONSTANTS": "CONSTANT"}.get(
                m.group(1), m.group(1)
            )
            line = line[m.end() :]
        if key in ("INVARIANT", "PROPERTY"):
            checks += line.split()
        elif key == "CONSTANT":
            if m := re.match(r"^\s*(\w+)\s*(?:=|<-)\s*(.+?)\s*$", line):
                consts[m.group(1)] = m.group(2)
        else:
            names += re.findall(r"[A-Za-z_]\w*", line)
    return checks, bound, consts, names


def read_properties(path: Path) -> tuple[list[dict[str, str]], dict[str, str]]:
    """The rows of PROPERTIES.md's table, and each row's text by id (part of its fingerprint)."""
    rows: list[dict[str, str]] = []
    text: dict[str, str] = {}
    head: list[str] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if head is None:
            head = [c.lower() for c in cells]
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        row = dict(zip(head, cells, strict=False))
        rows.append(row)
        text.setdefault(row.get("id", ""), " ".join(line.split()))
    return rows, text


def proof_files(proofs: Path) -> dict[str, list[Path]]:
    """Every file that must hold a property, by tool (bug specs and Lake's build folder aside)."""
    lean = proofs / "lean" / "Proofs"
    return {
        "tla": sorted(proofs.glob("tla/*.tla")),
        "dafny": sorted(proofs.glob("dafny/**/*.dfy")),
        "lean": sorted(p for p in lean.rglob("*.lean") if ".lake" not in p.parts) if lean.is_dir() else [],
    }


def declarations(path: Path, tool: str) -> tuple[dict[str, tuple[str, int]], list[str]]:
    """The ids the file's comments give, each with the name it introduces and its line; and problems."""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    found: dict[str, tuple[str, int]] = {}
    problems: list[str] = []
    for n, line in enumerate(lines):
        m = _ID_COMMENT[tool].match(line)
        if not m:
            continue
        pid = m.group(1)
        d = _DECL[tool].match(lines[n + 1]) if n + 1 < len(lines) else None
        if d is None:
            problems.append(f"{pid}: the line after its comment declares no {tool} statement")
            continue
        if pid in found:
            problems.append(f"{pid}: given twice")
        found[pid] = (d.group(1), n + 1)
    return found, problems


def _dafny_body(code: str, i: int) -> int:
    """Where the body of the declaration whose signature starts at `i` opens, or -1 when it has none: the
    first `{` at bracket depth 0 that is not an attribute `{:` or an expression's set display (one after an
    operator, `(`, `,` or `in`), before the next declaration or the end of the enclosing block."""
    depth, n = 0, len(code)
    while i < n:
        c = code[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif c == "{" and depth == 0:
            if code.startswith("{:", i):
                i = code.find("}", i)
                if i < 0:
                    return -1
            else:
                before = code[:i].rstrip()
                if not before.endswith(tuple("=<>!+-*/%|&,(:[")) and not re.search(r"\b(?:in|then|else)$", before):
                    return i
                close = _matching(code, i)
                if close < 0:
                    return -1
                i = close
        elif c == "}" and depth == 0:
            return -1  # the end of the enclosing module or class
        elif (
            depth == 0 and (i == 0 or not (code[i - 1].isalnum() or code[i - 1] in "_'.")) and _DFY_STOP.match(code, i)
        ):
            return -1
        i += 1
    return -1


def _matching(code: str, i: int) -> int:
    depth = 0
    for j in range(i, len(code)):
        depth += {"{": 1, "}": -1}.get(code[j], 0)
        if depth == 0:
            return j
    return -1


_DFY_DECL = re.compile(r"\b(lemma|method|function|predicate)\s+(?:method\s+)?(?:\{:[^}]*\}\s*)*([A-Za-z_][\w']*)")


# ---- rule 2: escape hatches ---------------------------------------------------------------------------


def scan(root: Path, rep: Report) -> None:
    proofs = root / "proofs"
    for p in sorted(proofs.glob("dafny/**/*.dfy")):
        code, rel = code_of(p), p.relative_to(root).as_posix()
        for pat, what in (
            (r"\bassume\b", "an assume statement"),
            (r"\{:\s*axiom\b", "{:axiom}"),
            (r"\{:\s*verify\s+false\s*\}", "{:verify false}"),
            (r"\{:\s*extern\b", "{:extern}"),
        ):
            if re.search(pat, code):
                rep.problems.append(f"{rel}: {what} is not allowed")
        for m in _DFY_DECL.finditer(code):
            if _dafny_body(code, m.end()) < 0:
                rep.problems.append(f"{rel}: {m.group(1)} {m.group(2)} has no body")
    allow_file = proofs / "axioms-allowlist.txt"
    allowed = set(allow_file.read_text(encoding="utf-8").split()) if allow_file.is_file() else set()
    lean = proofs / "lean"
    for p in sorted(lean.rglob("*.lean")) if lean.is_dir() else []:
        if ".lake" in p.parts:
            continue
        code, rel = code_of(p), p.relative_to(root).as_posix()
        for word in ("sorry", "admit", "native_decide"):
            if re.search(rf"(?<![\w.']){word}(?![\w'])", code):
                rep.problems.append(f"{rel}: {word} is not allowed")
        for name in re.findall(r"(?<![\w.'])axiom\s+([\w.'?!]+)", code):
            if name not in allowed:
                rep.problems.append(f"{rel}: axiom {name} is not in proofs/axioms-allowlist.txt")


# ---- rules 1 and 3: the checkers ------------------------------------------------------------------------


def run_tlc(work: Path, module: str, *, java: str, jar: str, timeout: float, meta: Path, cont: bool) -> str:
    # one worker: TLC 1.7.4 with -continue and two workers sometimes throws while evaluating a violated invariant
    # (exit 255, ArrayIndexOutOfBoundsException), and the models are small
    # no -deadlock: a cfg turns deadlock checking off itself (CHECK_DEADLOCK FALSE), as the template's checker reads it
    cmd = [java, "-XX:+UseParallelGC", "-cp", jar, "tlc2.TLC", "-workers", "1", "-noGenerateSpecTE"]
    cmd += ["-continue"] if cont else []
    cmd += ["-cleanup", "-metadir", str(meta), "-config", f"{module}.cfg", module]
    try:
        res = subprocess.run(
            cmd, cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
        if "unrecognized option: -noGenerateSpecTE" in res.stdout + res.stderr:
            # TLC 1.7.4, the release CI pins, writes a trace spec only on -generateSpecTE: run it without the flag
            cmd.remove("-noGenerateSpecTE")
            res = subprocess.run(
                cmd, cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
            )
    except subprocess.TimeoutExpired:
        return f"\0timeout after {timeout:g} s"
    except OSError as e:
        return f"\0missing tool: could not run TLC: {e.strerror or e}"
    return f"{res.stdout}\n{res.stderr}\n\0exit {res.returncode}"


def _tail(out: str) -> str:
    return " ".join(out.rsplit("\0", 1)[0].split())[-240:]


def read_tlc(m: Model, out: str, rep: Report) -> None:
    if out.startswith("\0"):
        m.result = out[1:]
        return
    if v := _TLC_VERSION.search(out):
        rep.checkers.setdefault("tla2tools", v.group(1))
    code = out.rsplit("\0exit ", 1)[-1].strip()
    left = None
    if s := _STATES.findall(out):
        gen, dist, left = (int(x.replace(",", "")) for x in s[-1])
        m.generated, m.distinct = gen, dist
    m.violated = sorted(set(_VIOLATED.findall(out)) | ({"<temporal>"} if _TEMPORAL.search(out) else set()))
    within = m.bound is not None and m.distinct is not None and m.distinct <= m.bound
    m.finished = within and _DONE in out and left == 0 and code in ("0", "12")
    if m.bound is None:
        m.result = "no `\\* bound:` line: the cfg states no limit"
    elif m.distinct is not None and m.distinct > m.bound:
        m.result = f"state limit hit: {m.distinct} distinct states, bound {m.bound}"
    elif m.bug_for is not None:
        if m.violated == [m.bug_for] or (m.violated == ["<temporal>"] and m.checks == [m.bug_for]):
            m.result, m.ok = f"rejected ({m.bug_for} violated)", True
        else:
            m.result = f"seeded bug not rejected for {m.bug_for} alone: TLC said {m.violated or _tail(out)}"
    elif m.violated:
        m.result = "violated " + ", ".join(m.violated)
    elif _DONE in out and code == "0" and left == 0:
        m.result, m.ok = "no error", True
    else:
        m.result = f"TLC did not finish (exit {code}): {_tail(out)}"


def run_tool(cmd: list[str], cwd: Path, timeout: float, what: str) -> tuple[int | None, str]:
    try:
        res = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return None, f"timeout after {timeout:g} s"
    except OSError as e:
        return None, f"missing tool: could not run {what}: {e.strerror or e}"
    return res.returncode, res.stdout + res.stderr


_MODULE = re.compile(r"^(-{4,}\s*MODULE\s+)(\w+)(\s*-{4,})\s*$")
_EXTENDS = re.compile(r"^EXTENDS\s+(.+?)\s*$")


def _module_parts(text: str) -> tuple[str, list[str], list[str], list[str], str]:
    """A module's header line, the body lines before its EXTENDS, the names it extends, the lines after and its
    closing line."""
    lines = text.split("\n")
    if not lines or not _MODULE.match(lines[0]):
        raise ValueError("a module starts with its ---- MODULE Name ---- line")
    end = next((i for i, ln in enumerate(lines) if re.fullmatch(r"={4,}\s*", ln)), None)
    if end is None:
        raise ValueError("a module ends with its ==== line")
    body = lines[1:end]
    at = next((i for i, ln in enumerate(body) if _EXTENDS.match(ln)), None)
    if at is None:
        return lines[0], body, [], [], lines[end]
    names = [n.strip() for n in _EXTENDS.match(body[at]).group(1).split(",")]  # type: ignore[union-attr]
    return lines[0], body[:at], names, body[at + 1 :], lines[end]


def seed_module(tla: Path, spec: str, name: str) -> str:
    """proofs/tla/<spec>.tla as module `name`, every module of proofs/tla it extends written in where it extends
    it, so TLC reads it alone (the template's checker runs a seed in bugs/, where `EXTENDS <Spec>` resolves to
    nothing). A seed is this text after its `\\* bug for:` line: the spec, and nothing else, its one change the
    BUG its cfg sets."""

    def flat(module: str, seen: tuple[str, ...]) -> tuple[list[str], list[str]]:
        if module in seen:
            raise ValueError(f"{module} extends itself")
        text = (tla / f"{module}.tla").read_text(encoding="utf-8")
        _, before, names, after, _ = _module_parts(text)
        std: list[str] = []
        inner: list[str] = []
        for n in names:
            if (tla / f"{n}.tla").is_file():
                s, lines = flat(n, (*seen, module))
                std += [x for x in s if x not in std]
                inner += lines
            elif n not in std:
                std.append(n)
        return std, before + inner + after

    head, before, names, _, end = _module_parts((tla / f"{spec}.tla").read_text(encoding="utf-8"))
    std, lines = flat(spec, ())
    header = _MODULE.sub(lambda m: m.group(1) + name + m.group(3), head)
    if names:
        lines = before + [f"EXTENDS {', '.join(std)}"] * bool(std) + lines[len(before) :]
    return "\n".join([header, *lines, end, ""])


def check_tla(
    root: Path, flat: Path, rep: Report, *, java: str, jar: str | None, timeout: float, meta: Path
) -> dict[tuple[str, str], bool]:
    """Run every spec and every seeded bug; returns (spec, operator) -> whether it holds, for each check."""
    tla = root / "proofs" / "tla"
    specs = sorted(tla.glob("*.tla"))
    seeds = sorted((tla / "bugs").glob("*.tla")) if (tla / "bugs").is_dir() else []
    if not specs:
        return {}
    if not jar:
        rep.problems.append("missing tool: no tla2tools.jar given (--tla-jar or TLA2TOOLS_JAR): TLC did not run")
        return {}
    held: dict[tuple[str, str], bool] = {}
    consts_of: dict[str, dict[str, str]] = {}
    for p in specs:
        cfg = p.with_suffix(".cfg")
        if not cfg.is_file():
            continue  # a module others extend; rule 4 fails it if it declares a property
        checks, bound, consts, _ = read_cfg(cfg)
        consts_of[p.stem] = consts
        m = Model(p.stem, checks, bound=bound)
        if not checks:
            m.result = "its cfg checks nothing"
        else:
            read_tlc(m, run_tlc(flat, p.stem, java=java, jar=jar, timeout=timeout, meta=meta / p.stem, cont=True), rep)
        rep.models.append(m)
        if not m.ok:
            rep.problems.append(f"proofs/tla/{p.stem}: {m.result}")
        for c in checks:  # with -continue TLC searches on past a violation, so each check is judged alone
            held[(p.stem, c)] = m.finished and c not in m.violated and "<temporal>" not in m.violated
    rejected: set[tuple[str, str]] = set()
    for p in seeds:
        rel = f"proofs/tla/bugs/{p.name}"
        name = re.fullmatch(r"([A-Za-z][A-Za-z0-9]*)_([A-Za-z]\w*)_([1-9][0-9]*)", p.stem)
        if not name:
            rep.problems.append(f"{rel}: a bug spec is named <Spec>_<Invariant>_<k>.tla")
            continue
        spec, inv = name.group(1), name.group(2)
        if p.read_text(encoding="utf-8").splitlines()[:1] != [f"\\* bug for: {spec}.{inv}"]:
            rep.problems.append(f"{rel}: its first line must be `\\* bug for: {spec}.{inv}`")
            continue
        if (spec, inv) not in held:
            rep.problems.append(f"{rel}: {spec}.cfg does not check {inv}")
            continue
        try:
            whole = seed_module(tla, spec, p.stem)
        except (OSError, ValueError) as e:
            rep.problems.append(f"{rel}: {spec}.tla cannot be written out whole: {e}")
            continue
        if p.read_text(encoding="utf-8").split("\n", 1)[1:] != [whole]:
            rep.problems.append(
                f"{rel}: a bug spec is {spec}.tla written out whole (seed_module), its one change BUG in its cfg"
            )
            continue
        cfg = p.with_suffix(".cfg")
        if not cfg.is_file():
            rep.problems.append(f"{rel}: no .cfg beside it")
            continue
        checks, bound, consts, _ = read_cfg(cfg)
        same = {k: v for k, v in consts.items() if k != "BUG"} == {
            k: v for k, v in consts_of[spec].items() if k != "BUG"
        }
        if checks != [inv] or not same:
            rep.problems.append(f"{rel}: its cfg must check {inv} alone and differ from {spec}.cfg only in BUG")
            continue
        if consts.get("BUG") in (None, consts_of[spec].get("BUG")):
            rep.problems.append(f"{rel}: its cfg sets no other BUG than {spec}.cfg")
            continue
        m = Model(p.stem, checks, bug_for=inv, bound=bound)
        read_tlc(m, run_tlc(flat, p.stem, java=java, jar=jar, timeout=timeout, meta=meta / p.stem, cont=False), rep)
        rep.models.append(m)
        if not m.ok:
            rep.problems.append(f"{rel}: {m.result}")
        elif held[(spec, inv)]:
            rejected.add((spec, inv))
    for (spec, inv), ok in sorted(held.items()):
        if (spec, inv) not in rejected:
            why = "" if ok else f" (none counts while {spec} itself does not hold it)"
            rep.problems.append(f"proofs/tla/{spec}.cfg: {inv} has no seeded bug that TLC rejects{why}")
    return held


def check_dafny(root: Path, work: Path, rep: Report, *, dafny: str | None, timeout: float) -> set[str]:
    """Verify every Dafny file; returns the names (relative to proofs/dafny) of those that verified."""
    files = sorted((root / "proofs" / "dafny").glob("**/*.dfy"))
    if not files:
        return set()
    if not dafny:
        rep.problems.append("missing tool: no Dafny given (--dafny or DAFNY): Dafny did not run")
        return set()
    code, said = run_tool([dafny, "--version"], work, 120, "Dafny")
    if code == 0 and said.strip():
        rep.checkers["dafny"] = said.strip().splitlines()[0]
    good: set[str] = set()
    for p in files:
        name = p.relative_to(root / "proofs" / "dafny").as_posix()
        code, out = run_tool([dafny, "verify", name], work / "dafny", timeout, "Dafny")
        m = _DAFNY.search(out)
        if code is None:
            said = out
        elif code != 0 or m is None or int(m.group(2)) != 0:
            said = f"exit {code}: " + " ".join(out.split())[-300:]
        elif int(m.group(1)) == 0:
            said = "0 verified: nothing was proved"
        else:
            said = f"{m.group(1)} verified"
            good.add(name)
        rep.dafny[name] = said
        if name not in good:
            rep.problems.append(f"proofs/dafny/{name}: {said}")
    return good


def check_lean(root: Path, work: Path, rep: Report, *, lake: str | None, timeout: float) -> bool:
    if not (root / "proofs" / "lean").is_dir():
        return False
    if not lake:
        rep.problems.append("missing tool: proofs/lean exists and no lake was given (--lake or LAKE)")
        return False
    code, out = run_tool([lake, "build"], work / "lean", timeout, "lake")
    if code != 0:
        rep.lean = out if code is None else f"exit {code}: " + " ".join(out.split())[-300:]
    elif "declaration uses 'sorry'" in out:
        rep.lean = "declaration uses 'sorry'"
    else:
        rep.lean = "built"
        return True
    rep.problems.append(f"proofs/lean: lake build: {rep.lean}")
    return False


# ---- rule 4: the map ------------------------------------------------------------------------------------


def _defines(path: Path, name: str) -> bool:
    """Whether `path` defines `name` as the template's checker reads a definition: a `def` or a `class` (a test's
    parameters in brackets dropped), or a C-like `name() {`; an assignment is a name, not code that does
    something, so it backs neither a Covers nor a Follows."""
    text = path.read_text(encoding="utf-8", errors="replace")
    bare = re.escape(name.split("[", 1)[0])
    return (
        re.search(rf"^\s*(?:async\s+)?def\s+{bare}\s*\(|^\s*class\s+{bare}\b|^{bare}\s*\(\)\s*\{{", text, re.MULTILINE)
        is not None
    )


def check_map(root: Path, rows: list[dict[str, str]], rep: Report) -> dict[str, tuple[str, str, Path]]:
    """The map both ways; returns id -> (tool, declared name, file) for every id a proof file declares."""
    where: dict[str, tuple[str, str, Path]] = {}
    for tool, files in proof_files(root / "proofs").items():
        for p in files:
            rel = p.relative_to(root).as_posix()
            found, problems = declarations(p, tool)
            rep.problems += [f"{rel}: {x}" for x in problems]
            if not found:
                rep.problems.append(f"{rel}: holds no property (no id comment before a declaration)")
            for pid, (name, _) in found.items():
                if pid in where:
                    rep.problems.append(f"{pid}: in two files, {where[pid][2].name} and {p.name}")
                where[pid] = (tool, name, p)
    seen: set[str] = set()
    for row in rows:
        pid, tool = row.get("id", ""), row.get("tool", "").strip("` ").lower()
        if not ID.fullmatch(pid):
            rep.problems.append(f"PROPERTIES.md: {pid!r} is not an id (P-<area>-<n>)")
            continue
        if pid in seen:
            rep.problems.append(f"{pid}: in two rows of PROPERTIES.md")
        seen.add(pid)
        if not row.get("reads", "").strip():
            rep.problems.append(f"{pid}: its Reads cell is empty")
        if tool not in TOOLS:
            rep.problems.append(f"{pid}: tool {tool!r} is none of {', '.join(TOOLS)}")
        file = row.get("file", "").strip("` ")
        if pid not in where:
            rep.problems.append(f"{pid}: no proof file declares it (its id in a comment on the line before)")
        elif (where[pid][2].relative_to(root).as_posix(), where[pid][0]) != (file, tool):
            rep.problems.append(f"{pid}: its row says {file} ({tool}); it is declared in {where[pid][2].name}")
        covers = row.get("covers", "").strip("` ")
        path, _, name = covers.partition("::")
        if not path or not (root / path).is_file():
            rep.problems.append(f"{pid}: Covers {covers!r} is not a file that exists")
        else:
            text = (root / path).read_text(encoding="utf-8", errors="replace")
            if name and not _defines(root / path, name):
                rep.problems.append(f"{pid}: Covers {covers}: {path} defines no {name} (a def or a class)")
            if not re.search(rf"\b{re.escape(pid)}\b", text):
                rep.problems.append(f"{pid}: Covers {path} does not name it, so the map is one way only")
        follows = row.get("follows", "").strip("` ")
        if follows in NONE_CELLS:
            if tool == "tla":
                rep.problems.append(f"{pid}: a TLA+ model is never the shipped code: Follows names a test")
        else:
            fpath, _, fname = follows.partition("::")
            if not (root / fpath).is_file() or not fname or not _defines(root / fpath, fname.split("::")[-1]):
                rep.problems.append(f"{pid}: Follows {follows!r} is not a test that exists")
    for pid in sorted(set(where) - seen):
        rep.problems.append(f"{pid}: declared in {where[pid][2].name} but has no row in PROPERTIES.md")
    return where


# ---- rule 5: fingerprints and the owner's accept --------------------------------------------------------

_DEF_START = {
    "tla": re.compile(
        r"^([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*==|^(?:RECURSIVE|VARIABLES?|CONSTANTS?|EXTENDS)\b|^[-=]{4,}"
    ),
    "dafny": re.compile(
        r"^\s*(?:(?:ghost|static|opaque)\s+)*(?:function|predicate|datatype|type|const|lemma|method)\s+"
        r"(?:method\s+)?(?:\{:[^}]*\}\s*)*([A-Za-z_]\w*)|^\s*}\s*$"
    ),
    "lean": re.compile(
        r"^\s*(?:(?:private|protected|noncomputable)\s+)*(?:def|abbrev|structure|inductive|theorem|lemma)\s+"
        r"([\w.'?!]+)|^\s*$"
    ),
}


def _top_defs(files: list[Path], tool: str) -> dict[str, str]:
    """Top-level definitions by name, as text: TLA+ operators, Dafny declarations, Lean definitions."""
    defs: dict[str, str] = {}
    for p in files:
        name, buf = None, []
        for line in [*code_of(p).splitlines(), ""]:
            m = _DEF_START[tool].match(line)
            if m:
                if name:
                    defs[name] = defs.get(name, "") + "\n".join(buf)
                name, buf = (m.group(1) if m.lastindex else None), [line]
            else:
                buf.append(line)
        if name:
            defs[name] = defs.get(name, "") + "\n".join(buf)
    return {k: " ".join(v.split()) for k, v in defs.items()}


def _closure(seeds: list[str], defs: dict[str, str], skip: set[str]) -> list[str]:
    out: list[str] = []
    todo = list(seeds)
    while todo:
        n = todo.pop()
        if n in out or n not in defs or n in skip:
            continue
        out.append(n)
        todo += re.findall(r"[A-Za-z_][\w'.]*", defs[n])
    return sorted(out)


def _signature(path: Path, line: int, tool: str) -> str:
    """The statement a declaration makes: Dafny's up to its body, Lean's up to `:=`."""
    text = "\n".join(code_of(path).splitlines()[line:])
    if tool == "dafny":
        m = _DFY_DECL.match(text.lstrip())
        start = len(text) - len(text.lstrip()) + (m.end() if m else 0)
        end = _dafny_body(text, start)
        return " ".join(text[: end if end >= 0 else len(text)].split())
    return " ".join(text.split(":=", 1)[0].split())


def fingerprints(root: Path) -> dict[str, str]:
    """Each id's fingerprint: 8 hex digits of the sha256 of its statement and its PROPERTIES.md row."""
    proofs = root / "proofs"
    table = proofs / "PROPERTIES.md"
    rows = read_properties(table)[1] if table.is_file() else {}
    allow = proofs / "axioms-allowlist.txt"
    allow_text = " ".join(allow.read_text(encoding="utf-8").split()) if allow.is_file() else ""
    out: dict[str, str] = {}
    for tool, paths in proof_files(proofs).items():
        defs = _top_defs(paths, tool)
        for p in paths:
            for pid, (name, line) in declarations(p, tool)[0].items():
                if tool == "tla":
                    cfg = p.with_suffix(".cfg")
                    cfg_text, cfg_names = "", []
                    if cfg.is_file():
                        cfg_text = " ".join(cfg.read_text(encoding="utf-8").split())
                        cfg_names = read_cfg(cfg)[3]
                    parts = [cfg_text] + [defs[n] for n in _closure([name, *cfg_names], defs, set())]
                else:
                    sig = _signature(p, line, tool)
                    used = _closure(re.findall(r"[A-Za-z_][\w'.]*", sig), defs, {name})
                    proofs_only = re.compile(r"^(?:(?:ghost|static)\s+)?(?:lemma|method|theorem)\b")
                    parts = [sig, allow_text if tool == "lean" else ""]
                    parts += [defs[n] for n in used if not proofs_only.match(defs[n])]
                h = hashlib.sha256("\0".join([tool, name, rows.get(pid, ""), *parts]).encode())
                out[pid] = h.hexdigest()[:8]
    return out


def accepted_in(body: str) -> dict[str, str]:
    """The `- Accepted: <id> <fingerprint>, ...` lines under the body's `## Spec review` heading."""
    section = body.split(SPEC_REVIEW, 1)
    if len(section) < 2:
        return {}
    text = re.split(r"^## ", section[1], maxsplit=1, flags=re.MULTILINE)[0]
    got: dict[str, str] = {}
    for line in text.splitlines():
        if m := re.match(r"^\s*-\s*Accepted:\s*(.*)$", line):
            for item in m.group(1).split(","):
                if p := re.fullmatch(r"\s*(P-[a-z]+-[0-9]+)\s+([0-9a-f]{8}|removed)\s*", item):
                    got[p.group(1)] = p.group(2)
    return got


def base_fingerprints(root: Path, base: str) -> dict[str, str] | None:
    """The fingerprints at `base`; {} when the base has no proofs/, None when the base cannot be read."""
    git = ["git", "-C", str(root)]
    if subprocess.run([*git, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"], capture_output=True).returncode:
        return None
    res = subprocess.run([*git, "archive", "--format=tar", base, "--", "proofs"], capture_output=True)
    if res.returncode != 0:
        return {}
    with tempfile.TemporaryDirectory(prefix="proofs-base-") as tmp:
        tar = Path(tmp) / "base.tar"
        tar.write_bytes(res.stdout)
        with tarfile.open(tar) as t:
            for member in t.getmembers():  # regular files only, each written under root by its plain name
                data = t.extractfile(member) if member.isfile() else None
                parts = Path(member.name).parts
                if data is None or member.name.startswith("/") or ".." in parts:
                    continue
                dest = Path(tmp, "root", *parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data.read())
        return fingerprints(Path(tmp) / "root")


# ---- the verdict ----------------------------------------------------------------------------------------


def check(
    root: Path,
    *,
    java: str = "java",
    jar: str | None = None,
    dafny: str | None = None,
    lake: str | None = None,
    tlc_timeout: float = 600.0,
    timeout: float = 900.0,
    base: str | None = None,
    pr_body: str | None = None,
) -> Report:
    rep = Report()
    proofs = root / "proofs"
    if not (proofs / "PROPERTIES.md").is_file():
        rep.problems.append("no proofs/PROPERTIES.md: nothing to check")
        return rep
    rows = read_properties(proofs / "PROPERTIES.md")[0]
    if not rows:
        rep.problems.append("PROPERTIES.md has no property rows")
    scan(root, rep)
    where = check_map(root, rows, rep)
    rep.fingerprints = fingerprints(root)
    with tempfile.TemporaryDirectory(prefix="proofs-") as tmp:
        work = Path(tmp) / "work"
        shutil.copytree(proofs, work, symlinks=True)  # the checkers write beside what they read: never the checkout
        flat = Path(tmp) / "tla"  # TLC finds what a module EXTENDS beside it: the specs and the bugs, one folder
        flat.mkdir()
        for p in [*(work / "tla").glob("*"), *(work / "tla" / "bugs").glob("*")]:
            if p.is_file() and not p.is_symlink() and p.suffix in (".tla", ".cfg"):
                shutil.copy(p, flat / p.name)
        held = check_tla(root, flat, rep, java=java, jar=jar, timeout=tlc_timeout, meta=Path(tmp) / "meta")
        verified = check_dafny(root, work, rep, dafny=dafny, timeout=timeout)
        built = check_lean(root, work, rep, lake=lake, timeout=timeout)
    for row in rows:
        pid = row.get("id", "")
        tool, name, path = where.get(pid, ("", "", proofs))
        ok = False
        if tool == "tla":
            cfg = path.with_suffix(".cfg")
            if not cfg.is_file() or name not in read_cfg(cfg)[0]:
                rep.problems.append(f"{pid}: {name} is not under INVARIANT or PROPERTY in {cfg.name}")
            else:
                ok = held.get((path.stem, name), False)
        elif tool == "dafny":
            ok = path.relative_to(proofs / "dafny").as_posix() in verified
        elif tool == "lean":
            ok = built
        if any(x.startswith(f"{pid}:") for x in rep.problems):
            ok = False  # its row breaks the map
        if ID.fullmatch(pid):
            rep.properties[pid] = PROVED if ok else FAILED
    for cfg in sorted((proofs / "tla").glob("*.cfg")):
        named = {n for t, n, p in where.values() if t == "tla" and p.with_suffix(".cfg") == cfg}
        for c in read_cfg(cfg)[0]:
            if c not in named:
                rep.problems.append(f"{cfg.name}: checks {c}, which no id declares, so no row maps it")
    if base is not None:
        before = base_fingerprints(root, base)
        if before is None:
            rep.problems.append(f"could not read the base {base!r}")
        else:
            now = rep.fingerprints
            rep.changed = sorted({i for i in now if before.get(i) != now[i]} | (set(before) - set(now)))
            said = accepted_in(pr_body or "")
            rep.accepted = [i for i in rep.changed if said.get(i) == now.get(i, "removed")]
            for i in set(rep.changed) - set(rep.accepted):
                if rep.properties.get(i) == PROVED:
                    rep.properties[i] = UNREVIEWED
    if rep.problems or FAILED in rep.properties.values():
        rep.verdict = FAILED
    elif set(rep.changed) - set(rep.accepted):
        rep.verdict = UNREVIEWED
    else:
        rep.verdict = PROVED
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="check_proofs", description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--root", default=".", help="the checkout whose proofs/ to check (default: .)")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--base", help="a git ref: each statement changed since it needs the owner's accept")
    ap.add_argument("--pr-body", help="a file holding the PR body, whose '## Spec review' accepts statements")
    ap.add_argument("--tlc-timeout", type=float, default=600.0, help="seconds per TLC run (default 600)")
    ap.add_argument("--timeout", type=float, default=900.0, help="seconds per Dafny or Lake run (default 900)")
    ap.add_argument("--tla-jar", default=os.environ.get("TLA2TOOLS_JAR"))
    ap.add_argument("--dafny", default=os.environ.get("DAFNY"))
    ap.add_argument("--lake", default=os.environ.get("LAKE"))
    ap.add_argument("--java", default=os.environ.get("JAVA", "java"))
    a = ap.parse_args(argv)
    rep = check(
        Path(a.root).resolve(),
        java=a.java,
        jar=a.tla_jar,
        dafny=a.dafny,
        lake=a.lake,
        tlc_timeout=a.tlc_timeout,
        timeout=a.timeout,
        base=a.base,
        pr_body=Path(a.pr_body).read_text(encoding="utf-8") if a.pr_body else None,
    )
    if a.json:
        print(json.dumps(asdict(rep), indent=2))
    else:
        for m in rep.models:
            print(f"TLC {m.spec}: {m.result} ({m.distinct} distinct of bound {m.bound}, {m.generated} generated)")
        for f, said in rep.dafny.items():
            print(f"Dafny {f}: {said}")
        if rep.lean:
            print(f"Lean: {rep.lean}")
        for pid, v in rep.properties.items():
            print(f"{pid} {rep.fingerprints.get(pid, '--------')}: {v}")
        for p in rep.problems:
            print(f"problem: {p}")
        if a.base is not None:
            print(f"statements changed since {a.base}: {', '.join(rep.changed) or 'none'}")
            print(f"accepted: {', '.join(rep.accepted) or 'none'}")
        print(f"verdict: {rep.verdict}")
    return 0 if rep.verdict == PROVED else 1


if __name__ == "__main__":
    sys.exit(main())
