"""The PR body answers the merge checklist, has a retro and the per-phase metrics (scripts/check_pr_body.py).

The checklist is .github/pull_request_template.md. Items 1 to 35 are agentic-starter's canonical copy, word for
word, at a pinned commit: the comparison reads the committed copy of that commit's `scripts/governance.py`,
pinned by its blob id, offline (checklist item 26); scripts/check_canonical.py, a check of its own in CI,
compares that copy with agentic-starter live. A later item awaiting its copy is named here (AWAITING_PIN).

What these tests cannot observe: whether an answer is true (the evidence is read as text, not followed), a body
GitHub has not delivered to the workflow, and the canonical copy at any commit but the pinned one.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess

from conftest import ROOT
from inventory import discovered

_spec = importlib.util.spec_from_file_location("check_pr_body", ROOT / "scripts" / "check_pr_body.py")
assert _spec and _spec.loader
cpb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cpb)

_spec = importlib.util.spec_from_file_location("check_canonical", ROOT / "scripts" / "check_canonical.py")
assert _spec and _spec.loader
canon = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(canon)

CANONICAL_SHA = canon.CANONICAL_SHA  # agentic-starter, items 34 (reworded) and 35
AWAITING_PIN: tuple[int, ...] = ()  # items decided by the owner whose canonical copy has not landed yet


ITEM34 = f"inconclusive | Evidence: {cpb.DOGFOOD}; {cpb.OWNER_DECIDES}"  # the only answer short of a probe record


READ = "c" * 40
REVIEW = f"## Review\n\n- Reviewing vendor: OpenAI (codex, read only)\n- Verdict (PASS/FAIL): FAIL\n- Head SHA: {READ}\n"


def _body(answer: str = "pass", evidence: str = "run 1") -> str:
    lines = [
        f"- {item} | Answer: {answer if n != cpb.ISOLATION_ITEM else ITEM34} | Evidence: {evidence}"
        if n != cpb.ISOLATION_ITEM else f"- {item} | Answer: {ITEM34}"
        for n, item in enumerate(cpb.items(), 1)
    ]
    metrics = "\n".join(f"- {m}: 0" for m in cpb.METRICS)
    return f"{REVIEW}\n## Retro\n\nWent well.\n\n## Per-phase metrics\n\n{metrics}\n\n## Checklist\n\n" + "\n".join(lines)


def test_the_checklist_is_the_canonical_copy_word_for_word():
    """Checklist item 26: compared with the committed copy of agentic-starter's file at the pin, offline; the
    copy is the pinned file by its git blob id, as git itself computes it (the live comparison is
    scripts/check_canonical.py's)."""
    data = canon.COPY.read_bytes()
    hashed = subprocess.run(["git", "hash-object", str(canon.COPY)], capture_output=True, text=True, encoding="utf-8", check=True)
    assert hashed.stdout.strip() == canon.blob_id(data) == canon.CANONICAL_BLOB, "the committed copy is not the pinned file"
    canonical = canon.checklist(data.decode("utf-8"))
    ours = cpb.items()
    assert len(canonical) == 35, "the pinned canonical copy has not got the 35 items; check the pin"
    assert ours[: len(canonical)] == canonical
    # every item past the canonical copy is one named as awaiting its pin, and nothing else
    assert tuple(range(len(canonical) + 1, len(ours) + 1)) == AWAITING_PIN


def test_a_full_answer_passes_and_the_check_saw_every_item():
    assert len(cpb.items()) == 35, "the template's checklist was not read"
    assert cpb.problems(_body()) == []


def test_a_missing_reworded_or_unanswered_item_fails():
    body = _body()
    first = cpb.items()[0]
    # the control: an empty body fails on every item, the retro and every metric
    assert len(cpb.problems("")) == len(cpb.items()) + 1 + len(cpb.METRICS) + 1  # the items, the retro, the metrics, the review
    missing = body.replace(f"- {first} | Answer: pass | Evidence: run 1\n", "")
    assert any("item 1 is missing" in p for p in cpb.problems(missing))
    reworded = body.replace(first, first.replace("broken variant", "broken variant, mostly"))
    assert any("item 1 is reworded" in p for p in cpb.problems(reworded))
    appended = body.replace(f"{first} | Answer:", f"{first} Mostly. | Answer:")
    assert any("item 1 is reworded" in p for p in cpb.problems(appended))
    assert any("item 1 is not answered" in p for p in cpb.problems(body.replace("Answer: pass", "Answer: yes", 1)))
    assert any("item 1 has no evidence" in p for p in cpb.problems(body.replace("Evidence: run 1", "Evidence:", 1)))
    na = body.replace("Answer: pass | Evidence: run 1", "Answer: n/a | Evidence: not an experiment", 1)
    assert cpb.problems(na) == []


def test_the_retro_and_every_metric_are_required():
    body = _body()
    assert any("Retro" in p for p in cpb.problems(body.replace("Went well.", "<!-- later -->")))
    for metric in cpb.METRICS:
        assert any(metric in p for p in cpb.problems(body.replace(f"- {metric}: 0", f"- {metric}:")))


def test_the_report_workflow_runs_every_body_check():
    import yaml

    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "report.yml").read_text(encoding="utf-8"))
    runs = [str(st.get("run", "")) for st in wf["jobs"]["report"]["steps"]]
    for script in ("check_report.py --online", "check_pr_body.py", "check_public_text.py --base", "check_claims.py --base"):
        assert any(f"python3 scripts/{script}" in r for r in runs), script
    # each check after the first runs even when an earlier one failed, so one push shows every problem
    steps = wf["jobs"]["report"]["steps"]
    first = next(i for i, st in enumerate(steps) if "check_report.py" in str(st.get("run", "")))
    assert all(st.get("if") == "${{ !cancelled() }}" for st in steps[first + 1 :])


