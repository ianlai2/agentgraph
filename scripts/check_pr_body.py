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
judges it (any judging input: `judges`) names each under `## Changes to what judges this PR` (F53); a diff
that cannot be read fails. Item 34 is answered pass with an isolation probe record on the default branch, or
inconclusive with the dogfood words and that the owner decides (`isolation`).

What it cannot observe: whether an answer is true; it reads the evidence as text and follows no link.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / ".github" / "pull_request_template.md"
ANSWERS = ("pass", "fail", "inconclusive", "n/a")
METRICS = ("Review comments", "CI failures by class", "Gate rejections", "Reverts", "Time and tokens per task")
SEP = " | Answer:"
PINNED_ITEMS = 35  # items 1 to 35, agentic-starter's canonical copy at its pinned commit
LOG = "docs/banned-patterns.md"
# F53: report.yml runs the default branch's copies (report-from-base), so a change to what judges a PR judges
# PRs only once it is on the default branch, never its own; a PR that changes one still names it here.
JUDGES_HEADING = "Changes to what judges this PR"
# The other vendor's second read of PR 11, row 1: what judges a PR is more than the judging scripts; the required
# CI steps run the tests and the harness the head holds. The third read, row 1 (class C, twice: the workflow keys,
# then `tests/__init__.py`, which pytest runs at collection): a protected set kept as a list misses a member. So
# the list is inverted. What does NOT judge is named: the default branch's product and the documents, by folder
# and kind. Every other file judges. A changed file that is in neither named class (not here, and not a known
# judging input below) is an error until it is classified, so a new kind of file is never judged by silence.
NOT_JUDGING_FILES = frozenset(
    {
        "README.md", "LICENSE", "agentgraph.py", "console.py", "demo.py", "notify.py", "serve.py", "Dockerfile",
        ".dockerignore", "fly.toml", "requirements.txt", "start-windows.bat", "agentgraph.env.example",
    }
)  # the default branch's product and its documents, at the root
NOT_JUDGING_DIRS = {  # folder: the kinds of file in it that do not judge (None: any)
    "openspec/": (".md", "/.gitkeep"),  # not its .yaml: `openspec/config.yaml` steers the openspec job
    "docs/": (".md",),
    "static/": None,
    "graph/agentgraph/": None,  # the runner stack's product package (its tests and scripts judge)
}
# the judging inputs known by name: with the files named above, every file is classified
JUDGING_DIRS = (
    ".github/", "scripts/", "tests/", "evidence/", "openspec/", "graph/", "features/", ".agents/", ".claude/",
    ".gemini/", "node_modules/", ".venv/", "proofs/",
)  # `graph/` past its product package: its tests, scripts, configuration and deploy files; `proofs/`, which the
# proofs job checks
JUDGING_FILES = frozenset(
    {
        ".gitignore", ".gitattributes", "pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg", "uv.toml", "uv.lock",
        ".python-version", "sitecustomize.py", "usercustomize.py", "conftest.py", "package.json", "package-lock.json",
        ".npmrc", ".yarnrc", "AGENTS.md", "CLAUDE.md",  # the rules table a repo test reads, and what points to it
    }
)
# Row 3 (checklist item 34): "ready" needs an isolated test gate, shown by a probe record on the default branch
ISOLATION_ITEM = 34
ISOLATION_RECORD = re.compile(r"\bevidence/isolation/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
RECORD_SCHEMA = "isolation-probe/1"
RECORD_KEYS = frozenset({"schema", "gate", "system", "commit", "canaries", "result"})
RECORD_SYSTEMS = frozenset({"linux", "windows", "macos"})
# The adversarial self-read, finding 5: a record's gate was read for its form only, so one record naming any gate
# made every later PR isolated. The gate must be the key of an entry the product lists as isolated, on the
# judge's own tree; with no such list there (the default branch today), no record counts.
GATE_LIST = "graph/agentgraph/core/orchestrator.py"
# The template's proof spec, a document that scripts/check_canonical.py reads (its pinned blob): it judges
PROOF_SPEC = "docs/proof-verification-spec.md"
GATE_KEY_FIELDS = ("backend", "version", "os", "image", "flags")  # GateEntry.key, in its order
DOGFOOD = "inconclusive (gate not isolated), accepted for dogfood"
OWNER_DECIDES = "the owner decides"
# The third read of PR 11, row 4: the Review section is checked on every body, not only on a readiness claim. A
# reviewer's vendor is read by these words; a co-author of the PR's commits that names none of them is refused,
# never taken as no agent (class C: what a list does not know is an error, not a pass).
REVIEW_HEADING = "Review"
VERDICTS = ("PASS", "FAIL", "PENDING")
VENDORS = {"anthropic": ("anthropic", "claude"), "openai": ("openai", "codex", "gpt"), "google": ("google", "gemini")}
OVERRIDE = "same vendor (override), cross-vendor review pending"
# The repository is public: no body links the agent session page that wrote it (the owner had them removed)
SESSION_PAGE = re.compile(r"claude\.ai/code/session_", re.I)
# Nor does it name a machine's system and version: "a run on Windows", "run from outside the container"
_SYSTEM = r"\b(?:windows|win|macos|mac os x?|os x|ubuntu|debian|fedora|linux)\s*\d+(?:\.\d+)*\b"
MACHINE_SYSTEM = re.compile(rf"{_SYSTEM}(?:\W+\w+){{0,3}}?\W+machines?\b|\bmachines?\b(?:\W+\w+){{0,3}}?\W+{_SYSTEM}", re.I)


def not_judging(path: str) -> bool:
    """Whether a file is named as not judging: the product and the documents (the third read, row 1). The one
    product file a judge reads, the list of isolated gates, judges (tests/repo/test_pr_body.py reads every path
    the judging scripts name), as does the one document a judge reads, the pinned copy of the proof spec."""
    if path == GATE_LIST:
        return False
    if path == PROOF_SPEC:
        return False
    if path in NOT_JUDGING_FILES:
        return True
    for folder, kinds in NOT_JUDGING_DIRS.items():
        if path.startswith(folder):
            return kinds is None or path.endswith(kinds)
    return False


def judges(path: str) -> bool:
    """Whether a file is a judging input: every file not named as not judging."""
    return not not_judging(path)


def classified(path: str) -> bool:
    """Whether a file is in a named class: named as not judging, or a known judging input."""
    return not_judging(path) or path.startswith(JUDGING_DIRS) or path in JUDGING_FILES or path == PROOF_SPEC


def visible(body: str) -> str:
    """The body as a reader sees it: an HTML comment, closed or not, answers nothing (row 7 of the first read)."""
    return re.sub(r"<!--.*?(?:-->|\Z)", "", body, flags=re.S)


def answer(body: str, n: int, template: Path = TEMPLATE) -> tuple[str, str] | None:
    """Item n's (answer, evidence) in the visible body, or None when it is not there exactly once."""
    item = items(template)[n - 1]
    found = [x.strip() for x in visible(body).splitlines() if x.strip().startswith(f"- {item}{SEP}")]
    if len(found) != 1:
        return None
    parts = fields(found[0][len(f"- {item}") :])
    if parts is None:
        return None
    return parts.get("answer", "").lower(), parts.get("evidence", "")


def fields(rest: str) -> dict[str, str] | None:
    """A checklist line's `| Key: value` fields, or None when it gives its answer or its evidence twice (the
    adversarial self-read: the last of two answers counted, while a reader sees the first)."""
    pairs = [(k.strip().lower(), v.strip()) for k, _, v in (p.partition(":") for p in rest.split("|")) if k.strip()]
    keys = [k for k, _ in pairs]
    if any(keys.count(k) > 1 for k in ("answer", "evidence")):
        return None
    return dict(pairs)


def gate_keys(root: Path) -> set[str]:
    """The key of each `GateEntry` in `ISOLATED_GATES` (GATE_LIST) on the tree at `root`; none when the file is
    not there or cannot be parsed. An entry not written as `GateEntry(...)` with its key's fields as plain strings
    is not read, so it only refuses more."""
    path = root / GATE_LIST
    if not path.is_file():
        return set()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return set()
    keys = set()
    for node in tree.body:
        target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0] if isinstance(node, ast.Assign) else None
        if not (isinstance(target, ast.Name) and target.id == "ISOLATED_GATES" and node.value is not None):
            continue
        for call in ast.walk(node.value):
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "GateEntry":
                kw = {k.arg: k.value for k in call.keywords}
                if all(isinstance(kw.get(f), ast.Constant) and isinstance(kw[f].value, str) for f in GATE_KEY_FIELDS):
                    keys.add(" | ".join(kw[f].value for f in GATE_KEY_FIELDS))
    return keys


def record_problem(path: Path, repo: Path | None = None) -> str | None:
    """Why an isolation probe record does not show an isolated gate, or None (the third read of PR 11, row 2: any
    file counted, `{}` among them). It is read whole: exactly its keys, its schema, the gate it is for, the
    system, the full commit it was taken at, and canaries that each ran and held. With `repo`, that commit must be
    one the repository holds (the adversarial self-read: a made-up commit of zeros counted), and the gate must be
    the key of an `ISOLATED_GATES` entry on that tree (finding 5: any name counted)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return f"is not readable JSON ({type(e).__name__})"
    if not isinstance(data, dict) or set(data) != RECORD_KEYS:
        return f"does not have exactly the keys {sorted(RECORD_KEYS)}"
    canaries = data["canaries"]
    checks = (
        (data["schema"] == RECORD_SCHEMA, f"is not schema {RECORD_SCHEMA}"),
        (isinstance(data["gate"], str) and data["gate"].strip() != "", "names no gate"),
        (data["system"] in RECORD_SYSTEMS, f"names no system of {sorted(RECORD_SYSTEMS)}"),
        (isinstance(data["commit"], str) and re.fullmatch(r"[0-9a-f]{40}", data["commit"]) is not None,
         "names no full commit it was taken at"),
        (isinstance(canaries, list) and canaries != [], "has no canary"),
        (data["result"] == "isolated", "does not say isolated"),
    )
    for ok, why in checks:
        if not ok:
            return why
    if repo is not None and not _is_commit(data["commit"], repo):
        return f"names a commit the repository does not hold: {data['commit'][:12]}"
    if repo is not None and data["gate"] not in gate_keys(repo):
        return f"names a gate that is not an ISOLATED_GATES entry in {GATE_LIST} on the judge's tree"
    for c in canaries:
        if not (isinstance(c, dict) and set(c) == {"name", "ran", "held"} and isinstance(c["name"], str) and c["name"].strip()):
            return "has a canary without exactly a name, whether it ran and whether it held"
        if c["ran"] is not True or c["held"] is not True:
            return f"has a canary that did not run and hold: {c['name']}"
    return None


def isolation(body: str, root: Path = ROOT, template: Path = TEMPLATE) -> tuple[str | None, str | None]:
    """Checklist item 34, as the other vendor's second read of PR 11 (row 3) has it: ("isolated", None) when the
    answer is pass and its evidence names an isolation probe record that is a file on the judge's own tree
    (the default branch), ("dogfood", None) when it is inconclusive and says it is DOGFOOD and that the owner
    decides, else (None, why). Free text is not evidence: the judge checks only that the record exists there."""
    got = answer(body, ISOLATION_ITEM, template)
    if got is None:
        return None, f"checklist item {ISOLATION_ITEM} is not answered exactly once, so the gate's isolation is unknown"
    ans, evidence = got
    if ans == "pass":
        records = [r for r in ISOLATION_RECORD.findall(evidence) if ".." not in r.split("/")]
        if not records:
            return None, (
                f"checklist item {ISOLATION_ITEM} answers pass, and its evidence names no isolation probe record"
                " (evidence/isolation/...) on the default branch"
            )
        bad = {r: why for r in records if (why := record_problem(root / r, root))}
        if bad:
            return None, "; ".join(f"the isolation record {r} {why}" for r, why in sorted(bad.items()))
        return "isolated", None
    if ans == "inconclusive" and DOGFOOD in evidence and OWNER_DECIDES in evidence:
        return "dogfood", None
    return None, (
        f"checklist item {ISOLATION_ITEM}: answer pass with an isolation probe record (evidence/isolation/...), or"
        f" inconclusive with '{DOGFOOD}' and '{OWNER_DECIDES}'"
    )


def vendors_named(text: str) -> set[str]:
    """The vendors a text names, by the words in VENDORS."""
    low = text.lower()
    return {v for v, words in VENDORS.items() if any(re.search(rf"\b{w}", low) for w in words)}


def implementers(coauthors: list[str], people: list[str] = ()) -> tuple[set[str], list[str]]:
    """The vendors of the agents that wrote the PR's commits, and each co-author that names no vendor. `people`
    are the commits' authors and committers: a vendor they name implemented too (the adversarial self-read: an
    agent's commit with no trailer); one that names none is a person, as the owner's own commits are. The check
    reads what the commits say; a commit that lies about who wrote it is not caught here."""
    found: set[str] = set().union(*(vendors_named(p) for p in people))
    unknown = []
    for who in coauthors:
        named = vendors_named(who)
        found |= named
        unknown += [] if named else [who]
    return found, unknown


def review(body: str) -> tuple[str, str, str] | None:
    """The Review section's (vendor, verdict, commit read), each field there once, or None."""
    section = _section(visible(body), REVIEW_HEADING)
    if section is None:
        return None
    lines = [x.strip() for x in section.splitlines()]
    got = []
    for field in ("- Reviewing vendor:", "- Verdict (PASS/FAIL):", "- Head SHA:"):
        found = [x[len(field) :].strip() for x in lines if x.startswith(field)]
        if len(found) != 1:
            return None
        got.append(found[0])
    return got[0], got[1], got[2]


