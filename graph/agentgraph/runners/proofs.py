"""The proof checker: runs TLC and Dafny over a checkout's `proofs/` and gives one verdict.

The prover node runs this, agentgraph's own copy, read-only on the handed-off commit; CI runs it through
graph/scripts/check_proofs.py. Nothing an agent writes is trusted but the files it checks, and the checkers
run on a copy of them, so the checkout is never written. The rules are docs/proof-verification-spec.md's:

- every checker exits 0; TLC reports no error, leaves no state on its queue, stays within the `\\* bound:`
  its cfg states (more distinct states is the state limit hit) and within its time; Dafny verifies at least
  one thing with no error;
- no `sorry`, `admit` or `axiom` anywhere in proofs/, no Dafny `assume`, `{:axiom}` or `{:verify false}`;
- proofs/PROPERTIES.md maps every P-id to its checks and its code, and every check and every abstract Dafny
  module back to it; every TLA+ property a row names is in that cfg's INVARIANT or PROPERTY lines;
- every TLA+ property that holds has a seeded-bug cfg (`\\* expect: <name>`) that TLC rejects, and whose
  constants differ from a passing cfg of the same module only in BUG;
- the statements (every .tla and .cfg, every *_spec.dfy and PROPERTIES.md) are accepted by the owner: their
  digest is the one given (`--accepted`, or an `Accepted: <digest>` line under `## Spec review` in the file
  `--review` names), or none of them changed against `--base`.

Verdicts: `proved` (every check passed and the statements are accepted), `failed` (a check failed, a checker
did not run, or a property is false), `unreviewed` (the checks pass but a statement is proposed or not
accepted). Only `proved` is done; the exit status is 0 only for it.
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
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

PROVED, FAILED, UNREVIEWED = "proved", "failed", "unreviewed"
SPEC_REVIEW = "## Spec review"
BANNED = (
    (re.compile(r"\bsorry\b"), "sorry"),
    (re.compile(r"\badmit\b"), "admit"),
    (re.compile(r"\baxiom\b", re.IGNORECASE), "axiom"),
    (re.compile(r"\bassume\b"), "Dafny assume"),
    (re.compile(r"\{:\s*verify\s+false\s*\}"), "{:verify false}"),
)
_STATES = re.compile(r"([\d,]+) states generated, ([\d,]+) distinct states found, ([\d,]+) states left on queue")
_VIOLATED = re.compile(r"(?:Invariant|Action property|Temporal property|Property) (\w+) is violated")
_TEMPORAL = re.compile(r"Temporal properties were violated")
_DAFNY = re.compile(r"finished with (\d+) verified, (\d+) errors?")
_DECL = re.compile(r"^\s*(INVARIANTS?|PROPERTY|PROPERTIES)\s+(.*)$")


@dataclass
class Model:
    """One TLC run: a cfg, what it checks, what it expects and what TLC said."""

    cfg: str
    checks: list[str]
    expect: str | None
    bound: int | None
    result: str = ""  # "no error", "violated <name>", or why it did not count
    distinct: int | None = None
    generated: int | None = None
    ok: bool = False  # for a main cfg: no error within its bound; for a bug cfg: the expected rejection


@dataclass
class Report:
    verdict: str = FAILED
    problems: list[str] = field(default_factory=list)
    properties: dict[str, str] = field(default_factory=dict)  # P-id -> proved | failed | unreviewed
    models: list[Model] = field(default_factory=list)
    dafny: dict[str, str] = field(default_factory=dict)  # file -> "N verified" or why it failed
    digest: str = ""
    accepted: bool = False


def statement_files(proofs: Path) -> list[Path]:
    """What a property says, as opposed to how it is proved: a change to any needs the owner's accept."""
    files = [*proofs.glob("tla/*.tla"), *proofs.glob("tla/*.cfg"), *proofs.glob("dafny/*_spec.dfy")]
    files += [p for p in (proofs / "PROPERTIES.md",) if p.is_file()]
    return sorted(p for p in files if p.is_file() and not p.is_symlink())


