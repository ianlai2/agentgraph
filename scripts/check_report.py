"""A PR report may say "Ready to merge: yes" only beside a green CI run of the PR's head, every job in it (C46).

Every PR push runs every job; a run missing any of them (cancelled, skipped after a docs-only push, or from
before the change) does not count. The jobs are ci.yml's at the run's commit, and that ci.yml must meet the
judge's own minimum (MINIMUM: on this branch, its two Linux jobs; the runner work raises it to its own jobs,
the Windows leg among them), so a head cannot lower the standard it is judged by. The report
names the run on a line `Full CI: run <id> ...`. In CI (the `report` job) this script reads the PR body
from the event, then asks the GitHub API for that run and its jobs: it must be for the PR's head commit,
have concluded `success`, and have every job of ci.yml at that commit green. A report that says "ready" without such
a run fails the check. Without a token (locally) it checks only that the line is there. Only the PR body
is checked: a "ready" in a comment is not.

The jobs are read from ci.yml at the run's head commit, and the head must contain the tip of its base branch
(BASE_REF, read at check time; codex round 13, row 1): then the merge ref a pull-request run ran is the head's
tree, so that ci.yml is the workflow that ran.

    python scripts/check_report.py body.md            # offline: the line is there
    (CI) python scripts/check_report.py --online      # PR_BODY, HEAD_SHA, GITHUB_REPOSITORY and
                                                      # GITHUB_TOKEN must be set; the run is checked
"""

from __future__ import annotations

import datetime
import hashlib
import importlib.util
import itertools
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
import urllib.parse
import urllib.request
from pathlib import Path

_spec = importlib.util.spec_from_file_location("check_pr_body", Path(__file__).resolve().parent / "check_pr_body.py")
assert _spec and _spec.loader
check_pr_body = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_pr_body)
ROOT = Path(__file__).resolve().parents[1]

# Only a verdict line counts, at the start of a line, and the last one wins (C49): prose that quotes
# the phrase is not a verdict. A run is cited the same way, and exactly one run may be cited.
# Any line a reader takes for a verdict: after markup (quote, list, heading, emphasis, an HTML tag), it begins
# with the phrase. The body holds exactly one, so no reader sees a verdict the check did not read.
VERDICT_LIKE = re.compile(r"^[ \t>*_#-]*(?:<[^>\n]*>[ \t*_]*)*ready to merge\b", re.IGNORECASE | re.MULTILINE)
VERDICT = re.compile(r"^[*_ \t]*ready to merge:[*_ \t]*(yes|no)\b", re.IGNORECASE | re.MULTILINE)
RUN = re.compile(r"^[*_ \t]*full CI:[*_ \t]*run\s+(\d+)", re.IGNORECASE | re.MULTILINE)
RUN_LINE = re.compile(r"^[*_ \t]*full CI:[*_ \t]*run\s+(\d+).*$", re.IGNORECASE | re.MULTILINE)
# C85 (checklist item 26): a green that needed a re-run is not proof unless the line citing it names the
# attempt and the flake's Corrections id (`attempt 2 ... C85`). check_claims.py applies the same rule.
WORKFLOW = ".github/workflows/ci.yml"
# Every job of ci.yml at the run's commit is required, read from the file at that commit (codex round 11,
# row 1), `changes` included: the other vendor's second read of PR 11, row 5, made a check job named `changes`
# with `if: false`, and the exemption by name hid it; no job is exempt, by name or otherwise (the stack's `changes`
# job always runs, so requiring it costs nothing), but for the `changes` jobs of earlier revisions of ci.yml, whose
# run steps had no names: one of those is not required only when its whole content, as read_workflow reads it, is
# one of these (sha256 of its JSON with keys sorted), so a job named `changes` that holds anything else is
# required like every job. A required job counts as run only when
# every one of its checking steps, its named `run` steps, ran and succeeded (checklist item 31): a job whose
# set-up ran and whose checks were skipped by a step-level condition is "not run". A required job with no
# named run step is refused: nothing would show it checked anything.
KNOWN_CHANGES = frozenset(
    {
        "01182d3cfc9c6298b16d57437bf5355856d6cfa0c9072179c902eee64ecc66a1",  # tests/repo/fixtures/ci-history/06-09
        "7a9cff4939a7f9b95e97986e6360b2dfca5cfb238953794c929a3f42fe75f582",  # 05
        "8745e5549f82dc3eff3f843e7a5b452474504f2f32f58e1c7395425b26ec6050",  # earlier revisions on the stack
        "8e79f5586814abf1b2015b5687149d283a321d10227a7af116838b049a3edacd",
        "8207b88829d03bac0e69b30cff87ff3bdec77c6f5bc15084fc8977c211014d2b",
    }
)
# Actions that only set a job up (or keep its evidence): the only ones a step may use unnamed. Any other
# action may check something, so it is named and counted as a checking step (row 3.4).
SETUP_ACTIONS = frozenset({"actions/checkout", "astral-sh/setup-uv", "actions/setup-node", "actions/setup-python", "actions/cache", "actions/upload-artifact"})
COMMIT = re.compile(r"[0-9a-f]{40}")
Need = Mapping[str, "tuple[str, ...]"]  # required job name -> its checking steps


class WorkflowError(ValueError):
    """A workflow this reader cannot read exactly; whoever asked for its jobs refuses (fails closed)."""


_KEY = re.compile(r"(-\s+)?([A-Za-z_][\w-]*):(?:\s+(.*))?")
_MATRIX_REF = re.compile(r"\$\{\{\s*matrix\.([\w-]+)\s*\}\}")


def _value(raw: str | None, where: str) -> str:
    """A plain or simply quoted scalar, its comment dropped; anything else this reader refuses."""
    v = (raw or "").strip()
    if v.startswith(("'", '"')):
        end = v.find(v[0], 1)
        rest = v[end + 1 :].strip() if end > 0 else "?"
        if end < 0 or (rest and not rest.startswith("#")) or "\\" in v[:end] or v[end + 1 : end + 2] == v[0]:
            raise WorkflowError(f"{where}: a quoted value this reader does not read: {v!r}")
        return v[1:end]
    v = re.sub(r"\s#.*$", "", v).strip()
    if v.startswith(("&", "*", "!", "{", "|", ">", "<<")):
        raise WorkflowError(f"{where}: an anchor, alias, tag, mapping or block value: {v!r}")
    return v


def _run_opens_block(value: str | None, where: str) -> bool:
    """Codex round 13, rows 2 and 3: a `run` value is read exactly or refused. `|` alone opens a block, read
    whole; a plain command is one line; any other block style, a comment after `|`, or nothing, fails; and
    (round 14, row 2) a quoted plain value or a backslash in one fails, since the checks read text."""
    v = (value or "").strip()
    if v == "|":
        return True
    if not v or v[0] in "|>":
        raise WorkflowError(f"{where}: a run header this reader does not read exactly: {v!r}")
    if v[0] in "'\"" or "\\" in v:  # codex round 14, row 2: the checks read the text, never a decoded value
        raise WorkflowError(f"{where}: a quoted run value or an escape in one, read as text, not decoded: {v!r}")
    return False


# The other vendor's two reads of PR 11 found a workflow form the reader passed over twice (a flow-style step
# list; a quoted top-level key `"env":` the key regex never saw, which let BASH_ENV in). By the twice rule the
# fix is one check at the highest layer: every line of a workflow must fit this positive grammar, and any line
# outside it is an error. The grammar is block-style YAML with nothing else: printable ASCII and newlines only;
# two-space indents; unquoted keys (`key:` or `key: value`); a list item `- ` holding a value or a mapping; a
# value that is plain, single-quoted, double-quoted with no escape, a flat flow list of plain values, or a
# block scalar (`|`, `|-`, `>`, `>-`) read as YAML reads it; comments on their own line or after a value. No
# anchor, alias, tag, flow mapping, document marker, directive, duplicate key, tab, trailing space, or plain
# value YAML would read as anything but a string, `true`, `false` or a plain integer (so `3.10` is refused,
# not read as 3.1). read_workflow gives the whole workflow as a YAML parser does, or refuses;
# tests/repo/test_check_report.py proves that on every revision of ci.yml and on variants of the same meaning.
_WF_KEY = re.compile(r"([A-Za-z_][A-Za-z0-9_-]*):(?:( .*))?")
_BLOCK_HEADERS = ("|", "|-", ">", ">-")
# What YAML 1.1 (PyYAML, and what workflows were written against) reads as a non-string from a plain value
_YAML_TYPED = re.compile(
    r"yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|Off|OFF"  # bool
    r"|~|null|Null|NULL"  # null
    r"|[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*)|[-+]?0x[0-9a-fA-F_]+|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+"  # int
    r"|[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?"  # float
    r"|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)"
    r"|[0-9][0-9][0-9][0-9]-[0-9][0-9]?-[0-9][0-9]?(?:(?:[Tt]|[ \t]+)[0-9][0-9]?:[0-9][0-9]:[0-9][0-9](?:\.[0-9]*)?"
    r"(?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9][0-9])?))?)?"  # timestamp
    r"|[-+]?[0-9]+[eE][-+]?[0-9]+|0o[0-7]+|\.(?:inf|Inf|INF|nan|NaN|NAN)"  # YAML 1.2's numbers, read by other parsers
    r"|<<|="  # merge, value
)


class _WfLines:
    def __init__(self, text: str) -> None:
        if bad := re.search(r"[^\n\x20-\x7e]", text):
            n = text.count("\n", 0, bad.start()) + 1
            raise WorkflowError(f"line {n}: a character this reader does not read ({bad.group()!r}): only printable ASCII and newlines")
        self.raw = text.split("\n")
        for n, line in enumerate(self.raw, 1):
            if line != line.rstrip(" "):
                raise WorkflowError(f"line {n}: a trailing space")
        self.i = 0

    def peek(self) -> tuple[int, int, str] | None:
        """The next line that is not blank or a comment: (line number, indent, text)."""
        while self.i < len(self.raw):
            line = self.raw[self.i]
            if line.strip() and not line.lstrip(" ").startswith("#"):
                return self.i + 1, len(line) - len(line.lstrip(" ")), line.strip()
            self.i += 1
        return None


def _wf_scalar(v: str, where: str) -> object:
    """A plain, single-quoted or simply double-quoted value, with an optional comment after it."""
    if v[0] in "'\"":
        q, i, parts = v[0], 1, []
        while True:
            j = v.find(q, i)
            if j < 0:
                raise WorkflowError(f"{where}: a quoted value that does not end on its line: {v!r}")
            parts.append(v[i:j])
            if q == "'" and v[j + 1 : j + 2] == "'":
                parts.append("'")
                i = j + 2
                continue
            break
        s, rest = "".join(parts), v[j + 1 :]
        if q == '"' and "\\" in s:
            raise WorkflowError(f"{where}: an escape in a double-quoted value: {v!r}")
        if rest and not re.fullmatch(r" +#.*", rest):
            raise WorkflowError(f"{where}: text after a quoted value: {v!r}")
        return s
    s = re.sub(r" +#.*$", "", v)
    if s[0] in "-?:,[]{}#&*!|>%@`" or ": " in s or s.endswith(":"):
        raise WorkflowError(f"{where}: a value this reader does not read as plain text: {v!r}")
    if s in ("true", "false"):
        return s == "true"
    if re.fullmatch(r"0|[1-9][0-9]*", s):
        return int(s)
    if _YAML_TYPED.fullmatch(s):
        raise WorkflowError(f"{where}: a plain value YAML reads as something other than text ({s!r}): quote it")
    return s