def review_problems(
    body: str, implementers: set[str] | None = None, in_pr: Callable[[str], bool] | None = None
) -> list[str]:
    """What is wrong with the Review section (the third read of PR 11, row 4): a vendor, one, and not one that
    wrote the PR's commits (or the template's same-vendor override, whose verdict is PENDING); a verdict of
    VERDICTS; the full commit read, which is the PR's."""
    got = review(body)
    if got is None:
        return [f"the {REVIEW_HEADING} section, with its vendor, verdict and head SHA each once, is missing"]
    vendor, verdict, sha = got
    out = []
    word = re.match(r"(PASS|FAIL|PENDING)\b", verdict)
    if word is None:
        out.append(f"the {REVIEW_HEADING} verdict is not one of {', '.join(VERDICTS)}: {verdict[:40]!r}")
    if vendor == OVERRIDE:
        if word is not None and word[1] != "PENDING":
            out.append(f"the {REVIEW_HEADING} is a same-vendor override, so its verdict is PENDING")
    elif len(named := vendors_named(vendor)) != 1:
        out.append(f"the {REVIEW_HEADING} names {len(named)} vendors, not one: {vendor[:60]!r}")
    elif named & (implementers or set()):
        out.append(f"the {REVIEW_HEADING} vendor wrote the PR's commits; a different vendor reviews")
    commit = re.match(r"([0-9a-f]{40})\b", sha)
    if commit is None:
        out.append(f"the {REVIEW_HEADING} names no full commit it read: {sha[:40]!r}")
    elif in_pr is not None and not in_pr(commit[1]):
        out.append(f"the {REVIEW_HEADING} read {commit[1][:12]}, which is not a commit of this PR")
    return out