def test_a_pr_that_changes_the_banned_pattern_log_needs_a_gardener_section():
    """Steering's item 11: the gardener pass (lint first, then clean up) is reported whenever the
    banned-pattern log changes. Cannot observe: whether the pass it reports was done."""
    body = _body()
    assert cpb.problems(body, log_changed=False) == []
    assert any("Gardener" in p for p in cpb.problems(body, log_changed=True))
    assert any("Gardener" in p for p in cpb.problems(body + "\n\n## Gardener\n\n<!-- -->\n", log_changed=True))
    assert cpb.problems(body + "\n\n## Gardener\n\nLinted: every entry. Cleaned: nothing left.\n", log_changed=True) == []


def test_the_report_workflow_tells_the_body_check_what_the_pr_changed():
    import yaml

    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "report.yml").read_text(encoding="utf-8"))
    runs = [str(st.get("run", "")) for st in wf["jobs"]["report"]["steps"]]
    assert any("scripts/check_pr_body.py --base" in r and "--head" in r for r in runs)


def test_a_pr_that_changes_what_judges_it_names_each_change_under_its_heading():
    """F53: a PR can change the scripts and the workflow that judge it, so each such change is named in the body
    under `## Changes to what judges this PR`. report.yml now runs on `pull_request_target` from the default
    branch, so the check that asks for the names is main's, which the PR cannot remove. Cannot observe: whether
    a named change is what the body says it is (the owner reads those)."""
    body = _body()
    judge = "scripts/check_report.py"
    # the second read of PR 11, row 1: every judging input, not only the judging scripts
    for path in (".github/workflows/report.yml", judge, "scripts/check_pr_body.py", "scripts/prove_judges.py",
                 "tests/repo/test_pr_body.py", "tests/repo/fixtures/x.yml", "tests/conftest.py", "conftest.py",
                 "graph/tests/conftest.py", "pyproject.toml", "uv.toml", "evidence/isolation/probe.json",
                 ".npmrc", "package.json", "node_modules/@fission-ai/openspec/package.json", ".venv/bin/python"):
        assert cpb.judges(path), path
    for path in ("README.md", "openspec/changes/x/notes.md", "agentgraph.py", "static/app.js"):
        assert not cpb.judges(path), path
    assert cpb.problems(body, judges_changed=[]) == []  # the control
    assert any(judge in p for p in cpb.problems(body, judges_changed=[judge]))
    named = body + f"\n\n## Changes to what judges this PR\n\n- `{judge}`: the verdict line is required.\n"
    assert cpb.problems(named, judges_changed=[judge]) == []
    assert any("report.yml" in p for p in cpb.problems(named, judges_changed=[judge, ".github/workflows/report.yml"]))
    elsewhere = body + f"\n\n## Summary\n\n`{judge}` changed.\n"  # named, but not under the heading
    assert cpb.problems(elsewhere, judges_changed=[judge])