def _wf_flow_list(v: str, where: str) -> list:
    m = re.fullmatch(r"\[([^\[\]{}'\"#]*)\](?: +#.*)?", v)
    if not m:
        raise WorkflowError(f"{where}: a flow value this reader does not read: {v!r}")
    if not m[1].strip():
        return []
    items = [x.strip() for x in m[1].split(",")]
    if not all(items):
        raise WorkflowError(f"{where}: an empty item in a flow list: {v!r}")
    return [_wf_scalar(x, where) for x in items]


def _wf_block(lines: _WfLines, parent: int, header: str, where: str) -> str:
    """A block scalar after a key at indent `parent`, read as YAML reads it (keep, strip and folding rules)."""
    start, raw = lines.i, lines.raw
    first = next((k for k in range(start, len(raw)) if raw[k].strip()), None)
    ci = len(raw[first]) - len(raw[first].lstrip(" ")) if first is not None else 0
    if first is None or ci <= parent:
        return ""
    if any(raw[k] for k in range(start, first)):
        raise WorkflowError(f"{where}: spaces on a blank line before a block's first line")
    body, k = [], start
    while k < len(raw) and (not raw[k].strip() or len(raw[k]) - len(raw[k].lstrip(" ")) >= ci):
        body.append(raw[k][ci:])
        k += 1
    lines.i = k
    while body and not body[-1]:
        body.pop()
    if header[0] == ">":
        if any(x.startswith(" ") for x in body):
            raise WorkflowError(f"{where}: a folded block with a more-indented line")
        out, gap = "", 0
        for x in body:
            if not x:
                gap += 1
                continue
            out += ("\n" * gap if gap else " ") + x if out else x
            gap = 0
        text = out
    else:
        text = "\n".join(body)
    return text if header.endswith("-") or not text else text + "\n"


def _wf_value(lines: _WfLines, ind: int, rest: str | None, where: str) -> object:
    v = (rest or "").strip()
    if not v or v.startswith("#"):
        nxt = lines.peek()
        if nxt is None or nxt[1] <= ind:
            return None
        if nxt[1] != ind + 2:
            raise WorkflowError(f"line {nxt[0]}: indented {nxt[1]}, not {ind + 2} under its key")
        return _wf_seq(lines, ind + 2) if nxt[2].startswith("-") else _wf_map(lines, ind + 2)
    if v in _BLOCK_HEADERS:
        return _wf_block(lines, ind, v, where)
    if v[0] in "|>":
        raise WorkflowError(f"{where}: a block header this reader does not read: {v!r}")
    if v[0] == "[":
        return _wf_flow_list(v, where)
    return _wf_scalar(v, where)


def _wf_map(lines: _WfLines, ind: int, first: tuple[str, str | None, int] | None = None) -> dict:
    out: dict = {}
    if first is not None:
        key, rest, n = first
        out[key] = _wf_value(lines, ind, rest, f"line {n}")
    while (nxt := lines.peek()) is not None:
        n, i, s = nxt
        if i < ind:
            break
        if i > ind:
            raise WorkflowError(f"line {n}: indented {i}, more than its mapping's {ind}")
        m = _WF_KEY.fullmatch(s)
        if not m:
            raise WorkflowError(f"line {n}: not an unquoted `key:` or `key: value` line: {s!r}")
        if m[1] in out:
            raise WorkflowError(f"line {n}: the key {m[1]!r} twice")
        if m[1] != "on" and _YAML_TYPED.fullmatch(m[1]):
            raise WorkflowError(f"line {n}: a key YAML reads as something other than text: {m[1]!r}")
        lines.i += 1
        out[m[1]] = _wf_value(lines, ind, m[2], f"line {n}")
    return out


def _wf_seq(lines: _WfLines, ind: int) -> list:
    out: list = []
    while (nxt := lines.peek()) is not None:
        n, i, s = nxt
        if i < ind:
            break
        if i > ind or not s.startswith("- ") or s[2:3] == " ":
            raise WorkflowError(f"line {n}: not a `- ` list item at indent {ind}: {s!r}")
        lines.i += 1
        item = s[2:]
        if m := _WF_KEY.fullmatch(item):
            if m[1] != "on" and _YAML_TYPED.fullmatch(m[1]):
                raise WorkflowError(f"line {n}: a key YAML reads as something other than text: {m[1]!r}")
            out.append(_wf_map(lines, ind + 2, (m[1], m[2], n)))
        elif item[0] in "-[{|>":
            raise WorkflowError(f"line {n}: a list item this reader does not read: {s!r}")
        else:
            out.append(_wf_scalar(item, f"line {n}"))
    return out


def read_workflow(text: str) -> dict:
    """The whole workflow, every line read by the grammar above, as a YAML parser reads it (with `on` kept as
    the key GitHub reads, not YAML 1.1's true); anything outside the grammar raises WorkflowError."""
    lines = _WfLines(text)
    tree = _wf_map(lines, 0)
    if (nxt := lines.peek()) is not None:
        raise WorkflowError(f"line {nxt[0]}: a line this reader does not read: {nxt[2]!r}")
    if not tree:
        raise WorkflowError("no workflow and no jobs: nothing but blank lines and comments")
    return tree