def digest(root: Path) -> str:
    """One sha256 over every statement file's path and bytes."""
    h = hashlib.sha256()
    for p in statement_files(root / "proofs"):
        h.update(p.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def accepted_in(review: str, want: str) -> bool:
    """Whether `review` has an `Accepted: <want>` line under its `## Spec review` heading. A body line says
    nothing about who wrote it: the owner's accept is the owner's only where only the owner can write it."""
    section = review.split(SPEC_REVIEW, 1)
    if len(section) < 2:
        return False
    body = re.split(r"^## ", section[1], maxsplit=1, flags=re.MULTILINE)[0]
    return any(line.strip() == f"Accepted: {want}" for line in body.splitlines())


def _changed_against(root: Path, base: str) -> list[str] | None:
    res = subprocess.run(
        ["git", "-C", str(root), "diff", "--name-only", f"{base}...HEAD", "--", "proofs"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if res.returncode != 0:
        return None
    names = set(res.stdout.split())
    now = {p.relative_to(root).as_posix() for p in statement_files(root / "proofs")}
    gone = {n for n in names if not (root / n).exists() and _is_statement(n)}
    return sorted((names & now) | gone)


def _is_statement(name: str) -> bool:
    return name == "proofs/PROPERTIES.md" or bool(
        re.fullmatch(r"proofs/tla/[^/]+\.(tla|cfg)|proofs/dafny/[^/]+_spec\.dfy", name)
    )


def read_cfg(path: Path) -> tuple[list[str], str | None, int | None, dict[str, str]]:
    """A cfg's checked properties, its `\\* expect:` name, its `\\* bound:` and its constants."""
    text = path.read_text(encoding="utf-8")
    checks: list[str] = []
    consts: dict[str, str] = {}
    expect = bound = None
    in_consts = False
    for line in text.splitlines():
        if m := re.match(r"^\\\*\s*expect:\s*(\w+)\s*$", line):
            expect = m.group(1)
        elif m := re.match(r"^\\\*\s*bound:\s*(\d+)\s*$", line):
            bound = int(m.group(1))
        elif m := _DECL.match(line):
            checks += m.group(2).split()
            in_consts = False
        elif re.match(r"^\s*CONSTANTS?\b", line):
            in_consts = True
        elif in_consts and (m := re.match(r"^\s+(\w+)\s*=\s*(.+?)\s*$", line)):
            consts[m.group(1)] = m.group(2)
        elif line.strip() and not line.startswith(" "):
            in_consts = False
    return checks, expect, bound, consts


def read_properties(path: Path) -> list[dict[str, str]]:
    """The rows of PROPERTIES.md's table: | P-id | Source | Kind | File | Checks | Code | Verdict |."""
    rows: list[dict[str, str]] = []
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
        rows.append(dict(zip(head, cells, strict=False)))
    return rows


def _items(cell: str) -> list[str]:
    return [x.strip().strip("`") for x in cell.split(",") if x.strip().strip("`")]


def run_tlc(models_dir: Path, cfg: Path, module: str, *, java: str, jar: str, timeout: float, meta: Path) -> str:
    cmd = [java, "-XX:+UseParallelGC", "-cp", jar, "tlc2.TLC", "-workers", "2", "-deadlock", "-noGenerateSpecTE"]
    cmd += ["-cleanup", "-metadir", str(meta), "-config", cfg.name, module]
    try:
        res = subprocess.run(
            cmd, cwd=models_dir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return "\0timeout"
    except OSError as e:
        return f"\0could not run TLC: {e.strerror or e}"
    return f"{res.stdout}\n{res.stderr}\n\0exit {res.returncode}"


def check_model(m: Model, out: str) -> None:
    if out.startswith("\0"):
        m.result = out[1:]
        return
    code = out.rsplit("\0exit ", 1)[-1].strip()
    if s := _STATES.findall(out):
        gen, dist, left = (int(x.replace(",", "")) for x in s[-1])
        m.generated, m.distinct = gen, dist
    else:
        left = None
    violated = set(_VIOLATED.findall(out))
    if _TEMPORAL.search(out):
        violated.add("<temporal>")
    if m.bound is None:
        m.result = "no `\\* bound:` line: the cfg states no limit"
    elif m.distinct is not None and m.distinct > m.bound:
        m.result = f"state limit hit: {m.distinct} distinct states, bound {m.bound}"
    elif m.expect is None:
        if "Model checking completed. No error has been found." in out and code == "0" and left == 0:
            m.result, m.ok = "no error", True
        else:
            m.result = "violated " + ", ".join(sorted(violated)) if violated else f"TLC exited {code}"
    elif m.expect in violated or (violated == {"<temporal>"} and m.expect in m.checks):
        m.result, m.ok = f"rejected ({m.expect} violated)", True
    else:
        m.result = f"seeded bug not rejected: expected {m.expect} violated, got {sorted(violated) or 'no error'}"


def run_dafny(work: Path, name: str, *, dafny: str, timeout: float) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            [dafny, "verify", name],
            cwd=work,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "timeout"
    except OSError as e:
        return False, f"could not run Dafny: {e.strerror or e}"
    m = _DAFNY.search(res.stdout + res.stderr)
    if res.returncode != 0 or m is None or int(m.group(2)) != 0:
        tail = " ".join((res.stdout + res.stderr).split())[-300:]
        return False, f"exit {res.returncode}: {tail}"
    if int(m.group(1)) == 0:
        return False, "0 verified: nothing was proved"
    return True, f"{m.group(1)} verified"


def check(
    root: Path,
    *,
    java: str = "java",
    jar: str | None = None,
    dafny: str | None = None,
    timeout: float = 900.0,
    accepted: str | None = None,
    review: str | None = None,
    base: str | None = None,
) -> Report:
    rep = Report()
    proofs = root / "proofs"
    if not (proofs / "PROPERTIES.md").is_file():
        rep.problems.append("no proofs/PROPERTIES.md: nothing to check")
        return rep
    rep.digest = digest(root)
    # The banned words, anywhere in proofs/ (statements, proofs and tests alike).
    for p in sorted(proofs.rglob("*")):
        if p.is_file() and p.suffix in (".tla", ".cfg", ".dfy", ".lean", ".md"):
            text = p.read_text(encoding="utf-8", errors="replace")
            for pat, what in BANNED:
                if pat.search(text):
                    rep.problems.append(f"{p.relative_to(root).as_posix()}: {what} is not allowed")
    rows = read_properties(proofs / "PROPERTIES.md")
    if not rows:
        rep.problems.append("PROPERTIES.md has no property rows")
    with tempfile.TemporaryDirectory(prefix="proofs-") as tmp:
        work = Path(tmp) / "proofs"
        shutil.copytree(proofs, work, symlinks=True)  # the checkers write beside what they read: never the checkout
        models = _check_tla(root, work, rep, java=java, jar=jar, timeout=timeout, meta=Path(tmp) / "meta")
        lemmas = _check_dafny(root, work, rep, dafny=dafny, timeout=timeout)
    _map_rows(root, rows, models, lemmas, rep)
    if base is not None:
        changed = _changed_against(root, base)
        rep.accepted = changed == [] if changed is not None else False
        if changed is None:
            rep.problems.append(f"could not compare the statements with {base!r}")
    rep.accepted = rep.accepted or accepted == rep.digest or (review is not None and accepted_in(review, rep.digest))
    if rep.problems or FAILED in rep.properties.values():
        rep.verdict = FAILED
    elif not rep.accepted or UNREVIEWED in rep.properties.values():
        rep.verdict = UNREVIEWED
    else:
        rep.verdict = PROVED
    return rep


def _check_tla(root, work: Path, rep: Report, *, java, jar, timeout, meta: Path) -> dict[tuple[str, str], Model]:
    """Run every cfg; returns (cfg name, property) -> the main model that checks it."""
    tla = work / "tla"
    cfgs = sorted(tla.glob("*.cfg")) if tla.is_dir() else []
    if not cfgs:
        rep.problems.append("no TLA+ cfg under proofs/tla")
        return {}
    if not jar:
        rep.problems.append("no tla2tools.jar given (--tla-jar or TLA2TOOLS_JAR): TLC did not run")
        return {}
    found: dict[tuple[str, str], Model] = {}
    by_module: dict[str, list[tuple[Model, dict[str, str]]]] = {}
    for cfg in cfgs:
        module = cfg.name.split(".", 1)[0]
        checks, expect, bound, consts = read_cfg(cfg)
        m = Model(cfg.name, checks, expect, bound)
        if not checks:
            m.result = "checks nothing"
        else:
            check_model(m, run_tlc(tla, cfg, module, java=java, jar=jar, timeout=timeout, meta=meta / cfg.name))
        rep.models.append(m)
        by_module.setdefault(module, []).append((m, consts))
        if expect is None:
            for c in checks:
                found[(cfg.name, c)] = m
    for ms in by_module.values():
        mains = [(m, c) for m, c in ms if m.expect is None]
        for m, consts in ms:
            if m.expect is None:
                continue
            twin = [
                x
                for x, c in mains
                if x.ok
                and m.expect in x.checks
                and {k: v for k, v in c.items() if k != "BUG"} == {k: v for k, v in consts.items() if k != "BUG"}
            ]
            if m.ok and not twin:
                m.ok = False
                m.result += "; no passing cfg differs from it only in BUG, so the rejection proves nothing"
        for x, _ in mains:
            if not x.ok:
                continue
            for c in x.checks:
                if not any(m.ok and m.expect == c for m, _ in ms if m.expect is not None):
                    rep.problems.append(f"{x.cfg}: {c} holds but no seeded-bug cfg that TLC rejects expects it")
    for m in rep.models:
        if m.expect is not None and not m.ok or m.expect is None and not m.ok and not m.result.startswith("violated"):
            rep.problems.append(f"{m.cfg}: {m.result}")
    return found


def _check_dafny(root, work: Path, rep: Report, *, dafny, timeout) -> set[str]:
    """Verify every Dafny file but the specs (each is verified through the proof that includes it); returns
    the names of the lemmas the specs state, when every file verified."""
    d = work / "dafny"
    files = sorted(d.glob("*.dfy")) if d.is_dir() else []
    if not files:
        rep.problems.append("no Dafny file under proofs/dafny")
        return set()
    if not dafny:
        rep.problems.append("no Dafny given (--dafny or DAFNY): Dafny did not run")
        return set()
    specs = [p for p in files if p.name.endswith("_spec.dfy")]
    abstract = {m for p in specs for m in re.findall(r"abstract\s+module\s+(\w+)", p.read_text(encoding="utf-8"))}
    refined = {m for p in files for m in re.findall(r"module\s+\w+\s+refines\s+(\w+)", p.read_text(encoding="utf-8"))}
    for m in sorted(abstract - refined):
        rep.problems.append(f"abstract module {m} is refined by no proof: its lemmas are unproved")
    ok = True
    for p in files:
        if p in specs:
            continue
        good, said = run_dafny(d, p.name, dafny=dafny, timeout=timeout)
        rep.dafny[p.name] = said
        if not good:
            ok = False
            rep.problems.append(f"proofs/dafny/{p.name}: {said}")
    lemmas = {
        name for p in specs for name in re.findall(r"^\s*lemma\s+(\w+)", p.read_text(encoding="utf-8"), re.MULTILINE)
    }
    return lemmas if ok else set()


def _map_rows(root: Path, rows, models: dict[tuple[str, str], Model], lemmas: set[str], rep: Report) -> None:
    named_tla: set[tuple[str, str]] = set()
    named_dfy: set[str] = set()
    specs = root / "proofs" / "dafny"
    stated = (
        {
            n
            for p in specs.glob("*_spec.dfy")
            for n in re.findall(r"^\s*lemma\s+(\w+)", p.read_text(encoding="utf-8"), re.MULTILINE)
        }
        if specs.is_dir()
        else set()
    )
    for row in rows:
        pid, kind, src = row.get("p-id", ""), row.get("kind", "").lower(), row.get("source", "").lower()
        verdict = PROVED
        if not re.fullmatch(r"P-[a-z]+-\d+[a-z]?", pid):
            rep.problems.append(f"PROPERTIES.md: {pid!r} is not a P-id")
            continue
        code = row.get("code", "")
        if not code.lower().startswith("none"):  # "none (...)": a rule no product code carries, said so
            if not _items(code):
                rep.problems.append(f"{pid}: names no code")
        for path in [] if code.lower().startswith("none") else _items(code):
            f = root / path
            if not f.is_file():
                rep.problems.append(f"{pid}: its code {path} does not exist")
            elif pid not in f.read_text(encoding="utf-8", errors="replace"):
                rep.problems.append(f"{pid}: its code {path} does not name it, so the map is one way only")
        checks = _items(row.get("checks", ""))
        if not checks:
            rep.problems.append(f"{pid}: checks nothing")
        for c in checks:
            if kind == "tla":
                name, _, cfg = c.partition("@")
                named_tla.add((cfg, name))
                cfg_path = root / "proofs" / "tla" / cfg
                if not cfg_path.is_file() or name not in read_cfg(cfg_path)[0]:
                    rep.problems.append(f"{pid}: {name} is missing from {cfg or 'its cfg'}")
                    verdict = FAILED
                    continue
                m = models.get((cfg, name))
                if m is None or not m.ok:
                    verdict = FAILED
            elif kind == "dafny":
                named_dfy.add(c)
                if c not in stated:
                    rep.problems.append(f"{pid}: no *_spec.dfy states lemma {c}")
                    verdict = FAILED
                elif c not in lemmas:
                    verdict = FAILED
            else:
                rep.problems.append(f"{pid}: kind {kind!r} is neither tla nor dafny")
                verdict = FAILED
        if verdict == PROVED and src != "owner":
            verdict = UNREVIEWED  # a property the owner has not stated (a proposal) is never proved
        said = row.get("verdict", "").strip("` ").lower()
        if said and said != verdict:
            rep.problems.append(f"{pid}: PROPERTIES.md says {said}, the checkers say {verdict}")
        rank = (PROVED, UNREVIEWED, FAILED)  # a P-id checked in two rows is as good as its worse one
        rep.properties[pid] = max(verdict, rep.properties.get(pid, PROVED), key=rank.index)
    for cfg, name in models:
        if (cfg, name) not in named_tla:
            rep.problems.append(f"{cfg}: {name} is checked but no P-id in PROPERTIES.md names it")
    for name in sorted(stated - named_dfy):
        rep.problems.append(f"lemma {name} is stated but no P-id in PROPERTIES.md names it")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="check_proofs", description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=".", help="the checkout whose proofs/ to check (default: .)")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--tla-jar", default=os.environ.get("TLA2TOOLS_JAR"))
    ap.add_argument("--dafny", default=os.environ.get("DAFNY"))
    ap.add_argument("--java", default=os.environ.get("JAVA", "java"))
    ap.add_argument("--timeout", type=float, default=900.0, help="seconds per checker run")
    ap.add_argument("--accepted", help="the statement digest the owner accepted")
    ap.add_argument("--review", help="a file (a PR body) whose '## Spec review' may accept the digest")
    ap.add_argument("--base", help="a git ref: statements unchanged against it need no accept")
    a = ap.parse_args(argv)
    review = Path(a.review).read_text(encoding="utf-8") if a.review else None
    rep = check(
        Path(a.root).resolve(),
        java=a.java,
        jar=a.tla_jar,
        dafny=a.dafny,
        timeout=a.timeout,
        accepted=a.accepted,
        review=review,
        base=a.base,
    )
    if a.json:
        print(json.dumps(asdict(rep), indent=2))
    else:
        for m in rep.models:
            print(f"TLC {m.cfg}: {m.result} ({m.distinct} distinct of bound {m.bound}, {m.generated} generated)")
        for f, said in rep.dafny.items():
            print(f"Dafny {f}: {said}")
        for pid, v in rep.properties.items():
            print(f"{pid}: {v}")
        for p in rep.problems:
            print(f"problem: {p}")
        print(f"statements {rep.digest}: {'accepted' if rep.accepted else 'not accepted'}")
        print(f"verdict: {rep.verdict}")
    return 0 if rep.verdict == PROVED else 1


if __name__ == "__main__":
    sys.exit(main())