PAGE = "claude.ai/code/" + "session_"


def test_a_body_that_links_a_session_page_fails():
    """The repository is public, and the links to the agent session pages that wrote a PR were taken out of
    every body: a body that holds one fails, whatever the session id or the form of the address, and the
    message never repeats the address."""
    for link in (
        f"https://{PAGE}01AbCdEf234",  # built from parts, so this file holds no address itself
        f"See {PAGE}x9 for the run.",
        f"<http://www.{PAGE}9z>",
    ):
        got = cpb.problems(_body() + f"\n\n{link}\n")
        assert any("session page" in p for p in got), (link, got)
        assert not any("session_" in p for p in got), got
    assert cpb.problems(_body() + "\n\n_Generated by [Claude Code](https://claude.ai/code)_\n") == []


def test_a_body_that_names_a_machines_system_version_fails():
    """Same class: a body says what ran where without naming the machine or its system version ("a run on
    Windows", "run from outside the container"); a system and its version next to the word machine fails."""
    for line in (
        f"The probe ran on a Windows {11} machine.",  # built from parts, as above
        f"steering, from a windows {10} machine",
        f"a macOS {15.2} machine ran it",
        f"the machine runs Ubuntu {24.04}",
    ):
        got = cpb.problems(_body() + f"\n\n{line}\n")
        assert any("system version" in p for p in got), (line, got)
    for line in ("A first run on Windows is the owner's call.", "the mailbox state machine", "Python 3.12 on the runner"):
        assert cpb.problems(_body() + f"\n\n{line}\n") == [], line



def test_an_empty_or_unreadable_template_fails_every_body(tmp_path):
    """Codex's whole-PR read of PR 5, row 3.6: with an empty template, or one whose items the reader does not
    know, the checklist loop ran no time and a body with no checklist passed. Fewer items than the pinned
    canonical copy's 35 is itself a problem."""
    for text in ("", "- Item one | Answer: pass\n", "# a template in another layout\n- [ ] item\n"):
        template = tmp_path / "t.md"
        template.write_text(text, encoding="utf-8", newline="\n")
        found = cpb.problems(_body(), template)
        assert any("template" in p and "35" in p for p in found), (text, found)
    assert not [p for p in cpb.problems(_body()) if "template" in p]  # the real template reads whole


def test_checklist_answers_hidden_in_a_comment_do_not_count():
    """The other vendor's whole read of PR 11, row 7: the checklist was read before HTML comments were removed,
    so answers inside `<!-- -->`, which no reader sees, passed. A comment left open hides the rest."""
    body = _body()
    i = body.index("## Checklist")
    assert cpb.problems(body) == []
    assert cpb.problems(body[:i] + "<!--\n" + body[i:] + "\n-->\n")
    assert cpb.problems(body[:i] + "<!--\n" + body[i:])


def test_the_live_check_fails_on_any_other_file():
    """Item 26's separate live check: it passes only when both the copy and the fetched file are the pinned blob;
    the control, the copy compared with itself, passes."""
    data = canon.COPY.read_bytes()
    assert canon.problems(data, data) == []
    assert canon.problems(data + b"\n", data) != []
    assert canon.problems(data, data.replace(b"- A mutant counts", b"- A mutant counted", 1)) != []


def test_the_proof_checker_and_its_spec_are_the_templates_files_at_the_pinned_commit():
    """[unverified-template], seen twice (proof-verification notes): the proof checker and its spec are
    agentic-starter's files at its pinned commit, word for word. Offline: each committed copy is its pinned blob;
    the live check (the `canonical` job) passes only when the fetched files are those blobs too. The control, the
    copies compared with themselves, passes; a changed byte, a missing file or an empty fetch fails."""
    copies = {p: (ROOT / p).read_bytes() for p in canon.PROOF_COPIES}
    assert canon.copy_problems(copies, copies) == []
    for path, data in copies.items():
        assert canon.copy_problems({**copies, path: data + b"\n"}, copies) != [], path
        assert canon.copy_problems(copies, {**copies, path: data.replace(b"check", b"chek", 1)}) != [], path
        assert canon.copy_problems({k: v for k, v in copies.items() if k != path}, copies) != [], path
    assert canon.copy_problems({p: b"" for p in copies}, copies) != []