def parse_jobs(text: str) -> dict[str, dict]:
    """Each job of a workflow by id: its `name`, its matrix and its steps (each a dict of its keys, a block
    `run` read whole). Reads the block layout GitHub workflows here use (two-space indents) and refuses
    anything else, so a job can never go unseen."""
    read_workflow(text)  # every line fits the grammar, or nothing is read (the twice rule, class A)
    return _read_jobs(text)


def _read_jobs(text: str) -> dict[str, dict]:
    """parse_jobs's own reading of the jobs, line by line, which refuses on its own what it does not read (the
    first read of PR 11, row 2): a second layer under the grammar, tested on its own."""
    jobs: dict[str, dict] = {}
    job: dict = {}
    in_jobs, section, key8, step, block, one_line, nest, plain = False, "", "", None, None, False, None, None
    nkey: str | None = None
    literal = False
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        ind, body, where = len(raw) - len(raw.lstrip(" ")), raw.strip(), f"line {n}"
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise WorkflowError(f"{where}: a tab in the indent")
        if ind == 0:
            in_jobs = body == "jobs:"
            continue
        if not in_jobs:
            continue
        if block is not None and ind > 8:  # a block `run`: its lines, read whole (the lint reads them)
            if "\\" in body[:-1]:  # round 14, row 2: only a line's last character may be one (a continuation)
                raise WorkflowError(f"{where}: an escape in a run block, read as text, not decoded: {body!r}")
            block["run"] += body + "\n"
            continue
        if one_line and ind > 8:
            raise WorkflowError(f"{where}: a run command that goes on past its line: {body!r}")
        block, one_line = None, False
        m = _KEY.fullmatch(body)
        if ind == 2:
            if not m or m[1] or m[3]:
                raise WorkflowError(f"{where}: not a job id: {body!r}")
            if m[2] in jobs:  # the other vendor's read of PR 11, row 2: YAML keeps one, so which is unknown
                raise WorkflowError(f"{where}: the job id {m[2]!r} twice")
            job = jobs[m[2]] = {"name": None, "matrix": {}, "steps": [], "keys": {}}
            section, step = "", None
        elif ind == 4:
            if not m or m[1]:
                raise WorkflowError(f"{where}: not a job key: {body!r}")
            section = m[2]
            if section in job["keys"]:
                raise WorkflowError(f"{where}: the job key {section!r} twice")
            job["keys"][section] = m[3]
            if section == "steps" and m[3] is not None:
                raise WorkflowError(f"{where}: a step list that is not in block form: {body!r}")
            if section == "name":
                job["name"] = _value(m[3], where)
        elif section == "strategy" and ind == 6:
            if not m or m[1] or (m[2] == "matrix") != (m[3] is None):
                raise WorkflowError(f"{where}: a strategy this reader does not read: {body!r}")
            key8 = "" if m[2] == "matrix" else "-"
        elif section == "strategy" and key8 != "-" and ind == 8:
            if not m or m[1] or m[2] in ("include", "exclude"):
                raise WorkflowError(f"{where}: a matrix this reader does not read: {body!r}")
            key8, vals = m[2], m[3]
            if vals is not None:
                lst = re.fullmatch(r"\[([^\[\]{}]*)\]", _value(vals, where))
                if not lst:
                    raise WorkflowError(f"{where}: a matrix value that is not a flat list: {vals!r}")
                job["matrix"][key8] = [_value(v, where) for v in lst[1].split(",")]
            else:
                job["matrix"][key8] = []
        elif section == "strategy" and key8 not in ("", "-") and ind == 10 and body.startswith("- "):
            job["matrix"][key8].append(_value(body[2:], where))
        elif section == "steps" and ind == 6:
            nest = plain = None
            if not body.startswith("- "):
                raise WorkflowError(f"{where}: a step that is not a list item: {body!r}")
            step = {}
            job["steps"].append(step)
            if m and m[1]:
                step[m[2]] = m[3]
                if m[2] == "run":
                    block, one_line = (step, False) if _run_opens_block(m[3], where) else (None, True)
                    step["run"] = "" if block is not None else m[3]
            elif not m:
                raise WorkflowError(f"{where}: a step this reader does not read: {body!r}")
        elif section == "steps" and ind == 8 and step is not None:
            if not m or m[1] or m[2] in step:
                raise WorkflowError(f"{where}: a step key this reader does not read: {body!r}")
            step[m[2]] = m[3]
            nest = nkey = None
            plain = m[2] if m[2] != "run" and m[3] and m[3][0] not in "'\"|>&*!{[" else None
            if m[3] is None and m[2] in ("with", "env"):  # a mapping of plain values, read one level down
                nest = step[m[2]] = {}
            elif m[3] is None and m[2] != "run":  # a `run` with no header is refused by the run header check
                raise WorkflowError(f"{where}: a step key with no value this reader does not read: {body!r}")
            if m[2] == "run":
                block, one_line = (step, False) if _run_opens_block(m[3], where) else (None, True)
                step["run"] = "" if block is not None else m[3]
        elif section == "steps" and ind > 8 and step is not None and plain and not re.search(r": |^[-#?]| #|:$", body):
            step[plain] += " " + body  # a plain value folded onto the next line, as YAML reads it
        elif section == "steps" and ind > 10 and nest is not None and nkey is not None:
            nest[nkey] += ("\n" if literal else " ") + body if nest[nkey] else body  # a block value, as text
        elif section == "steps" and ind == 10 and nest is not None:
            if not m or m[1] or m[3] is None or m[2] in nest:
                raise WorkflowError(f"{where}: a value this reader does not read: {body!r}")
            nest[m[2]], nkey = _value(m[3], where), None
            if m[3] in ("|", "|-", ">", ">-"):  # a block value: literal keeps its lines, folded joins them
                nest[m[2]], nkey, literal = "", m[2], m[3].startswith("|")
        elif section == "steps":  # row 2: anything else under `steps` is an error, never passed over
            raise WorkflowError(f"{where}: a line under steps this reader does not read: {body!r}")
    return jobs