def items(template: Path = TEMPLATE) -> list[str]:
    """The checklist items, in order, from the template."""
    lines = template.read_text(encoding="utf-8").splitlines()
    return [line[2 : line.index(SEP)] for line in lines if line.startswith("- ") and SEP in line]


def _section(body: str, title: str) -> str | None:
    m = re.search(rf"^##\s+{re.escape(title)}\s*$(.*?)(?=^##\s|\Z)", body, re.M | re.S)
    return None if m is None else re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)


def problems(
    body: str,
    template: Path = TEMPLATE,
    log_changed: bool = False,
    judges_changed: list[str] | None = None,
    unclassified: list[str] | None = None,
    implementers: set[str] | None = None,
    in_pr: Callable[[str], bool] | None = None,
) -> list[str]:
    out = review_problems(body, implementers, in_pr)
    out += [
        f"`{f}` is neither named as not judging nor a known judging input: classify it in scripts/check_pr_body.py"
        for f in unclassified or []
    ]
    body = visible(body)  # row 7: what no reader sees answers nothing
    lines = [line.strip() for line in body.splitlines()]
    checklist = items(template)
    if len(checklist) < PINNED_ITEMS:  # codex's whole-PR read of PR 5, row 3.6: no items read is no check
        out.append(
            f"the template's checklist was not read whole: {len(checklist)} items, fewer than the pinned"
            f" canonical copy's {PINNED_ITEMS}; nothing can pass against it"
        )
    for n, item in enumerate(checklist, 1):
        answered = [x for x in lines if x.startswith(f"- {item}{SEP}")]
        if len(answered) > 1:  # which one counts is not for the reader to guess
            out.append(f"checklist item {n} is answered {len(answered)} times; answer it once: {item}")
            continue
        line = answered[0] if answered else None
        if line is None:
            head = item[:40]
            if any(x.startswith("- ") and head in x for x in lines):
                out.append(f"checklist item {n} is reworded (keep its wording, then `{SEP} ...`): {item}")
            else:
                out.append(f"checklist item {n} is missing (keep its wording): {item}")
            continue
        parts = fields(line[len(f"- {item}") :])
        if parts is None:
            out.append(f"checklist item {n} gives its answer or its evidence twice; give each once: {item}")
        elif parts.get("answer", "").lower() not in ANSWERS:
            out.append(f"checklist item {n} is not answered with one of {', '.join(ANSWERS)}: {item}")
        elif not parts.get("evidence"):
            out.append(f"checklist item {n} has no evidence (a link, a test id, or for n/a the reason): {item}")
        elif n == ISOLATION_ITEM and (why := isolation(body, template=template)[1]):
            out.append(why)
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