def test_what_is_not_a_judging_input_is_named_and_every_other_file_judges():
    """The other vendor's third read of PR 11, row 1, class C (a protected set kept as a list misses a member,
    twice: the workflow keys, then `tests/__init__.py`, which pytest runs at collection). The list is inverted:
    what does NOT judge is named (the product and the documents), every other file judges, and a changed file
    in neither named class is an error until it is classified."""
    for path in ("tests/__init__.py", "tests/repo/__init__.py", "yaml.py", "pytest.py", "openspec/changes/x/conftest.py",
                 "docs/x.py", "static.py", "graph/tests/x.py", "graph/scripts/check.sh", "graph/pyproject.toml",
                 "README.md.py", ".github/x", "scripts/x.md", "openspec/config.yaml", "openspec/schemas/s/schema.yaml",
                 "AGENTS.md", "features/x.md", ".claude/skills/x/SKILL.md", "graph/deploy/Dockerfile"):
        assert cpb.judges(path), path
    for path in ("README.md", "LICENSE", "agentgraph.py", "static/app.js", "openspec/changes/x/notes.md",
                 "docs/x.md", "graph/agentgraph/core/x.py"):
        assert not cpb.judges(path), path
    assert cpb.judges("docs/proof-verification-spec.md"), "the one document a judge reads"
    assert cpb.classified("tests/__init__.py") and cpb.classified("README.md")
    for path in ("yaml.py", "pytest.py", "newdir/x.txt", "docs/x.py"):
        assert not cpb.classified(path), path
    body = _body()
    assert cpb.problems(body, unclassified=[]) == []  # the control
    assert any("yaml.py" in p and "classify" in p for p in cpb.problems(body, unclassified=["yaml.py"]))


def test_every_tracked_file_is_classified():
    """Class C at the repository's level: a file is either named as not judging or is a known judging input, so
    a new kind of file is classified on purpose, never by a list's silence."""
    files = discovered(
        subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, text=True, encoding="utf-8", check=True)
        .stdout.strip("\0").split("\0"),
        "the tracked files",
    )
    assert [f for f in files if not cpb.classified(f)] == []


def test_the_review_section_is_always_checked():
    """The third read, row 4: the Review section's vendor, verdict and read commit were checked by nothing, so a
    body with the section deleted passed. It is checked on every body: a vendor (one, and not one that wrote
    the PR's commits), a verdict (PASS, FAIL, or PENDING before a read), and the full commit read, which is the
    PR's."""
    body = _body()
    assert cpb.problems(body, implementers={"anthropic"}, in_pr=lambda sha: sha == READ) == []  # the control
    gone = body.replace(REVIEW, "")
    assert any("Review" in p for p in cpb.problems(gone))
    for old, new, why in (
        ("OpenAI (codex, read only)", "", "no vendor"),
        ("OpenAI (codex, read only)", "Anthropic (Claude)", "the implementer's vendor"),
        ("OpenAI (codex, read only)", "OpenAI and Google", "two vendors"),
        ("OpenAI (codex, read only)", "a friend", "no vendor it can name"),
        ("Verdict (PASS/FAIL): FAIL", "Verdict (PASS/FAIL): fine", "a verdict"),
        (f"Head SHA: {READ}", "Head SHA: ccccccc", "a short commit"),
        (f"Head SHA: {READ}", "Head SHA: " + "d" * 40, "a commit that is not the PR's"),
    ):
        bad = body.replace(old, new)
        assert bad != body, why
        assert any("Review" in p for p in cpb.problems(bad, implementers={"anthropic"}, in_pr=lambda sha: sha == READ)), why
    pending = body.replace("Verdict (PASS/FAIL): FAIL", "Verdict (PASS/FAIL): PENDING")
    assert cpb.problems(pending, implementers={"anthropic"}, in_pr=lambda sha: sha == READ) == []
    assert cpb.implementers(["Claude Opus <noreply@anthropic.com>", "Codex <codex@openai.invalid>"]) == ({"anthropic", "openai"}, [])
    assert cpb.implementers(["A Stranger <x@example.invalid>"]) == (set(), ["A Stranger <x@example.invalid>"])


def test_a_file_moved_out_of_what_judges_is_still_named(tmp_path):
    """The adversarial self-read of PR 11: git lists a rename by its new name alone, so a guard test moved to a
    path that does not judge (`docs/`) was named nowhere. The changed files are read with no renames."""

    def git(*a: str) -> str:
        return subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a],
                              check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    git("init", "-q")
    (tmp_path / "tests" / "repo").mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    (tmp_path / "tests" / "repo" / "test_guard.py").write_text("def test_a():\n    assert True\n", encoding="utf-8", newline="\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("mv", "tests/repo/test_guard.py", "docs/test_guard.md")
    git("commit", "-qm", "moved")
    files = cpb.changed(base, "HEAD", tmp_path)
    assert sorted(files) == ["docs/test_guard.md", "tests/repo/test_guard.py"]
    assert [f for f in files if cpb.judges(f)] == ["tests/repo/test_guard.py"]


def test_an_item_that_gives_its_answer_or_evidence_twice_fails():
    """The adversarial self-read of PR 11: a line's fields were kept last-wins, so `Answer: fail ... | Answer:
    pass` counted as pass while a reader sees fail. A line that gives its answer or its evidence twice fails."""
    body = _body()
    assert cpb.problems(body) == []  # the control
    item = cpb.items()[0]
    for twice in (" | Answer: fail | Evidence: x", " | Evidence: y"):
        lines = [x + twice if x.startswith(f"- {item} | ") else x for x in body.splitlines()]
        assert any("answer or its evidence twice" in p for p in cpb.problems("\n".join(lines))), twice


def test_the_implementer_is_read_from_the_authors_as_well_as_the_trailers(tmp_path):
    """The adversarial self-read of PR 11: only `Co-authored-by` trailers were read, so an agent's commits with
    no trailer left the implementers empty and a same-vendor review passed. The commits' authors and committers
    are read too: a vendor they name implemented; a person (no vendor named) adds none. What it cannot observe:
    a commit that lies about who wrote it."""
    def commit(name: str, mail: str, message: str) -> None:
        who = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": mail, "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": mail}
        subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "--allow-empty", "-m", message],
                       check=True, capture_output=True, env={**os.environ, **who})

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    commit("A Person", "person@example.invalid", "base")
    base = subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    commit("A Person", "person@example.invalid", "the owner's own commit")
    assert cpb.implementers(cpb.coauthors(base, "HEAD", tmp_path), cpb.people(base, "HEAD", tmp_path)) == (set(), [])
    commit("Claude", "noreply@anthropic.com", "an agent's commit with no trailer")
    got = cpb.implementers(cpb.coauthors(base, "HEAD", tmp_path), cpb.people(base, "HEAD", tmp_path))
    assert got == ({"anthropic"}, [])
    review = "## Review\n\n- Reviewing vendor: Anthropic (Claude)\n- Verdict (PASS/FAIL): PASS\n- Head SHA: " + READ + "\n"
    assert any("wrote the PR's commits" in p for p in cpb.review_problems(review, got[0], lambda sha: True))


# Paths a judging script names but never reads, each with why it is no judging input.
NAMED_NOT_READ = {
    "docs/banned-patterns.md": "only its name is compared with the changed files: a change to it adds a section the body must have",
}


def test_every_path_a_judging_script_names_judges():
    """The adversarial self-read's own fix read `graph/agentgraph/core/orchestrator.py` (the isolated gates) while
    that folder was classified as not judging: class C again, from the other side. Every repository path a
    script under scripts/ names, as a string or joined with `/`, read from the code, is a judging input unless it
    is named here as never read. What it cannot observe: a path built at run time from parts that are not
    literals."""
    path_like = re.compile(r"[\w.-]+(?:/[\w.-]+)+\.[A-Za-z]{1,5}")
    named: set[str] = set()
    for script in discovered(sorted((ROOT / "scripts").glob("*.py")), "the judging scripts"):
        for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and path_like.fullmatch(node.value):
                named.add(node.value)
            parts, x = [], node
            while isinstance(x, ast.BinOp) and isinstance(x.op, ast.Div) and isinstance(x.right, ast.Constant):
                parts.insert(0, str(x.right.value))
                x = x.left
            if len(parts) > 1 and path_like.fullmatch("/".join(parts)):
                named.add("/".join(parts))
    assert cpb.GATE_LIST in named and ".github/workflows/ci.yml" in named, "the control: the scripts' paths are read"
    assert set(NAMED_NOT_READ) <= named, "a path named here as never read is no longer named by a script"
    assert sorted(p for p in named - set(NAMED_NOT_READ) if not cpb.judges(p)) == []