def workflow_jobs(text: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """(job id, the name GitHub lists it by, its named `run` steps) for each job of a workflow, matrix jobs
    once per combination; proven against a YAML parser over every revision of ci.yml
    (tests/repo/test_check_report.py)."""
    out = []
    for job_id, j in parse_jobs(text).items():
        named = tuple(_value(s["name"], job_id) for s in j["steps"] if "name" in s and ("run" in s or "uses" in s))
        combos = [dict(zip(j["matrix"], vals, strict=True)) for vals in itertools.product(*j["matrix"].values())]
        for combo in combos:
            shown = j["name"] or job_id
            if combo and j["name"] is None:
                shown = f"{job_id} ({', '.join(combo.values())})"
            elif combo and not _MATRIX_REF.search(shown):
                raise WorkflowError(f"job {job_id!r}: a matrix job whose name names no matrix value")
            elif not combo and _MATRIX_REF.search(shown):
                raise WorkflowError(f"job {job_id!r}: a name that names a matrix it does not have")
            shown = _MATRIX_REF.sub(lambda r, c=combo: c[r[1]], shown)
            if "${{" in shown:
                raise WorkflowError(f"job {job_id!r}: a name with an expression this reader does not read")
            out.append((job_id, shown, named))
    return out


def name_problems(text: str, only: frozenset[str] | None = None) -> list[str]:
    """Codex round 12, rows 1, 2 and 5: what the name-keyed lookups assume. Job names (as GitHub lists them)
    are unique; within a job (each in `only`, or every one), step names are unique and every run step is
    named, so a skipped check can never hide behind a green one of the same name or go unlisted."""
    shown = [name for _, name, _ in workflow_jobs(text)]
    out = [f"two jobs share the name {n!r}" for n in sorted({n for n in shown if shown.count(n) > 1})]
    for job_id, j in parse_jobs(text).items():
        if only is not None and job_id not in only:
            continue
        names = [_value(st["name"], job_id) for st in j["steps"] if "name" in st]
        out += [f"two steps of job {job_id!r} share the name {n!r}" for n in sorted({n for n in names if names.count(n) > 1})]
        if any("run" in st and "name" not in st for st in j["steps"]):
            out.append(f"a run step with no name in job {job_id!r}")
        for st in j["steps"]:  # codex's whole-PR read of PR 5, row 3.4: a checking action is named, so counted
            action = _value(st["uses"], job_id).split("@")[0] if "uses" in st and "name" not in st else None
            if action is not None and action not in SETUP_ACTIONS:
                out.append(f"job {job_id!r}: an unnamed `uses:` step that is not a set-up action ({action}): name it, so it counts as a check")
    return out


def required_jobs(text: str) -> dict[str, tuple[str, ...]]:
    """The jobs a green run of this workflow must have run, each with its checking steps. A workflow whose
    names do not key one job or step each is refused: the lookups below would be unsound on it."""
    jobs = read_workflow(text).get("jobs")
    exempt = {
        job_id
        for job_id, body in (jobs.items() if isinstance(jobs, dict) else [])
        if job_id == "changes" and hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() in KNOWN_CHANGES
    }
    if bad := name_problems(text, frozenset(parse_jobs(text)) - exempt):
        raise WorkflowError(f"{'; '.join(bad)}: jobs and steps are checked by name (scripts/lint_workflows.py)")
    need = {name: steps for job_id, name, steps in workflow_jobs(text) if job_id not in exempt}
    if not need or not all(need.values()):
        raise WorkflowError(f"a required job with no named checking step: {sorted(n for n, s in need.items() if not s)}")
    return need


# The other vendor's whole read of PR 11, row 1: the jobs a green run needed came only from the head's ci.yml,
# so a head that made its CI one `echo ok` step stood behind "ready". The judge runs from the default branch
# (report-from-base) and holds the least CI it accepts: each job here, by id, exactly as read_workflow reads it
# (every key and nested value: runner, limit, shell, steps in order), and no workflow-level `env` or `defaults`,
# so nothing changes how a step runs. A head may add jobs of its own; it can make none of these weaker. This is
# the whole CI of report-from-base: the judges on Linux and (the second read, row 4) on Windows, the live check
# of the checklist copy, and OpenSpec. The runner work raises it to its own jobs; like every change to a judge,
# that counts once it is on the default branch.
MINIMUM: dict[str, dict] = (
    {'judges': {'runs-on': 'ubuntu-latest',
                'timeout-minutes': 10,
                'steps': [{'uses': 'actions/checkout@v4', 'with': {'fetch-depth': 0}},
                          {'uses': 'astral-sh/setup-uv@v6', 'with': {'python-version': '3.12'}},
                          {'name': "the judging scripts, the report workflow's guard and the workflow lint",
                           'run': 'uv run --no-project --with pytest==9.2.0 --with pyyaml==6.0.2 pytest -q -p '
                                  'no:cacheprovider tests/repo'},
                          {'name': "the judging scripts' mutants, each counted only by an assertion (checklist item "
                                   '35)',
                           'run': 'uv run --no-project --with pytest==9.2.0 --with pyyaml==6.0.2 python '
                                  'scripts/prove_judges.py'}]},
     'judges-windows': {'runs-on': 'windows-latest',
                        'timeout-minutes': 20,
                        'defaults': {'run': {'shell': 'bash'}},
                        'steps': [{'name': "keep the checkout's line ends as committed",
                                   'run': 'git config --global core.autocrlf false'},
                                  {'uses': 'actions/checkout@v4', 'with': {'fetch-depth': 0}},
                                  {'uses': 'astral-sh/setup-uv@v6', 'with': {'python-version': '3.12'}},
                                  {'name': "the judging scripts, the report workflow's guard and the workflow lint",
                                   'run': 'uv run --no-project --with pytest==9.2.0 --with pyyaml==6.0.2 pytest -q -p '
                                          'no:cacheprovider tests/repo'},
                                  {'name': "the judging scripts' mutants, each counted only by an assertion (checklist "
                                           'item 35)',
                                   'run': 'uv run --no-project --with pytest==9.2.0 --with pyyaml==6.0.2 python '
                                          'scripts/prove_judges.py'}]},
     'canonical': {'runs-on': 'ubuntu-latest',
                   'timeout-minutes': 5,
                   'steps': [{'uses': 'actions/checkout@v4'},
                             {'name': "the committed checklist copy is agentic-starter's file at the pinned commit "
                                      '(live)',
                              'run': 'python3 scripts/check_canonical.py'}]},
     'openspec': {'runs-on': 'ubuntu-latest',
                  'timeout-minutes': 10,
                  'steps': [{'uses': 'actions/checkout@v4'},
                            {'uses': 'actions/setup-node@v4', 'with': {'node-version': '22'}},
                            {'name': 'validate changes and specs',
                             'run': 'npx -y @fission-ai/openspec@2.3.0 validate --all --strict --no-interactive'}]}}
)
WORKFLOW_KEYS = frozenset({"name", "on", "concurrency", "permissions", "jobs"})  # no `env`, no `defaults`


def minimum_problems(text: str, minimum: Mapping[str, dict] = MINIMUM) -> list[str]:
    """How a workflow falls short of the judge's minimum; empty if it meets it. Unreadable is short of it.
    The whole workflow is read by the grammar (read_workflow), so a key in a form a regex would not see (the
    other vendor's second read, row 2: `"env":`) is either read or refused; each required job is compared
    whole, every key and every nested value (matrix, env, defaults, outputs, steps), with the minimum's."""
    try:
        tree = read_workflow(text)
        parse_jobs(text)
    except WorkflowError as e:
        return [f"the workflow cannot be read: {e}"]
    out = [f"the workflow sets {k!r}, which can change how every step runs" for k in sorted(set(tree) - WORKFLOW_KEYS)]
    jobs = tree.get("jobs") if isinstance(tree.get("jobs"), dict) else {}
    for job_id, want in minimum.items():
        got = jobs.get(job_id)
        if got is None:
            out.append(f"the job {job_id!r} is missing")
        elif got != want:
            keys = sorted(k for k in set(got) | set(want) if got.get(k) != want.get(k))
            out.append(f"the job {job_id!r} is not exactly the minimum's: it differs in {', '.join(keys)}")
    return out


def jobs_at(
    sha: object, path: object = WORKFLOW, repo: str = ".", minimum: Mapping[str, dict] = MINIMUM
) -> dict[str, tuple[str, ...]]:
    """The required jobs of the workflow file as it was at commit `sha`, never as the working tree has it."""
    if not isinstance(sha, str) or not COMMIT.fullmatch(sha) or path != WORKFLOW:
        raise WorkflowError(f"no workflow to read at {str(sha)[:40]!r}, {path!r}")
    res = subprocess.run(["git", "-C", repo, "show", f"{sha}:{path}"], capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        raise WorkflowError(f"cannot read {path} at {sha[:12]}")
    if short := minimum_problems(res.stdout, minimum):
        raise WorkflowError(f"{path} at {sha[:12]} is below the judge's minimum: {'; '.join(short)}")
    return required_jobs(res.stdout)


def problems(
    body: str,
    run: dict | None = None,
    jobs: list[dict] | None = None,
    head: str | None = None,
    need: Need | None = None,
) -> list[str]:
    """Why `body` may not say it is ready to merge; empty if it may, or if its verdict is no."""
    body = visible(body)
    if not VERDICT.search(body):
        return ["the report has no 'Ready to merge: yes' or 'Ready to merge: no' line"]
    if (n := len(VERDICT_LIKE.findall(body))) > 1:  # the adversarial self-read: a "no" in a fold hid a "yes"
        return [f"the report has {n} lines a reader takes for a verdict; keep one 'Ready to merge: yes|no' line"]
    if not ready(body):
        return []
    runs = cited_runs(body)
    if not runs:
        return ["the report says 'Ready to merge: yes' without a 'Full CI: run <id>' line"]
    if len(runs) > 1:
        return [f"the report cites several full CI runs ({', '.join(runs)}); cite the one for the head"]
    if run is None:
        return []
    rid, out = runs[0], []
    if not head:
        out.append("no PR head commit to check the run against")
    elif run.get("head_sha") != head:
        out.append(f"full CI run {rid} is for {str(run.get('head_sha'))[:7]}, not the PR head {head[:7]}")
    if run.get("path") != WORKFLOW:
        out.append(f"run {rid} is from {run.get('path')!r}, not {WORKFLOW}")
    if run.get("conclusion") != "success":
        out.append(f"full CI run {rid} concluded {run.get('conclusion')!r}, not 'success'")
    # C59 and item 31: a job counts only if it ran at this head: concluded success, and every checking step
    # ran and succeeded. A job skipped on an event (such as an edit of the PR text) has no steps.
    if need is None:
        out.append(f"no job list for full CI run {rid}: ci.yml at its commit could not be read")
        need = {}
    green = {name for j in jobs or [] if (name := j.get("name")) in need and ran(j, need[name])}
    if missing := sorted(set(need) - green):
        out.append(f"full CI run {rid} has no green {', '.join(missing)}")
    if why := rerun_problem(run, f"full CI run {rid}"):
        out.append(why)
    return out


def attempt(run: dict) -> int | None:
    """The attempt of the run the API returned, or None when it does not say."""
    n = run.get("run_attempt")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else None


def rerun_problem(run: dict, where: str) -> str | None:
    """Why a green `run` cannot back a green or "ready" because it needed a re-run; None if it can. As the owner
    decided (codex round 11 row 4, checklist item 26), a green on any attempt but the first never counts,
    whatever the line names: the flake is recorded under the failure protocol, its fix pushed, and the new
    head must be green on attempt 1. A run whose attempt is not recorded fails closed."""
    n = attempt(run)
    if n is None:
        return f"{where}: the API does not say which attempt it is, so it cannot back a green"
    if n > 1:
        return (
            f"{where} was green only on attempt {n}: a re-run never counts (checklist item 26); record the flake, "
            "push the fix, and cite a run of the new head that is green on attempt 1"
        )
    return None


def ran(job: dict, need: tuple[str, ...]) -> bool:
    """Whether a job of the run concluded success with every one of its checking steps run and succeeded."""
    steps = {st.get("name"): st.get("conclusion") for st in job.get("steps") or [] if isinstance(st, dict)}
    return job.get("conclusion") == "success" and bool(need) and all(steps.get(n) == "success" for n in need)


def visible(body: str) -> str:
    """The body as a reader sees it: HTML comments removed, and one left open hiding the rest (the other
    vendor's read of PR 11, row 7, swept here: a hidden verdict neither counts nor overrides the shown one)."""
    return re.sub(r"<!--.*?(?:-->|\Z)", "", body, flags=re.S)


def judging_inputs(judge: str, head: str, repo: Path = ROOT) -> list[str]:
    """The judging inputs (check_pr_body.judges) the head's tree holds differently from the judge's own commit,
    the default branch this check runs from (the other vendor's second read of PR 11, row 1). Names are read
    with -z, never quoted (row 8), and without rename detection, so a judging input moved to a path that does not
    judge is still named (the adversarial self-read). Raises if git cannot say."""
    r = subprocess.run(["git", "diff", "--no-renames", "--name-only", "-z", judge, head], cwd=repo, capture_output=True, check=True)
    return sorted(n for n in r.stdout.decode("utf-8").split("\0") if n and check_pr_body.judges(n))


def gate_problems(body: str, judging_changed: list[str] | None, root: Path = ROOT, head: str | None = None) -> list[str]:
    """Why a "Ready to merge: yes" may not stand however green its run (empty for a "no"): the PR changes what
    judges it (row 1: the owner reviews those; the judge alone never takes the verdict), or what changed could
    not be read; or its test gate is not shown isolated (row 3, checklist item 34: a probe record on the default
    branch; otherwise the only state is DOGFOOD, and the owner decides); or the Review section's verdict is not
    PASS on `head`, the commit being judged (a different vendor's read of that exact head)."""
    if not ready(body):
        return []
    out = []
    for rid in cited_runs(body):  # checklist item 30: the full run is linked in the body, not only named
        if not re.search(rf"https://github\.com/[\w.-]+/[\w.-]+/actions/runs/{rid}\b", visible(body)):
            out.append(f"the full CI run {rid} is not linked in the body (https://github.com/<owner>/<repo>/actions/runs/{rid})")
    if judging_changed is None:
        out.append("whether the PR changes what judges it could not be read, so the verdict cannot be the judge's alone")
    elif judging_changed:
        out.append(f"judging files changed: needs the owner's review ({', '.join(judging_changed)})")
    # the third read, row 4: the different vendor's read passed, and it was a read of the head being judged
    got = check_pr_body.review(body)
    verdict, read = (got[1].split()[:1] or [""])[0] if got else "", (got[2].split()[:1] or [""])[0] if got else ""
    if got is None or verdict != "PASS" or head is None or read != head:
        out.append(
            f"'Ready to merge: yes' needs the {check_pr_body.REVIEW_HEADING} section's verdict PASS on the head being"
            f" judged ({head or 'not known'}); it reads {verdict or 'no verdict'} on {read[:12] or 'no commit'}"
        )
    state, why = check_pr_body.isolation(body, root)
    if state != "isolated":
        out.append(
            f"'Ready to merge: yes' needs checklist item {check_pr_body.ISOLATION_ITEM}'s isolation evidence: {why or ''}"
            f" (a gate that is not isolated is '{check_pr_body.DOGFOOD}', and {check_pr_body.OWNER_DECIDES})"
        )
    return out


def ready(body: str) -> bool:
    """Whether the verdict line says yes; any second line that reads as a verdict makes it no, and `problems`
    refuses the body."""
    body = visible(body)
    verdicts = VERDICT.findall(body)
    return len(verdicts) == 1 and len(VERDICT_LIKE.findall(body)) == 1 and verdicts[0].lower() == "yes"


def cited_runs(body: str) -> list[str]:
    return sorted(set(RUN.findall(visible(body))))


def base_problem(repo: str, head: str, base: str | None, token: str, run: dict | None = None) -> str | None:
    """Codex round 13, row 1: a pull-request run runs the merge ref's workflow, which carries whatever the base
    changed since the branch point. When the head contains the tip of its base branch, read now, the merge
    ref's tree is the head's (the base only moves forward), so ci.yml read at the head is the workflow that
    ran. Otherwise the check refuses; an unknown base or tip fails closed."""
    if not base:
        return "the PR's base branch is not known (BASE_REF not set), so the run's workflow cannot be shown to be the head's"
    api = f"https://api.github.com/repos/{repo}"
    tip = (_get(f"{api}/branches/{urllib.parse.quote(base, safe='')}", token).get("commit") or {}).get("sha")
    if not isinstance(tip, str) or not COMMIT.fullmatch(tip):
        return f"the tip of the base branch {base!r} could not be read: rebase or restack onto the base, then cite a new run"
    status = _get(f"{api}/compare/{tip}...{head}", token).get("status")
    if status not in ("ahead", "identical"):
        return (
            f"head {head[:12]} does not contain {tip[:12]}, the tip of its base {base!r} ({status}), so the run's"
            " workflow may not be the head's: rebase or restack onto the base, then cite a new run"
        )
    return merged_base_problem(api, head, base, run or {}, token)


MARGIN = datetime.timedelta(minutes=10)  # a merge ref is made, and checked out, around the run's own times


def _when(text: object) -> datetime.datetime | None:
    try:
        return datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def merged_base_problem(api: str, head: str, base: str, run: dict, token: str) -> str | None:
    """Codex's whole-PR read of PR 5, row 3.3: the base only moving forward is not a given (a reset to an
    ancestor, a PR moved to another base). The base's value while the run ran is read from its pushes: the
    run is refused when the base moved from ten minutes before the run started to ten minutes after its last
    update, when that value cannot be read, when the head does not contain it, or when the PR's base changed
    since then."""
    start, end = _when(run.get("created_at")), _when(run.get("updated_at"))
    if start is None or end is None:
        return "the run's times could not be read, so the base it merged is not known"
    pushes = _get(f"{api}/activity?ref={urllib.parse.quote('refs/heads/' + base, safe='')}&per_page=100", token)
    then = None
    for push in pushes if isinstance(pushes, list) else []:
        at = _when(push.get("timestamp")) if isinstance(push, dict) else None
        if at is None:
            break
        if at >= start - MARGIN:
            if at <= end + MARGIN:
                return f"the base {base!r} moved while the run ran ({push.get('timestamp')}): cite a run of the head made since"
            continue
        then = push.get("after")
        break
    if not isinstance(then, str) or not COMMIT.fullmatch(then) or set(then) == {"0"}:
        return f"the commit the base {base!r} held when the run ran could not be read from its pushes, so the run backs no ready"
    status = _get(f"{api}/compare/{then}...{head}", token).get("status")
    if status not in ("ahead", "identical"):
        return (
            f"head {head[:12]} does not contain {then[:12]}, the base the run merged ({status}): the run tested"
            " another tree; restack onto the base, then cite a new run"
        )
    numbers = [pr.get("number") for pr in run.get("pull_requests") or [] if isinstance(pr, dict)]
    if not numbers or not all(isinstance(n, int) for n in numbers):
        return "the run names no pull request, so whether its base changed cannot be read"
    for n in numbers:
        events: list = []
        for page in range(1, 31):  # oldest first, so every page is read; past 3000 events it fails closed
            got = _get(f"{api}/issues/{n}/events?per_page=100&page={page}", token)
            events += got if isinstance(got, list) else [None]
            if not isinstance(got, list) or len(got) < 100:
                break
        else:
            events.append(None)
        for ev in events:
            if not isinstance(ev, dict):
                return f"the events of PR {n} could not be read"
            at = _when(ev.get("created_at"))
            if ev.get("event") == "base_ref_changed" and (at is None or at >= start - MARGIN):
                return f"PR {n}'s base changed after the run started: cite a run of the head made since"
    return None


def _get(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def main(argv: list[str]) -> int:
    online = "--online" in argv  # CI: a ready report that can't be checked against the API is refused
    args = [a for a in argv[1:] if a != "--online"]
    body = Path(args[0]).read_text(encoding="utf-8") if args else os.environ.get("PR_BODY", "")
    token, repo, head = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY"), os.environ.get("HEAD_SHA")
    found = problems(body)
    if not found and ready(body) and online and not (token and repo and head):
        missing = [n for n, v in (("GITHUB_TOKEN", token), ("GITHUB_REPOSITORY", repo), ("HEAD_SHA", head)) if not v]
        found = [f"the report says ready, and CI cannot check its run: {', '.join(missing)} not set"]
    elif not found and ready(body) and token and repo:
        api = f"https://api.github.com/repos/{repo}/actions/runs/{cited_runs(body)[0]}"
        run = _get(api, token)
        print(f"report: full CI run {cited_runs(body)[0]}: attempt {attempt(run) or 'unknown'}", file=sys.stderr)
        try:
            need = jobs_at(run.get("head_sha"), run.get("path"))
        except WorkflowError as e:
            print(f"report: {e}", file=sys.stderr)
            need = None
        found = problems(body, run, _get(api + "/jobs?per_page=100", token)["jobs"], head, need)
        if bad_base := base_problem(repo, head or "", os.environ.get("BASE_REF"), token, run):
            found.append(bad_base)
    if ready(body):
        try:
            here = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=True)
            judging = judging_inputs(here.stdout.strip(), head) if head else None
        except (OSError, subprocess.CalledProcessError):
            judging = None
        found += gate_problems(body, judging, ROOT, head)
    for p in found:
        print(f"report: {p}", file=sys.stderr)
    print("report: ok" if not found else "report: not ready", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