def changed(base: str, head: str, cwd: Path = ROOT) -> list[str]:
    """The files the PR changes against its base; raises if git cannot say."""
    r = subprocess.run(["git", "diff", "--no-renames", "--name-only", "-z", f"{base}...{head}"], cwd=cwd, capture_output=True, check=True)
    return [name for name in r.stdout.decode("utf-8").split("\0") if name]  # row 8: -z names are never quoted


def coauthors(base: str, head: str, cwd: Path = ROOT) -> list[str]:
    """The co-authors the PR's commits name in their trailers."""
    fmt = "%(trailers:key=Co-authored-by,valueonly,separator=%x00)%x00"
    out = subprocess.run(["git", "-C", str(cwd), "log", f"--format={fmt}", f"{base}..{head}"], capture_output=True, check=True)
    return [x.strip() for x in out.stdout.decode("utf-8").split("\0") if x.strip()]


def people(base: str, head: str, cwd: Path = ROOT) -> list[str]:
    """The authors and committers of the PR's commits, merges included."""
    fmt = "%an <%ae>%x00%cn <%ce>%x00"
    out = subprocess.run(["git", "-C", str(cwd), "log", f"--format={fmt}", f"{base}..{head}"], capture_output=True, check=True)
    return sorted({x.strip() for x in out.stdout.decode("utf-8").split("\0") if x.strip()})


def _is_commit(sha: str, cwd: Path) -> bool:
    return subprocess.run(["git", "-C", str(cwd), "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True).returncode == 0


def _ancestor(sha: str, of: str, cwd: Path = ROOT) -> bool:
    return subprocess.run(["git", "-C", str(cwd), "merge-base", "--is-ancestor", sha, of], capture_output=True).returncode == 0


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
    whose, in_pr = set(), None
    if base and head:
        try:
            whose, unknown = implementers(coauthors(base, head), people(base, head))
        except (OSError, subprocess.CalledProcessError) as e:
            print(f"pr body: cannot read the PR's commits ({type(e).__name__})", file=sys.stderr)
            return 1
        if unknown:
            print(f"pr body: a co-author names no vendor of {sorted(VENDORS)}: {unknown[0][:60]!r}", file=sys.stderr)
            return 1

        def in_pr(sha: str) -> bool:
            return _ancestor(sha, head) and not _ancestor(sha, base)

    found = problems(
        body,
        log_changed=LOG in files,
        judges_changed=sorted(f for f in files if judges(f)),
        unclassified=sorted(f for f in files if not classified(f)),
        implementers=whose,
        in_pr=in_pr,
    )
    for p in found:
        print(f"pr body: {p}", file=sys.stderr)
    print("pr body: ok" if not found else f"pr body: {len(found)} problem(s)", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
