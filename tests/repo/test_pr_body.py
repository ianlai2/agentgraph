"""The PR body answers the merge checklist, has a retro and the per-phase metrics (scripts/check_pr_body.py).

The checklist is .github/pull_request_template.md. Items 1 to 35 are agentic-starter's canonical copy, word for
word, at a pinned commit: the comparison reads the committed copy of that commit's `scripts/governance.py`,
pinned by its blob id, offline (checklist item 26); scripts/check_canonical.py, a check of its own in CI,
compares that copy with agentic-starter live. A later item awaiting its copy is named here (AWAITING_PIN).

What these tests cannot observe: whether an answer is true (the evidence is read as text, not followed), a body
GitHub has not delivered to the workflow, and the canonical copy at any commit but the pinned one.
"""

from __future__ import annotations

import importlib.util
import subprocess

from conftest import ROOT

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


def _body(answer: str = "pass", evidence: str = "run 1") -> str:
    lines = [
        f"- {item} | Answer: {answer if n != cpb.ISOLATION_ITEM else ITEM34} | Evidence: {evidence}"
        if n != cpb.ISOLATION_ITEM else f"- {item} | Answer: {ITEM34}"
        for n, item in enumerate(cpb.items(), 1)
    ]
    metrics = "\n".join(f"- {m}: 0" for m in cpb.METRICS)
    return f"## Retro\n\nWent well.\n\n## Per-phase metrics\n\n{metrics}\n\n## Checklist\n\n" + "\n".join(lines)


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
    assert len(cpb.problems("")) == len(cpb.items()) + 1 + len(cpb.METRICS)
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
    """F53: report.yml runs on `pull_request` from the PR's own checkout, so a PR can change the scripts and
    the workflow that judge it. Until the judges run from the base, each such change must be named in the body
    under `## Changes to what judges this PR`. Cannot observe: a PR that also removes this check, since the
    check itself runs from the PR (listed under "Spec gaps not closed")."""
    body = _body()
    judge = "scripts/check_report.py"
    # the second read of PR 11, row 1: every judging input, not only the judging scripts
    for path in (".github/workflows/report.yml", judge, "scripts/check_pr_body.py", "scripts/prove_judges.py",
                 "tests/repo/test_pr_body.py", "tests/repo/fixtures/x.yml", "tests/conftest.py", "conftest.py",
                 "graph/tests/conftest.py", "pyproject.toml", "uv.toml", "evidence/isolation/probe.json",
                 ".npmrc", "package.json", "node_modules/@fission-ai/openspec/package.json", ".venv/bin/python"):
        assert cpb.judges(path), path
    for path in ("README.md", "openspec/changes/x/notes.md", "graph/pyproject.toml", "docs/scripts/x.py"):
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
