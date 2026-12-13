## Summary

<!-- What changed and why. Link the OpenSpec change: openspec/changes/<id>/ -->

## Verification

<!-- Commands run and their results, and where each ran (CI run id, local, which OS). -->

Ready to merge: no

<!-- "Ready to merge: yes" needs a line `Full CI: run <id>` naming a green run of ci.yml at the head,
every job in it run, Windows included (scripts/check_report.py). -->

## Review

- Reviewing vendor:
- Verdict (PASS/FAIL):
- Head SHA:

<!-- Different vendor from the implementer. If only one vendor was available:
"same vendor (override), cross-vendor review pending". -->

## Retro

<!-- What went well, what went wrong, what changes next time. CI fails without it. -->

## Per-phase metrics

<!-- One value each, for this phase. CI fails on an empty one. -->

- Review comments:
- CI failures by class:
- Gate rejections:
- Reverts:
- Time and tokens per task:

## Corrections

<!-- Corrections logged in this change, by class. -->

## Checklist

<!-- Answer every item after its text: `| Answer: pass | Evidence: <link or test id>`.
Answers: pass, fail, inconclusive, n/a. An n/a needs the reason as its evidence.
Keep each item's wording: CI (scripts/check_pr_body.py, in the report workflow) fails on a
missing, reworded or unanswered item. Items 1-35 are agentic-starter's canonical copy, word for
word (tests/repo/test_pr_body.py compares them). -->

- Each test is shown failing on a broken variant. | Answer: | Evidence:
- CI is green, and a CI rule (not review) blocks API SDK imports. | Answer: | Evidence:
- `final` is rejected without valid evidence (SHA, seeds, baseline, threshold, leakage) — test. | Answer: | Evidence:
- Handoff is branch plus SHA, the verifier uses a fresh read-only checkout, and cleanup stops only what it started. | Answer: | Evidence:
- The vendor-difference check is on by default, and the override is documented. | Answer: | Evidence:
- Human gate before compute. No auto-merge. `--force-with-lease` only on the session's own branch. | Answer: | Evidence:
- Leases heartbeat during long jobs, and GPU-hour budgets are enforced. | Answer: | Evidence:
- The verification skill ran end to end, with evidence attached. | Answer: | Evidence:
- `adopt.sh` stays non-destructive, and the template works with the graph off. | Answer: | Evidence:
- Everything untested is listed (CLIs missing in the container, nested auth, GPU and Slurm backends). | Answer: | Evidence:
- The phase ran as an OpenSpec change: proposal approved, `tasks.md` ticked, `notes.md` has handoffs plus a Corrections log. | Answer: | Evidence:
- Every correction class seen twice has a check, proven to fail on the past mistake, with a row in the rule table. | Answer: | Evidence:
- The retro is done. Changed skills were evaluated (rubric, 3 replicates, cross-vendor judge) and the ablation results are in the PR. | Answer: | Evidence:
- Per-phase improvement metrics are reported, and recurring classes are trending down. | Answer: | Evidence:
- The `reflect` node exists. Its proposals are human-gated OpenSpec changes, and a test proves it never applies anything automatically. | Answer: | Evidence:
- Every check fails on empty input and on input it can't parse. A meta-test covers every public check and parser, and its list is derived from the code, not written by hand. A prevention test has a control that fails when the test observed nothing. | Answer: | Evidence:
- No gate, judge or reward reads anything the gated agent can write: baseline code, scoring code, eval config, data, thresholds, evidence, registries. A test lists every such file and database and fails if an implementer worktree can write one. | Answer: | Evidence:
- Gate and check processes start from a trusted tree, never with the agent's checkout on the import path. | Answer: | Evidence:
- Pre-registration is committed strictly before the runs it governs, the check compares the committed files (and fails if it compared none), and the threshold states the metric's direction. The seed list is part of the pre-registration. A seed added after a result on any listed seed has been seen is not pre-registered, and a result that uses it is reported as exploratory, not as meeting the threshold. | Answer: | Evidence:
- A significance claim is refused when the sample is too small to support it (3 paired seeds can't go below p = 0.125 one-sided). | Answer: | Evidence:
- Every runner permission rule has a path or subcommand scope. A CLI with no probe evidence is refused above read-only by default, and the probe names the CLI version. | Answer: | Evidence:
- Spawned agents get an allowlisted environment, don't load settings or instruction files from a checkout another agent wrote, and can't reach the network or the user's credentials through an allowed command. | Answer: | Evidence:
- Anything that runs agent-written code (a test gate, a job) says so, needs an explicit opt-in, and its output is treated as untrusted text by whoever reads it. | Answer: | Evidence:
- Retries are bounded on every path, including a worker that dies without reporting failure. | Answer: | Evidence:
- Each "this check fails on the mistake" claim is rerun in CI by a harness that fails when a patch doesn't apply. | Answer: | Evidence:
- A flaky test is treated as a finding: fixed clock or event, not a sleep. | Answer: | Evidence:
- Results state where they were verified (CI run, local, which OS). A red check with zero steps is "not run", not a failure. | Answer: | Evidence:
- A pre-registered seed list has no repeated seed; a list with a repeat is refused. | Answer: | Evidence:
- Host-side file operations on a handed-off tree (permission changes, cleanup, copies) never follow a symbolic link or junction out of that tree. | Answer: | Evidence:
- A PR is called ready only when a full CI run, Windows job included, is green on attempt 1 at its head SHA and is linked in the PR body; a green that needed a re-run never counts: a red that turned green on a re-run is a flake, recorded under the failure protocol with its fix pushed, and the new head must be green on attempt 1. | Answer: | Evidence:
- A check counts as green only when its job ran every required step at the head SHA and ended in success. A skipped, cancelled, timed-out or superseded job is 'not run'. A later run never replaces a failed check of the same name unless it ran the same jobs. | Answer: | Evidence:
- Any rule that decides which jobs to skip compares the head with the PR's base, never with the previous push; when the comparison cannot be made, every job runs. | Answer: | Evidence:
- Every prevention test states, in the test and in the PR, what it cannot observe (for example other processes, another operating system, code outside the tests). | Answer: | Evidence:
- A test gate gives pass or fail only when it is isolated (it cannot write the trusted tree, registry, evidence or scoring code; no user credentials in its environment or home; no network), and a probe with canaries proves it. Otherwise it reports 'inconclusive (gate not isolated)' and the human gate decides. In agentgraph's own dogfood in the cloud container behind `--allow-full`, a test gate that is not isolated is accepted for dogfood only and reports 'inconclusive (gate not isolated), accepted for dogfood', never 'pass'. | Answer: | Evidence:
- A mutant counts as caught only when the unchanged target test passes in the same copy of the repository and the mutant makes that test fail by an assertion (or `pytest.raises`/`pytest.fail`, or an exception the mutant names as expected), never by a name, import or syntax error, a set-up error or a wait that runs out; the harness that decides this is itself under test. | Answer: | Evidence:
