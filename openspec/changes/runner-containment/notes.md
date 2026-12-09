# Notes: runner-containment

## Corrections

| # | What went wrong | Class | Fix | Higher-layer check |
|---|---|---|---|---|
| C28 | Phase 1 gave `claude` children unscoped allow rules (`Read`, `Edit`, `Write`, `Bash(git:*)`). The probe showed reads of `~/.ssh` and writes outside the worktree on 2.1.303 and 2.1.340. | allow rule without a scope | `--restricted` and cwd-scoped rules | A scope-lint test over every CLI spec and level |
| C29 | Project settings were loaded from a checkout the implementer wrote (`--setting-sources project`). The probe ran a hook planted in it. | trusting agent-written configuration | `--restricted`; verifier checkouts stripped of agent-tool configuration | The probe's planted hook and allow rules; a strip test |
| C30 | An `edit` agent allowed a test command could edit a test and run it. The verifier's gate ran the implementer's conftest and imports with your real `HOME` and CLI logins. Both were code execution as the user, at a level named `edit` or `read-only`. | agent-written code run as the user | `runs_agent_code` needs `--allow-full`; the gate gets a throwaway home | `test_running_agent_written_code_needs_the_opt_in` covers every runner that can run agent code |

## Decisions while away

- **D-away-15 (09:45 UTC). Running agent-written code is `full`-class.** Steering offered two fixes: a throwaway `HOME`, or `--allow-full`. A throwaway home doesn't contain anything, because absolute paths still open, so I took the conservative option and did both.
  - Effect: the toy and dogfood graphs, and any graph with a test-running implementer or a gated verifier, now need `--allow-full`.
  - The opt-in's message says why.
  - **Your call:** whether a narrower opt-in name (for example `--allow-agent-code`) would read better than reusing `--allow-full`.
- **D-away-16. `edit` gets no git.** Steering suggested allowing named subcommands. Even `git diff` and `git log` take `--output=<path>`, which writes anywhere. The implementer handoff already commits for the agent, so the agent needs none.
- **D-away-17. Verifying the permission rules without a model.** I drove the real `claude` binaries against a local stand-in for the Messages API.
  - The child got a dummy key and no proxy; the stand-in counted every request.
  - Every decision is the binary's own permission engine; no model output is involved.
  - I don't count this as a "real CLI run" under the suspension.

## Corrections (continued)

| # | What went wrong | Class | Fix | Higher-layer check |
|---|---|---|---|---|
| C31 | I pushed `2c01139` after `check.sh` alone. The repo-level tests (`tests/repo`) were not run, and CI failed on a requirement with no feature row. | ran half the suite before a push | Map the requirement | `scripts/check-all.sh` runs both suites; use it before every push |
| C32 | My new `runs_agent_code` check also counted `full`. That second refusal hid the original `full` check from its test, and Phase 1's `full-without-opt-in` mutant survived (check-all at `d057da7`, before any push). | a new guard overlapping an old one masks the old one's mutant | One check per concern: `runs_agent_code` means only agent-written code | The existing mutant run caught it; nothing new needed |

## 2026-12-09 — defect 5 (subagent in a worktree, reviewed and cherry-picked)
- The pid file records the start time: `/proc/<pid>/stat` field 22 on Linux, the `GetProcessTimes` creation FILETIME on Windows.
- A kill needs a matching start time, plus a matching command line where readable. An unreadable start time, or an old record without one, is not killed: the record is dropped and a warning logged.
- macOS: no reader, so it fails closed and orphans are never auto-killed there. macOS is not in CI.
- The Windows reader and its test run only in Windows CI.
| C33 | Restructuring orphaned mutant anchors twice: `verifier-checks-out-head-not-the-sha` (3.2) and `precondition-ignores-missing-fields` (5.2, already committed). Phase 1's never-dead-letter was the first time, so this is the second occurrence. | an edit moves code a mutant is anchored to | Re-anchored both | Twice rule: `test_every_mutant_target_occurs_exactly_once` checks every anchor in memory in the ordinary suite; on its first run it found the 5.2 orphan my grep had missed |

## 2026-12-09 10:05 UTC — risks 7, 8, 9, 10 and 15
- **Done:**
  - 7: `final` needs a passing verdict on the current handoff.
  - 8: the gate takes the role from the runner.
  - 9: ping checks stored inputs; a steer answers only its recipient's questions.
  - 10: budgets are checked before each call, retries included.
  - 15: the version probe gets the child environment.
- **Not done in risk 10:** reserving GPU-hours across parallel jobs. Each job still sees the run's full remaining GPU-hours, so two parallel jobs can overshoot by one job's worth. That needs a reservation table, and it belongs with backlog 5 (job-events).
- **Risk 7 decision:** a node labelled `verifier` whose runner never states a verdict now blocks `final`. This is strict, as steering asked. One Phase 1 test, `test_override_allowed_and_recorded`, gave its verifier no verdict; it now states `pass`.

## Corrections (continued, review checkpoint)

| # | What went wrong | Class | Fix | Higher-layer check |
|---|---|---|---|---|
| C34 | `git revert ... \| tail -1; git commit --amend` hid the revert's failure. The amend then rewrote the already-pushed archive commit locally, with identical content but a wrong message. This is the second hidden-failure chain; the first was Phase 1's heredoc after a failing `cp`. | a write step's failure hidden by a pipe or `;` | Reset to the pushed commit (`git diff` empty), then redid the revert and read its output | Not mechanical. Rule for myself: never pipe a git write command, and run `git log -2` after each one. The pushed history was never touched. |

## 2026-12-09 10:40 UTC — section 7 (review checkpoint) done
- **Done:**
  - 7.1: the gate runs in its own checkout.
  - 7.2: the mailbox and console token stay outside every workdir, and the token is redacted.
  - 7.3: the final gate counts only verdicts from applied calls.
  - 7.4:
    - The gate drops every other `XDG_*`.
    - The probe adds a chained-write case. Rerun on 2.1.303 and 2.1.340: 0 of 33 fail, nothing written outside. This ran during the suspension (stand-in API, no real login), as D-away-17.
    - A bypass and allow-flag check now covers every runner spec.
    - The console reply recipient was confirmed correct.
- **Watch out:** the 7.4 XDG edit orphaned the `gate-keeps-homedrive` anchor. The anchor test from C33 caught it in the ordinary suite before any mutant run. That is the check working, not a new correction.
- **D-away-18:** steering's re-review (of `c2d1bbc`) asks for a follow-up change, `containment-followup`. Its items 3 (rejected-call verdicts) and part of 6 (cover every runner spec) were already in this section as 7.3 and 7.4, and so was the token redaction in item 7. I finished section 7 here, kept this change's scope, and re-archive it. The rest of the list goes to `containment-followup`: the strip after the gate, opencode and codex edit, gate `None` and a reserved `gate`, instruction files, wider shell-scope cases, the job pidfile and image, a required `change_id`, and refusing unprobed CLIs. Conservative choice: no item is dropped, and nothing already reviewed is rewritten.
