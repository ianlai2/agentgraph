"""Prove the core tests catch regressions (design D7).

Each named mutant is a small source patch that breaks one behaviour. For each, this script makes a
fresh copy of graph/, applies the patch there (never to the real tree), and runs the test that is
supposed to catch it. A mutant must be *killed*: its test must fail.

- Every patch target must occur exactly once in its file; otherwise the mutant is reported as
  `missing` (the code moved and the mutant needs updating), separately from a surviving mutant.
- The unmutated copy must pass every target test first (`baseline`), so a failure means the mutant.

Usage: python scripts/prove_tests.py [--only NAME ...] [--jobs N]
Exit code: 0 only if every mutant is killed and none is missing.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[1]
ORC = "agentgraph/core/orchestrator.py"
CTL = "agentgraph/core/control.py"
TYPES = "agentgraph/core/types.py"
PROCS = "agentgraph/runners/procs.py"
ENV = "agentgraph/runners/env.py"
HEADLESS = "agentgraph/runners/headless.py"
SPECS_ = "agentgraph/runners/cli_specs.py"
RSPECS = "agentgraph/runners/specs.py"
JOB = "agentgraph/runners/job.py"
WT = "agentgraph/runners/worktree.py"
WIN_NO_UNLOCK = (
    WT,
    "        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)\n",
    "        pass\n",
)  # never locked, so never unlocked
CLI = "agentgraph/cli.py"
TOY = "agentgraph/examples/toy_ml_graph.py"
SCRIPTED = "agentgraph/runners/scripted.py"
HANDOFF_ = "agentgraph/runners/handoff.py"
SANDBOX_ = "agentgraph/runners/sandbox.py"
VERIFY = "scripts/verify_graph.py"
DEMO = "agentgraph/examples/demo_graph.py"
HEADLESS_ = "agentgraph/runners/headless.py"
CONSOLE = "agentgraph/console/server.py"
NOTIFY = "agentgraph/notify.py"
CONTROL = "agentgraph/core/control.py"
DOCKERFILE = "deploy/Dockerfile"
CODEX_PROBE = "scripts/codex_probe.py"
GATE_PROBE = "agentgraph/runners/kernel_probe.py"
CPROBE = "scripts/containment_probe.py"


@dataclass
class Mutant:
    name: str
    test: str  # pytest node id, relative to graph/
    edits: list[tuple[str, str, str]] = field(default_factory=list)  # (file, target, replacement)
    platform: str | None = None  # "posix" or "win32": only meaningful (and only run) there
    # Exception types (exact names) that are this defect's specified symptom, where the target names it
    # as expected; a name, import, syntax or attribute error never is (NEVER_EXPECTED).
    expect: tuple[str, ...] = ()
    why: str = ""  # why each expected type is the defect's own symptom (shown in the harness sweep's list)
    # Why this kill must follow a real wait running out (a real process's own time), when it does: a stated
    # limit, named in the PR body. Without it a kill whose call sat idle past IDLE_LIMIT does not count.
    waits: str = ""


MUTANTS = [
    Mutant(
        "edges-not-checked",
        "tests/core/test_edges.py::test_message_to_non_neighbour_is_rejected",
        [(ORC, 'if s["to"] not in node.can_message:', "if False:")],
    ),
    Mutant(
        "anyone-may-finish",
        "tests/core/test_edges.py::test_non_finisher_cannot_finish",
        [(ORC, 'if action.get("final") and not node.can_finish:', "if False:")],
    ),
    Mutant(
        "no-heartbeat",
        "tests/core/test_leases.py::test_long_run_keeps_its_lease_and_runs_once",
        [(ORC, "every = self.limits.lease_seconds / 3", "every = self.limits.lease_seconds * 100")],
    ),
    Mutant(
        "expired-lease-never-reclaimed",
        "tests/core/test_leases.py::test_crashed_workers_messages_are_retried",
        [
            (
                ORC,
                "\" (m.status='queued' OR (m.status='leased' AND m.lease_until<?)) AND m.attempts<?\"",
                "\" (m.status='queued' AND m.lease_until<?) AND m.attempts<?\"",
            ),
        ],
    ),
    Mutant(
        "no-fencing",
        "tests/core/test_leases.py::test_stale_worker_cannot_complete_reclaimed_work",
        [(ORC, "if done.rowcount != 1:", "if False:")],
    ),
    Mutant(
        "lost-lease-not-noticed",
        "tests/core/test_leases.py::test_lost_lease_cancels_the_runner",
        [(ORC, "if renewed < len(fence):", "if False:")],
    ),
    Mutant(
        "no-backoff",
        "tests/core/test_retry.py::test_retry_waits_with_exponential_backoff",
        [(ORC, "delay = min(self.limits.lease_seconds, self.limits.retry_base * 2 ** (token - 1))", "delay = 0")],
    ),
    Mutant(
        "never-dead-letter",
        "tests/core/test_retry.py::test_retries_exhausted_dead_letters",
        [(ORC, "if not retry or token >= self.limits.max_attempts:", "if token >= self.limits.max_attempts + 100:")],
    ),
    Mutant(
        "ignore-call-budget",
        "tests/core/test_budgets.py::test_call_budget",
        [(ORC, 'if run["calls"] >= self.limits.max_calls:', "if False:")],
    ),
    Mutant(
        "ignore-hop-budget",
        "tests/core/test_budgets.py::test_hop_budget",
        [(ORC, "if hops > self.limits.max_hops:", "if False:")],
    ),
    Mutant(
        "ignore-token-budget",
        "tests/core/test_budgets.py::test_token_budget",
        [(ORC, 'if lim.max_tokens is not None and run["tokens"] >= lim.max_tokens:', "if False:")],
    ),
    Mutant(
        "ignore-gpu-budget",
        "tests/core/test_budgets.py::test_gpu_hours_budget",
        [(ORC, 'if lim.max_gpu_hours is not None and run["gpu_hours"] >= lim.max_gpu_hours:', "if False:")],
    ),
    Mutant(
        "no-stall-detection",
        "tests/core/test_stall.py::test_a_run_that_went_quiet_after_dead_lettering_ends_dead_lettered",
        [(ORC, 'if not live and now - run["updated"] > self.limits.stall_seconds:', "if False:")],
    ),
    Mutant(
        "human-wait-counts-as-stall",
        "tests/core/test_stall.py::test_waiting_on_the_human_is_not_a_stall",
        [
            (
                ORC,
                "\"SELECT COUNT(*) c FROM messages WHERE run_id=? AND status IN ('queued','leased')\", (run[\"id\"],)",
                "\"SELECT COUNT(*) c FROM messages WHERE run_id=? AND status IN ('queued','leased') AND recipient!='human'\", (run[\"id\"],)",
            )
        ],
    ),
    Mutant(
        "duplicate-questions-allowed",
        "tests/core/test_idempotency.py::test_duplicate_question_suppressed",
        [(ORC, 's["to"] == HUMAN\n', 'False and s["to"] == HUMAN\n')],
    ),
    Mutant(
        "pause-ignored",
        "tests/core/test_control.py::test_pause_holds_work_until_resume",
        [(ORC, "r.status='running' AND", "r.status IN ('running','paused') AND")],
    ),
    Mutant(
        "stalled-run-not-revived",
        "tests/core/test_control.py::test_instruction_revives_a_run_that_went_quiet",
        [(CTL, 'if st["status"] in QUIET:', "if False:")],
    ),
    Mutant(
        "answer-leaves-question-open",
        "tests/core/test_control.py::test_answer_clears_the_question",
        [(CTL, "if sender == HUMAN:", "if False:")],
    ),
    Mutant(
        "cancel-does-not-discard",
        "tests/core/test_cancel.py::test_action_after_cancel_is_discarded",
        # Three independent guards discard a cancelled run's late action: the heartbeat stops the runner, the
        # cancel marks its messages so the fence refuses, and `_apply` checks the run. Any one suffices, so
        # this broken variant removes all three (mailbox review, 2).
        [
            (ORC, 'return "cancelled", woken, st["hops"]', "pass"),
            (ORC, "            if ended:\n", "            if False:\n"),
            (
                CONTROL,
                "\"UPDATE messages SET status='cancelled' WHERE run_id=? AND status IN ('queued','leased')\", (run_id,)",
                '"SELECT ?", (run_id,)',
            ),
        ],
    ),
    Mutant(
        "invalid-output-misclassified",
        "tests/core/test_run_records.py::test_invalid_output_is_classified_and_retried",
        [
            (
                TYPES,
                'class InvalidAction(RunnerFailure):\n    outcome = "invalid_action"',
                'class InvalidAction(RunnerFailure):\n    outcome = "runner_error"',
            )
        ],
    ),
    Mutant(
        "records-in-mailbox",
        "tests/core/test_run_records.py::test_records_outlive_the_mailbox",
        [
            (
                ORC,
                'runs_db = runs_db or os.path.join(os.path.dirname(os.path.abspath(db_path)), "runs.db")',
                "runs_db = db_path",
            )
        ],
    ),
    Mutant(
        "no-vendor-gate",
        "tests/core/test_vendor_gate.py::test_same_vendor_verifier_refused",
        [(ORC, "    for c, i in same_vendor_pairs(nodes):\n        raise", "    for c, i in []:\n        raise")],
    ),
    Mutant(
        "vendor-from-the-cli",
        "tests/runners/test_vendor_from_model.py::test_the_same_cli_with_models_of_different_vendors_passes",
        [(HEADLESS_, "self.vendor: str | None = vendor_of_model(model)", "self.vendor: str | None = self.spec.vendor")],
        expect=("ValueError",),
        why="the vendor gate refuses a pair of models it must pass",
    ),
    Mutant(
        "vendor-from-the-cli-misses-one-vendor-on-two-clis",
        "tests/runners/test_vendor_from_model.py::test_different_clis_with_models_of_one_vendor_are_refused",
        [(HEADLESS_, "self.vendor: str | None = vendor_of_model(model)", "self.vendor: str | None = self.spec.vendor")],
    ),
    Mutant(
        "an-unknown-vendor-is-allowed",
        "tests/runners/test_vendor_from_model.py::test_no_pinned_model_or_an_unknown_vendor_is_refused",
        [
            (
                ORC,
                """if _role(n) in ("implementer", *CHECKERS) and not getattr(n.runner, "vendor", None):""",
                "if False:",
            )
        ],
    ),
    Mutant(
        "an-unknown-prefix-is-skipped",
        "tests/runners/test_vendor_from_model.py::test_the_vendor_is_read_from_the_model",
        [
            (
                SPECS_,
                "            return None  # a prefix nobody reviewed",
                "            continue  # a prefix nobody reviewed",
            )
        ],
    ),
    Mutant(
        "a-contradicting-prefix-is-ignored",
        "tests/runners/test_vendor_from_model.py::test_the_vendor_is_read_from_the_model",
        [(SPECS_, "if family is None or (declared and declared != {family}):", "if family is None:")],
    ),
    Mutant(
        "only-a-verifier-is-gated",
        "tests/core/test_vendor_gate.py::test_a_judge_or_an_auditor_is_gated_like_a_verifier",
        [(ORC, "        if _role(c) in CHECKERS\n", '        if _role(c) == "verifier"\n')],
    ),
    Mutant(
        "a-same-vendor-pass-counts",
        "tests/core/test_vendor_gate.py::test_override_allowed_and_recorded",
        [(ORC, 'capped = node.name in self.same_vendor and meta.get("verdict") == "pass"', "capped = False")],
    ),
    Mutant(
        "the-verdict-artifact-keeps-a-same-vendor-pass",
        "tests/core/test_vendor_gate.py::test_a_same_vendor_pass_is_capped_everywhere_it_is_read",
        [
            (
                ORC,
                "            if capped:\n                action = _cap_verdict_artifact(action)",
                "            if False:\n                action = _cap_verdict_artifact(action)",
            )
        ],
    ),
    Mutant(
        "a-same-vendor-run-ends-like-any-other",
        "tests/core/test_vendor_gate.py::test_override_allowed_and_recorded",
        [(ORC, "if mark == SAME_VENDOR_END:", "if False:")],
    ),
    Mutant(
        "notify-misses-an-inconclusive-run",
        "tests/test_notify.py::test_every_way_a_run_ends_is_published",
        [  # codex's whole-PR read of PR 5, row 1.6: placeholders and values both lose it, so the query still runs
            (NOTIFY, "'?' * len(RUN_ENDS)", "'?' * (len(RUN_ENDS) - 1)"),
            (
                NOTIFY,
                "(last_evt, mx, HUMAN, *RUN_ENDS),",
                "(last_evt, mx, HUMAN, *(s for s in RUN_ENDS if s != 'inconclusive')),",
            ),
        ],
    ),
    Mutant(
        "the-console-has-no-inconclusive-style",
        "tests/test_notify.py::test_every_way_a_run_ends_is_published",
        [(CONSOLE, ".inconclusive,.ungated,.accepted{background:#a3a3a333}", "")],
    ),
    Mutant(
        "a-run-end-left-off-the-list",
        "tests/test_notify.py::test_the_orchestrator_ends_a_run_only_with_a_listed_status",
        [
            (
                ORC,
                '    "failed",\n    "stalled",\n    "inconclusive",\n',
                '    "failed",\n    "inconclusive",\n',
            )
        ],
    ),
    Mutant(
        "a-same-vendor-run-is-not-published",
        "tests/test_notify.py::test_a_run_that_ended_on_a_same_vendor_verdict_is_published_without_a_pass_mark",
        [(NOTIFY, 'if kind == "inconclusive":', "if False:")],
    ),
    Mutant(
        "override-not-recorded",
        "tests/core/test_vendor_gate.py::test_override_allowed_and_recorded",
        [(ORC, "same_vendor_override=self.limits.allow_same_vendor,", "same_vendor_override=False,")],
    ),
    Mutant(
        "agents-answer-the-human",
        "tests/core/test_human_gate.py::test_question_to_human_is_never_claimed_by_an_agent",
        [
            (ORC, '" WHERE m.recipient=? AND', "\" WHERE (m.recipient=? OR m.recipient='human') AND"),
            (
                ORC,
                '" WHERE recipient=? AND run_id=? AND"',
                "\" WHERE (recipient=? OR recipient='human') AND run_id=? AND\"",
            ),
        ],
    ),
]

MUTANTS += [
    Mutant(
        "no-process-group",
        "tests/runners/test_procs.py::test_timeout_kills_the_tree",
        [(PROCS, 'kwargs["start_new_session"] = True', 'kwargs["start_new_session"] = False')],
        platform="posix",
        waits="a grandchild left alive is seen only by waiting for it to die (wait_gone's 5 s)",
    ),
    Mutant(
        "no-job-object",
        "tests/runners/test_procs.py::test_timeout_kills_the_tree",
        [
            (PROCS, "info.BasicLimitInformation.LimitFlags = 0x2000", "info.BasicLimitInformation.LimitFlags = 0"),
            (PROCS, "                self.job.terminate()", "                pass"),
        ],
        platform="win32",
        waits="a grandchild left alive is seen only by waiting for it to die (wait_gone's 5 s)",
    ),
    Mutant(
        "no-output-cap",
        "tests/runners/test_procs.py::test_output_is_capped_and_decoded",
        [(PROCS, "if size <= cap:", "if True:")],
    ),
    Mutant(
        "secrets-inherited",
        "tests/runners/test_env.py::test_secrets_are_not_inherited_even_when_allowlisted",
        [(ENV, "        if k in DENY:\n            continue\n", "")],
    ),
    Mutant(
        "no-redaction",
        "tests/runners/test_env.py::test_redaction_of_token_shapes_and_secret_values",
        [("agentgraph/core/redaction.py", 'out = _TOKEN_SHAPES.sub("[redacted]", out)', "out = out")],
    ),
    Mutant(
        "prompt-not-on-stdin",
        "tests/runners/test_headless.py::test_hostile_goal_goes_on_stdin_only",
        [(HEADLESS, "stdin_path=inv.stdin_path,", "stdin_path=None,")],
    ),
    Mutant(
        "auth-not-classified",
        "tests/runners/test_headless.py::test_auth_failures_are_classified",
        [(HEADLESS, "if AUTH.search(blob):", "if False:")],
        expect=("RunnerError",),
        why="the generic runner error comes in place of the auth error the test names",
    ),
    Mutant(
        "rate-limit-not-classified",
        "tests/runners/test_headless.py::test_rate_limits_are_classified",
        [(HEADLESS, "if RATE.search(blob):", "if False:")],
        expect=("RunnerError",),
        why="the generic runner error comes in place of the rate-limit error the test names",
    ),
    Mutant(
        "sessions-not-kept",
        "tests/runners/test_resume.py::test_second_claude_invocation_resumes",
        [(HEADLESS, "self._sessions[(ctx.run_id, ctx.agent)] = p.session_id", "pass")],
    ),
    Mutant(
        "session-ids-not-validated",
        "tests/runners/test_cli_specs.py::test_malformed_session_id_starts_fresh",
        [(SPECS_, "resume = valid_session(cli, session_id)", "resume = bool(session_id)")],
    ),
    Mutant(
        "full-without-opt-in",
        "tests/runners/test_permissions.py::test_full_without_opt_in_is_refused",
        [(ORC, 'if "full" in levels and not limits.allow_full:', "if False:")],
    ),
    Mutant(
        "missing-cli-not-caught",
        "tests/runners/test_specs.py::test_missing_cli_fails_naming_agent_and_cli",
        [
            (
                RSPECS,
                "if not exe:",
                "if not exe:\n        exe = spec.exe  # the bare name, started as if it were there\n    if False:",
            )
        ],
    ),
    Mutant(
        "gpu-budget-only-after-the-job",
        "tests/runners/test_job.py::test_gpu_budget_reached_mid_job_kills_it",
        [(JOB, "            if self.gpus and not charge():", "            if False:")],
    ),
    Mutant(
        "orphans-left-running",
        "tests/runners/test_job.py::test_orphan_is_killed_before_the_retry_starts",
        [(JOB, "if kill_orphan(rec_path):", "if False:")],
    ),
    Mutant(
        "verifier-checkout-writable",
        "tests/runners/test_worktree.py::test_verifier_sees_exactly_the_handed_off_sha",
        [(WT, "_set_writable(path, False)", "pass")],
    ),
    Mutant(
        "verifier-gets-wrong-sha",
        "tests/runners/test_worktree.py::test_verifier_sees_exactly_the_handed_off_sha",
        [
            (
                WT,
                '_git(self.repo, "worktree", "add", "--detach", str(path), full)',
                '_git(self.repo, "worktree", "add", "--detach", str(path), "HEAD")',
            )
        ],
    ),
    Mutant(
        "cleanup-removes-everything",
        "tests/runners/test_worktree.py::test_cleanup_removes_only_what_the_graph_created",
        [
            (
                WT,
                "for p in self._created():",
                'for p in [ln.split()[0] for ln in _git(self.repo, "worktree", "list").splitlines()[1:]]:',
            )
        ],
    ),
    Mutant(
        "dry-run-start-writes",
        "tests/cli/test_dry_run.py::test_dry_run_start_writes_nothing",
        [
            (
                CLI,
                '    if args.dry_run:\n        print_plan(plan(nodes), args.json, f"start',
                '    if False:\n        print_plan(plan(nodes), args.json, f"start',
            )
        ],
    ),
    Mutant(
        "dry-run-steering-writes",
        "tests/cli/test_dry_run.py::test_dry_run_steering_writes_nothing",
        [
            (
                CLI,
                '    if args.dry_run:\n        print(f"dry run: would',
                '    if False:\n        print(f"dry run: would',
            )
        ],
    ),
    Mutant(
        "dry-run-argv-not-the-workers",
        "tests/cli/test_dry_run.py::test_dry_run_prints_the_same_argv_the_worker_uses",
        [(CLI, 'workdir=n.workdir), "<scratch>").argv', 'workdir=n.workdir), "<scratch>").argv[:-1]')],
    ),
    Mutant(
        "unknown-entry-accepted",
        "tests/cli/test_commands.py::test_unknown_entry_is_refused",
        [(CLI, "if entry is not None and entry not in", "if False and entry not in")],
    ),
    Mutant(
        "status-creates-the-db",
        "tests/cli/test_status.py::test_status_without_a_database",
        [
            (
                CLI,
                '    if not os.path.exists(path):\n        return None\n    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro"',
                '    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=rwc"',
            )
        ],
    ),
    Mutant(
        "serve-without-workers",
        "tests/cli/test_serve.py::test_serve_runs_workers_console_and_stops_cleanly",
        [(CLI, "    orc.start()\n", "")],
        waits="a real `graph serve` process: a run nobody works is seen only by its not ending",
    ),
    Mutant(
        "serve-ignores-sigint",
        "tests/cli/test_serve.py::test_serve_runs_workers_console_and_stops_cleanly",
        [(CLI, "add_signal_handler(sig, stop.set)", "add_signal_handler(sig, lambda: None)")],
        platform="posix",
        waits="a real `graph serve` process: one that ignores the signal is seen only by its not stopping",
    ),
    Mutant(
        "console-reads-without-token",
        "tests/test_console_api.py::test_api_needs_the_token",
        [
            (
                CONSOLE,
                "if not self._authed():\n                    return self._json(401",
                "if False:\n                    return self._json(401",
            )
        ],
    ),
    Mutant(
        "console-accepts-form-posts",
        "tests/test_console_api.py::test_api_needs_the_token",
        [(CONSOLE, ' or self.headers.get("Content-Type") != "application/json"', "")],
    ),
    Mutant(
        "unknown-agent-accepted",
        "tests/test_console_api.py::test_unknown_agent_is_refused",
        [(CONTROL, "if known and name not in known and name != HUMAN:", "if False:")],
    ),
    Mutant(
        "notify-scans-past-its-mark",
        "tests/test_notify.py::test_an_event_written_during_a_poll_is_reported_exactly_once",
        [(NOTIFY, "e.id>? AND e.id<=? AND", "e.id>? AND e.id<=?+1e18 AND")],
    ),
    Mutant(
        "notify-replays-on-restart",
        "tests/test_notify.py::test_restart_does_not_replay_old_notifications",
        [(NOTIFY, 'last_msg = db.execute("SELECT COALESCE(MAX(id),0) FROM messages").fetchone()[0]', "last_msg = 0")],
    ),
    Mutant(
        "dockerfile-copies-missing-path",
        "tests/test_deploy.py::test_every_path_the_dockerfile_copies_exists",
        [(DOCKERFILE, "COPY agentgraph ./agentgraph", "COPY src ./agentgraph")],
    ),
    Mutant(
        "headless-session-not-recorded",
        "tests/runners/test_contract.py::test_scripted_and_headless_interchangeable",
        [(HEADLESS_, '            "session_id": p.session_id,', '            "session_id": None,')],
    ),
    Mutant(
        "legacy-spec-gets-a-generic-error",
        "tests/test_migration.py::test_old_spec_names_the_new_form",
        [(RSPECS, "if kind in LEGACY:", "if False:")],
    ),
    Mutant(
        "path-checked-before-spec-form",
        "tests/test_migration.py::test_old_models_env_fails_at_graph_load",
        [(DEMO, "        parse_spec(name, spec)\n", "        pass\n")],
    ),
    Mutant(
        "verify-drives-past-a-question",
        "tests/test_verify_graph.py::test_a_question_for_the_human_stops_the_drive_unanswered",
        [(VERIFY, "            if asks:\n                break", "            if False:\n                break")],
        waits="a real verify-graph run in its own process, driven until its --timeout",
    ),
    Mutant(
        "verify-ignores-failing-tests",
        "tests/test_verify_graph.py::test_failing_tests_fail_the_verification",
        [(VERIFY, '            doc["tests"] is None or doc["tests"]["exit_code"] == 0,\n', "            True,\n")],
    ),
    Mutant(
        "verify-leaves-the-mailbox",
        "tests/test_verify_graph.py::test_the_mailbox_is_removed_unless_kept",
        [(VERIFY, "            shutil.rmtree(tmp, ignore_errors=True)\n", "")],
    ),
    Mutant(
        "graph-chatter-corrupts-json",
        "tests/cli/test_dry_run.py::test_dry_run_json_is_pure_json_and_the_flag_works_after_the_command",
        [(CLI, "contextlib.redirect_stdout(sys.stderr)", "contextlib.nullcontext()")],
        expect=("JSONDecodeError",),
        why="the dry run's output no longer parses as JSON: the defect itself",
    ),
    Mutant(
        "shutdown-drops-the-in-flight-record",
        "tests/core/test_run_records.py::test_a_call_in_flight_at_shutdown_is_still_recorded",
        [
            (
                ORC,
                '        except asyncio.CancelledError:  # workers stopping: record the call, then let the task end\n            outcome, err, stopping = "cancelled", "workers stopped while the runner was working", True\n',
                "",
            )
        ],
    ),
    Mutant(
        "start-traceback-on-unknown-agent",
        "tests/cli/test_commands.py::test_start_against_a_database_of_another_graph",
        [
            (
                CLI,
                "    except ValueError as e:  # e.g. the database was registered",
                "    except KeyError as e:  # e.g. the database was registered",
            )
        ],
    ),
    Mutant(
        "custom-graph-gets-demo-limits",
        "tests/cli/test_serve.py::test_a_custom_graph_gets_live_limits_not_the_demos",
        [(CLI, 'if mode(args) == "scripted" and not args.graph:', 'if mode(args) == "scripted":')],
    ),
    Mutant(
        "demo-never-retries",
        "tests/test_demo_scripted.py::test_the_demo_shows_a_retry_and_always_finishes",
        [(SCRIPTED, "ctx.attempt <= self.fail_first_attempts or ", "")],
    ),
    Mutant(
        "handoff-commits-as-the-caller",
        "tests/runners/test_handoff.py::test_env_has_no_personal_identity_leak",
        [(HANDOFF_, "if k not in _GIT_IDENTITY_ENV}", "}")],
    ),
    Mutant(
        "verifier-checks-out-head-not-the-sha",
        "tests/runners/test_handoff.py::test_verifier_runs_in_a_read_only_checkout_of_the_handed_off_sha",
        [
            (
                HANDOFF_,
                "path = repo.verifier(sha)",
                'path = repo.verifier(_git(Path(ctx.workdir or "."), "rev-parse", "main"))',
            )
        ],
    ),
    Mutant(
        "verifier-trusts-a-garbled-handoff",
        "tests/runners/test_handoff.py::test_verifier_refuses_a_bad_handoff_before_checking_anything_out",
        [  # a garbled handoff falls back to the branch head, so the verifier checks out and runs it
            (
                HANDOFF_,
                "        if sha is None:\n            raise InvalidAction(",
                '        if sha is None:\n            handoff = {"branch": self.change_id}\n'
                '            sha = parse_commit(_git(Path(ctx.workdir or "."), "rev-parse", self.change_id))\n'
                "        if sha is None:\n            raise InvalidAction(",
            )
        ],
    ),
    Mutant(
        "gate-result-from-the-agent",
        "tests/runners/test_handoff.py::test_verifier_runs_the_test_gate_itself_and_shows_the_agent",
        [(HANDOFF_, '"gate_result": gate,', '"gate_result": "pass",')],
    ),
    Mutant(
        "wrapper-hides-the-vendor",
        "tests/runners/test_handoff.py::test_wrappers_keep_the_safety_gates",
        [(HANDOFF_, "self.vendor: str | None = inner.vendor", "self.vendor: str | None = str(id(self))")],
    ),
    Mutant(
        "raw-output-unredacted",
        "tests/runners/test_headless.py::test_raw_output_is_kept_redacted_when_asked",
        [(HEADLESS_, "write_bytes(redact(stdout, limit=len(stdout) + 1).encode(", "write_bytes((stdout).encode(")],
    ),
    Mutant(
        "toy-graph-without-handoff",
        "tests/runners/test_toy_graph.py::test_rehearsal_of_the_real_run",
        [(TOY, 'ImplementerHandoff(make("implementer", "edit"), change)', 'make("implementer", "edit")')],
        waits="a real verify-graph run in its own process, which ends only when the run goes quiet",
    ),
    # C23 graph-topology: a node's input is a precondition checked in code, never retried.
    Mutant(
        "send-to-a-node-without-its-input",
        "tests/core/test_preconditions.py::test_a_send_to_a_node_whose_input_is_missing_is_rejected_by_name",
        [(ORC, "if missing := _missing(target, board):", 'if missing := "":')],
    ),
    Mutant(
        "precondition-ignores-missing-fields",
        "tests/core/test_preconditions.py::test_a_send_to_a_node_whose_input_is_missing_is_rejected_by_name",
        [
            (
                CTL,
                "if absent := [f for f in fields if not (isinstance(doc.get(f), str) and doc[f])]:",
                "if absent := []:",
            )
        ],
    ),
    Mutant(
        "node-invoked-without-its-input",
        "tests/core/test_preconditions.py::test_a_node_is_never_invoked_without_its_input_and_no_call_is_spent",
        [(ORC, "if missing := _missing(node, arts):", 'if missing := "":')],
    ),
    Mutant(
        "missing-input-retried-before-the-call",
        "tests/core/test_preconditions.py::test_a_node_is_never_invoked_without_its_input_and_no_call_is_spent",
        [(ORC, "fence, err, retry=False)", "fence, err, retry=True)")],
    ),
    Mutant(
        "missing-input-retried-after-the-call",
        "tests/core/test_preconditions.py::test_a_runner_that_finds_its_input_missing_is_not_retried",
        [(ORC, "retry=outcome != PreconditionMissing.outcome)", "retry=True)")],
    ),
    Mutant(
        "retry-not-told-why",
        "tests/core/test_preconditions.py::test_a_retry_is_told_why_the_previous_attempt_was_rejected",
        [(ORC, '"\\n".join(dict.fromkeys(m["error"] for m in batch if m["error"])),', '"",')],
    ),
    Mutant(
        "prompt-hides-the-retry-error",
        "tests/core/test_preconditions.py::test_a_retry_is_told_why_the_previous_attempt_was_rejected",
        [("agentgraph/core/prompt.py", "if inp.retry_error", "if False")],
    ),
    Mutant(
        "verifier-declares-no-input",
        "tests/runners/test_handoff.py::test_the_verifier_declares_the_handoff_it_needs",
        [(HANDOFF_, '= {HANDOFF: ["branch", "sha"]}', "= {}")],
    ),
    Mutant(
        "missing-handoff-is-retryable",
        "tests/runners/test_handoff.py::test_verifier_refuses_a_bad_handoff_before_checking_anything_out",
        [
            (
                HANDOFF_,
                'raise PreconditionMissing(f"no {HANDOFF!r} artifact',
                'raise InvalidAction(f"no {HANDOFF!r} artifact',
            )
        ],
        expect=("InvalidAction",),
        why="the retryable error comes in place of the missing precondition the test names",
    ),
    Mutant(
        "verifier-prompt-hides-the-gate",
        "tests/runners/test_handoff.py::test_verifier_runs_the_test_gate_itself_and_shows_the_agent",
        [(HANDOFF_, "inbox=[note, *inp.inbox]", "inbox=inp.inbox")],
    ),
    Mutant(
        "role-prompt-dependencies-not-inlined",
        "tests/runners/test_toy_graph.py::test_every_role_sees_in_full_the_artifacts_its_decision_depends_on",
        [("agentgraph/core/prompt.py", ' or f"`{k}`" in inp.system or k in inp.required}', " or k in inp.required}")],
    ),
    Mutant(
        "serve-ignores-the-call-budget",
        "tests/cli/test_serve.py::test_serve_takes_a_call_budget",
        [(CLI, "limits.max_calls = args.max_calls", "pass")],
    ),
    Mutant(
        "dogfood-runs-without-a-clone",
        "tests/runners/test_dogfood_graph.py::test_the_dogfood_graph_needs_a_clone",
        [("agentgraph/examples/dogfood_graph.py", "    if not workdir:", "    if False:")],
        platform="posix",  # the dogfood tests skip on Windows (the gate runs through sh)
    ),
    Mutant(
        "dogfood-gate-runs-the-wrong-test",
        "tests/runners/test_dogfood_graph.py::test_rehearsal_of_the_dogfood_run",
        [
            (
                "agentgraph/examples/dogfood_graph.py",
                "-p no:cacheprovider {TEST}",
                "-p no:cacheprovider graph/no_such_test.py",
            )
        ],
        platform="posix",  # the dogfood tests skip on Windows (the gate runs through sh)
        waits="a real verify-graph run in its own process, which ends only when the run goes quiet",
    ),
    Mutant(
        "readme-example-drops-the-result",
        "tests/test_readme_graph.py::test_readme_example_runs_to_its_end_ungated",
        [("README.md", 'print(result["status"], result["result"])', 'print(result["status"])')],
    ),
    Mutant(
        "stop-during-cleanup-drops-the-record",
        "tests/core/test_run_records.py::test_a_stop_during_call_cleanup_still_records_the_call",
        [
            (
                ORC,
                "            except asyncio.CancelledError:  # stopped while winding down",
                "            except ZeroDivisionError:  # stopped while winding down",
            )
        ],
    ),
    Mutant(
        "stop-after-apply-drops-the-final",
        "tests/core/test_run_records.py::test_a_stop_during_call_cleanup_still_records_the_call",
        [(ORC, 'if stopping and outcome != "ok":', "if stopping:")],
    ),
    Mutant(
        "coordinator-can-wake-the-verifier",
        "tests/runners/test_toy_graph.py::test_only_the_implementer_can_wake_the_verifier",
        [
            (
                TOY,
                'COORDINATOR, ["implementer"], can_finish=True',
                'COORDINATOR, ["implementer", "verifier"], can_finish=True',
            )
        ],
    ),
    # mailbox-invariants: each invariant of the state machine, broken on purpose.
    Mutant(
        "mbx-completion-ignores-fencing",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [
            (
                ORC,
                "                        raise _LeaseLost()  # rolls the whole transaction back",
                "                        pass",
            )
        ],
    ),
    Mutant(
        "mbx-claim-ignores-run-status",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [(ORC, "\" WHERE m.recipient=? AND r.status='running' AND\"", '" WHERE m.recipient=? AND"')],
    ),
    Mutant(
        "mbx-claim-takes-live-leases",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [
            (
                ORC,
                "(m.status='queued' OR (m.status='leased' AND m.lease_until<?))",
                "(m.status IN ('queued','leased') AND ?>0)",
            ),
            (
                ORC,
                "(status='queued' OR (status='leased' AND lease_until<?))",
                "(status IN ('queued','leased') AND ?>0)",
            ),
        ],
    ),
    Mutant(
        "mbx-stale-failure-dead-letters",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [
            (
                ORC,
                "\"UPDATE messages SET status='dead', error=?, dead_at=? WHERE id=? AND status='leased'\"\n"
                '                        " AND attempts=?"',
                "\"UPDATE messages SET status='dead', error=?, dead_at=? WHERE id=?\"\n"
                '                        " AND attempts<=?"',
            )
        ],
    ),
    Mutant(
        "mbx-dead-letter-one-attempt-early",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [
            (
                ORC,
                "if not retry or token >= self.limits.max_attempts:",
                "if not retry or token >= self.limits.max_attempts - 1:",
            )
        ],
    ),
    Mutant(
        "mbx-cancel-leaves-leased-messages",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [
            (
                CTL,
                "WHERE run_id=? AND status IN ('queued','leased')\", (run_id,)",
                "WHERE run_id=? AND status IN ('queued')\", (run_id,)",
            )
        ],
    ),
    Mutant(
        "mbx-duplicate-send-counts-a-hop",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [(CTL, "    if cur.rowcount != 1:\n        return False\n", "")],
    ),
]

# runner-containment (defect 5): a job orphan is killed only when its identity is verified.
MUTANTS += [
    Mutant(
        "orphan-unverifiable-counts-as-verified",
        "tests/runners/test_job.py::test_unverifiable_orphan_is_left_alone",
        [
            (
                JOB,
                "if not isinstance(live, int) or not isinstance(want, int):\n        return None",
                "if not isinstance(live, int) or not isinstance(want, int):\n        return True",
            )
        ],
    ),
    Mutant(
        "orphan-ignores-start-time",
        "tests/runners/test_job.py::test_orphan_with_another_start_time_is_not_killed",
        [(JOB, "    if live != want:\n        return False", "    if False:\n        return False")],
        platform="posix",
    ),
    Mutant(
        "orphan-windows-start-time-unread",
        "tests/runners/test_job.py::test_windows_orphan_needs_its_creation_time",
        [(JOB, "return (created.dwHighDateTime << 32) | created.dwLowDateTime", "return None")],
        platform="win32",
    ),
]

# runner-containment (C28, C29): what a child agent may do once it runs.
CONTAIN = "tests/runners/test_containment.py"
MUTANTS += [
    Mutant(
        "claude-unscoped-read",  # Phase 1's cli_specs.py:62
        f"{CONTAIN}::test_no_allow_rule_without_a_scope",
        [(SPECS_, 'allow = ["Read(./**)"]', 'allow = ["Read", "Grep", "Glob"]')],
    ),
    Mutant(
        "claude-unscoped-edit-and-git",  # Phase 1's cli_specs.py:64
        f"{CONTAIN}::test_no_allow_rule_without_a_scope",
        [(SPECS_, 'allow.append("Edit(./**)")', 'allow += ["Edit", "Write", "MultiEdit", "Bash(git:*)"]')],
    ),
    Mutant(
        "claude-loads-project-settings",  # Phase 1's cli_specs.py:100
        f"{CONTAIN}::test_claude_children_load_no_settings_files_and_ask_nothing",
        [(SPECS_, 'argv += ["--restricted", "--tools",', 'argv += ["--setting-sources", "project", "--tools",')],
    ),
    Mutant(
        "claude-edit-accepts-edits",
        f"{CONTAIN}::test_claude_children_load_no_settings_files_and_ask_nothing",
        [(SPECS_, 'argv += ["--permission-mode", "dontAsk", *m]', 'argv += ["--permission-mode", "acceptEdits", *m]')],
    ),
    Mutant(
        "claude-edit-gets-shell-without-a-test",
        f"{CONTAIN}::test_a_test_command_is_the_only_shell_an_edit_agent_gets",
        [
            (
                SPECS_,
                'if permission == "edit" and test_command:\n        tools.append("Bash")',
                'if permission == "edit":\n        tools.append("Bash")',
            )
        ],
    ),
    Mutant(
        "scope-check-accepts-bare-tools",
        f"{CONTAIN}::test_the_scope_check_catches_the_phase_1_rules",
        [(SPECS_, 'if not scope or not scope.startswith("./") or ".." in scope:', "if False:")],
    ),
    Mutant(
        "full-is-restricted-too",
        f"{CONTAIN}::test_full_is_not_restricted",
        [
            (
                SPECS_,
                'argv += ["--permission-mode", "bypassPermissions", *m]',
                'argv += ["--restricted", "--permission-mode", "bypassPermissions", *m]',
            )
        ],
    ),
    Mutant(
        "verifier-keeps-agent-config",
        "tests/runners/test_handoff.py::test_a_verifier_checkout_has_no_agent_tool_configuration",
        [
            (
                WT,
                "        _strip_agent_config(path)\n        _set_writable(path, False)",
                "        _set_writable(path, False)",
            )
        ],
    ),
    Mutant(
        "strip-only-at-the-top",
        "tests/runners/test_handoff.py::test_a_verifier_checkout_has_no_agent_tool_configuration",
        [
            (
                WT,
                "                Path(dirpath, name).unlink()",
                "                Path(dirpath, name).unlink()\n        dirnames[:] = []",
            )
        ],
    ),
    Mutant(
        "stripped-paths-not-recorded",
        "tests/runners/test_handoff.py::test_a_verifier_checkout_has_no_agent_tool_configuration",
        [("agentgraph/runners/handoff.py", '"stripped": Worktrees.stripped(path),', '"stripped": [],')],
    ),
    Mutant(
        "agent-code-needs-no-opt-in",
        "tests/runners/test_permissions.py::test_running_agent_written_code_needs_the_opt_in",
        [(ORC, 'if getattr(n.runner, "runs_agent_code", True) and not limits.allow_full:', "if False:")],
    ),
    Mutant(
        "edit-with-tests-is-not-agent-code",
        "tests/runners/test_permissions.py::test_running_agent_written_code_needs_the_opt_in",
        [
            (
                HEADLESS,
                'return self.permission == "edit" and bool(self.test_command)',
                "return False",
            )
        ],
    ),
    Mutant(
        "test-gate-is-not-agent-code",
        "tests/runners/test_permissions.py::test_running_agent_written_code_needs_the_opt_in",
        [
            (
                "agentgraph/runners/handoff.py",
                "return bool(self.test_command) or super().runs_agent_code",
                "return super().runs_agent_code",
            )
        ],
    ),
    Mutant(
        "every-edit-agent-is-agent-code",
        "tests/runners/test_permissions.py::test_an_edit_agent_without_a_test_command_needs_no_opt_in",
        [
            (
                HEADLESS,
                'return self.permission == "edit" and bool(self.test_command)',
                'return self.permission == "edit"',
            )
        ],
        expect=("ValueError",),
        why="the opt-in check refuses an edit agent that runs no agent code",
    ),
    Mutant(
        "gate-sees-the-real-home",
        "tests/runners/test_handoff.py::test_the_test_gate_runs_with_a_throwaway_home",
        [("agentgraph/runners/sandbox.py", "env=gate_env(home),", "env=child_env(),")],
    ),
    Mutant(
        "gate-keeps-homedrive",
        "tests/runners/test_handoff.py::test_the_test_gate_runs_with_a_throwaway_home",
        [("agentgraph/runners/sandbox.py", "if k not in GATE_DROPS and", "if")],
    ),
    Mutant(
        "gate-misses-cli-config-dirs",
        "tests/runners/test_handoff.py::test_the_test_gate_runs_with_a_throwaway_home",
        [
            (
                SANDBOX_,
                '    "CLAUDE_CONFIG_DIR", "CODEX_HOME", "GEMINI_CLI_HOME", "OPENCODE_CONFIG_DIR",\n',
                "",
            )
        ],
    ),
    Mutant(
        "anyone-may-write-the-handoff",
        "tests/core/test_reserved_artifacts.py::test_only_the_producer_may_write_a_reserved_artifact",
        [(ORC, "if owners and node.name not in owners:", "if False:")],
    ),
    Mutant(
        "every-key-is-reserved",
        "tests/core/test_reserved_artifacts.py::test_a_key_nobody_produces_stays_open",
        [(ORC, "if owners and node.name not in owners:", "if node.name not in (owners or []):")],
    ),
    Mutant(
        "implementer-does-not-produce-the-handoff",
        "tests/core/test_reserved_artifacts.py::test_only_the_producer_may_write_a_reserved_artifact",
        [(ORC, 'for key in sorted(getattr(n.runner, "produces", None) or ()):', "for key in ():")],
    ),
    Mutant(
        "verifier-ignores-the-branch-head",
        "tests/runners/test_handoff.py::test_the_verifier_checks_the_handoff_against_the_branch_head",
        [("agentgraph/runners/handoff.py", "        self._check_branch_head(repo, handoff, sha)\n", "")],
    ),
    Mutant(
        "verifier-accepts-any-branch",
        "tests/runners/test_handoff.py::test_the_verifier_checks_the_handoff_against_the_branch_head",
        [("agentgraph/runners/handoff.py", "if branch != self.change_id:", "if False:")],
    ),
    Mutant(
        "verifier-accepts-a-stale-sha",
        "tests/runners/test_handoff.py::test_the_verifier_checks_the_handoff_against_the_branch_head",
        [(HANDOFF_, "if parse_commit(head) != sha:  # the full id", "if False:  # the full id")],
    ),
    Mutant(
        "version-probe-gets-the-whole-environment",
        "tests/runners/test_version_probe.py::test_check_cli_probes_with_the_child_environment",
        [
            (
                RSPECS,
                'run_tree([exe, "--version"], timeout=20, env=child_env())',
                'run_tree([exe, "--version"], timeout=20, env=None)',
            )
        ],
    ),
    Mutant(
        "doctor-probe-gets-the-whole-environment",
        "tests/runners/test_version_probe.py::test_verify_graphs_doctor_probes_with_the_child_environment",
        [("scripts/verify_graph.py", "timeout=20, env=child_env())", "timeout=20)")],
    ),
    Mutant(
        "ping-skips-declared-inputs",
        "tests/core/test_preconditions.py::test_a_ping_to_a_node_whose_input_is_missing_is_refused",
        [(CTL, "if missing := missing_inputs(to, requires, board):", "if missing := False:")],
    ),
    Mutant(
        "declared-inputs-not-stored",
        "tests/core/test_preconditions.py::test_a_ping_to_a_node_whose_input_is_missing_is_refused",
        [(ORC, "self.clock(), json.dumps(_requires(n))),", 'self.clock(), "{}"),')],
    ),
    Mutant(
        "a-steer-answers-every-question",
        "tests/core/test_preconditions.py::test_a_steer_answers_only_the_agent_it_is_sent_to",
        [(CTL, "AND sender=? AND status='queued'", "AND (sender=? OR 1) AND status='queued'")],
    ),
    Mutant(
        "vendor-gate-reads-the-label",
        "tests/runners/test_handoff.py::test_the_vendor_gate_takes_the_role_from_the_runner",
        [(ORC, 'return str(getattr(node.runner, "role", None) or node.role or "")', 'return str(node.role or "")')],
    ),
    Mutant(
        "final-needs-no-verdict",
        "tests/core/test_final_gate.py::test_final_before_any_verdict_is_rejected",
        [
            (
                ORC,
                '            if why:\n                raise InvalidAction(f"{node.name} may not finish the run yet: {why}")',
                "            if False:\n                pass",
            )
        ],
    ),
    Mutant(
        "a-fail-verdict-may-finish",
        "tests/core/test_final_gate.py::test_a_failing_verdict_or_gate_blocks_final",
        [(ORC, """if got["verdict"] not in ("pass", SAME_VENDOR_VERDICT):""", "if False:")],
    ),
    Mutant(
        "a-failed-gate-may-finish",
        "tests/core/test_final_gate.py::test_a_failing_verdict_or_gate_blocks_final",
        [(ORC, """if got["gate_result"] not in PASSABLE:""", "if False:")],
    ),
    Mutant(
        "an-old-verdict-counts",
        "tests/core/test_final_gate.py::test_a_verdict_on_an_older_handoff_does_not_count",
        [(ORC, '            if not _same_commit(got["sha"], want):', "            if False:")],
    ),
    Mutant(
        "a-rejected-calls-verdict-counts",
        "tests/core/test_final_gate.py::test_a_verdict_from_a_rejected_call_does_not_count",
        [(ORC, "f\"AND outcome='ok' AND agent IN", 'f"AND agent IN')],
    ),
    Mutant(
        "every-graph-needs-a-verdict",
        "tests/core/test_final_gate.py::test_a_graph_without_a_verifier_finishes_freely",
        [(ORC, """        if not verifiers:\n            return "", NO_VERIFIER\n""", "")],
    ),
    Mutant(  # codex's whole-PR read of PR 5, row 1.2: a graph with no verifier ends done
        "a-graph-with-no-verifier-ends-done",
        "tests/core/test_gate_isolation.py::test_a_graph_without_a_verifier_ends_ungated_never_done",
        [
            (
                ORC,
                """        if not verifiers:\n            return "", NO_VERIFIER\n""",
                """        if not verifiers:\n            return "", None\n""",
            )
        ],
    ),
    Mutant(
        "budget-checked-only-after-success",
        "tests/core/test_budgets.py::test_retries_stop_at_the_token_budget",
        [
            (
                ORC,
                '        if over := self._over_budget(run_id):  # before the spend, so failing calls can\'t keep spending\n            return self._finish(run_id, "failed", over)\n',
                "",
            )
        ],
    ),
    Mutant(
        "gate-shares-the-agents-checkout",
        "tests/runners/test_handoff.py::test_the_gate_cannot_change_what_the_agent_reviews",
        [
            (
                "agentgraph/runners/handoff.py",
                "        if self.test_command:  # in its own checkout",
                "        path = repo.verifier(sha)\n        if self.test_command:  # in its own checkout",
            ),
            (
                "agentgraph/runners/handoff.py",
                "gate, code, report, isolation = self._gate(repo.verifier(sha, strip=False), ctx)",
                "gate, code, report, isolation = self._gate(path, ctx)",
            ),
            (
                "agentgraph/runners/handoff.py",
                "        inp = dataclasses.replace(inp, artifacts=shown)\n        path = repo.verifier(sha)\n",
                "        inp = dataclasses.replace(inp, artifacts=shown)\n",
            ),
        ],
    ),
    Mutant(
        "mailbox-allowed-in-a-workdir",
        "tests/core/test_preconditions.py::test_the_mailbox_may_not_sit_inside_an_agents_working_directory",
        [(ORC, "        _check_data_outside_workdirs(nodes, [db_path, runs_db])\n", "")],
    ),
    Mutant(
        "mailbox-allowed-in-a-workdir-subdir",
        "tests/core/test_preconditions.py::test_the_mailbox_may_not_sit_inside_an_agents_working_directory",
        [(ORC, "if data == work or work in data.parents:", "if data == work:")],
    ),
    Mutant(
        "console-token-not-redacted",
        "tests/runners/test_env.py::test_the_console_token_is_redacted",
        [("agentgraph/console/server.py", "    register_secret(tok)  #", "    pass  #")],
    ),
    Mutant(
        "gate-keeps-other-xdg-vars",
        "tests/runners/test_handoff.py::test_the_gate_drops_every_other_xdg_variable",
        [(SANDBOX_, ' and not k.startswith("XDG_")}', "}")],
    ),
    Mutant(
        "gemini-edit-runs-yolo",
        "tests/runners/test_containment.py::test_no_contained_runner_bypasses_its_sandbox_or_allows_unscoped_tools",
        [(SPECS_, '"edit": "auto_edit"', '"edit": "yolo"')],
    ),
    Mutant(
        "codex-edit-leaves-the-sandbox",
        "tests/runners/test_containment.py::test_no_contained_runner_bypasses_its_sandbox_or_allows_unscoped_tools",
        [
            (
                SPECS_,
                '"-s", "read-only" if permission == "read-only" else "workspace-write"',
                '"-s", "read-only" if permission == "read-only" else "danger-full-access"',
            )
        ],
    ),
    Mutant(
        "unprobed-cli-may-edit",
        "tests/runners/test_permissions.py::test_an_unprobed_cli_is_refused_at_every_level",
        [(ORC, 'if getattr(n.runner, "unprobed", True) and not limits.allow_unprobed:', "if False:")],
    ),
    Mutant(
        "a-wrapper-hides-an-unprobed-cli",
        "tests/runners/test_permissions.py::test_an_unprobed_cli_is_refused_at_every_level",
        [(HANDOFF_, 'return bool(getattr(self.inner, "unprobed", True))', "return False")],
    ),
    Mutant(
        "unprobed-cli-may-read",
        "tests/runners/test_permissions.py::test_an_unprobed_cli_is_refused_at_every_level",
        [
            (
                "agentgraph/runners/headless.py",
                "        return not self.spec.probed or",
                '        if self.permission == "read-only":\n            return False\n        return not self.spec.probed or',
            )
        ],
    ),
    Mutant(
        "gemini-always-trusts-its-folder",
        "tests/runners/test_cli_specs.py::test_gemini_trusts_its_folder_only_with_the_unprobed_opt_in",
        [("agentgraph/runners/cli_specs.py", '*(["--skip-trust"] if trust_workdir else [])', '"--skip-trust"')],
    ),
    Mutant(
        "build-accepts-any-test-command",
        "tests/runners/test_containment.py::test_a_test_command_that_widens_its_shell_rule_is_refused_when_built",
        [(SPECS_, 'if test_command and (why := scope_problems(f"Bash({test_command}:*)")):', "if False:")],
    ),
    Mutant(
        "inline-interpreter-code-allowed",
        "tests/runners/test_containment.py::test_a_test_command_that_widens_its_shell_rule_is_refused_when_built",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "in INTERPRETERS and (why := _inline_flag(prog, words[i + 1 :])):",
                "in INTERPRETERS and False:",
            ),
        ],
    ),
    Mutant(
        "program-name-not-normalised",
        "tests/runners/test_containment.py::test_a_test_command_that_widens_its_shell_rule_is_refused_when_built",
        [(SPECS_, 'name = re.split(r"[\\\\/]", word)[-1].casefold()', "name = word")],
    ),
    Mutant(
        "inline-check-refuses-python-m",
        "tests/runners/test_containment.py::test_an_ordinary_test_command_still_builds",
        [
            (
                "agentgraph/runners/cli_specs.py",
                '        if word.casefold() in INLINE_FLAGS or word == "-":\n',
                "        if True:\n",
            ),
        ],
        expect=("ValueError",),
        why="the containment check refuses `python -m`, a scoped invocation it must allow",
    ),
    Mutant(
        "codex-resume-leaves-the-sandbox",
        "tests/runners/test_containment.py::test_no_contained_runner_bypasses_its_sandbox_or_allows_unscoped_tools",
        [
            (
                SPECS_,
                """sandbox = ["-c", f"sandbox_mode={'read-only' if permission == 'read-only' else 'workspace-write'}"]""",
                """sandbox = ["-c", f"sandbox_mode={'read-only' if permission == 'read-only' else 'danger-full-access'}"]""",
            )
        ],
    ),
    Mutant(
        "handoff-git-runs-repo-hooks",
        "tests/runners/test_handoff.py::test_the_handoff_commit_runs_no_repo_hook_or_fsmonitor",
        [(HANDOFF_, '["git", *NO_REPO_CODE, "-C", str(cwd), *args]', '["git", "-C", str(cwd), *args]')],
    ),
    Mutant(
        "worktree-git-runs-repo-hooks",
        "tests/runners/test_handoff.py::test_the_handoff_commit_runs_no_repo_hook_or_fsmonitor",
        [(WT, '["git", *NO_REPO_CODE, "-C", str(repo), *args]', '["git", "-C", str(repo), *args]')],
    ),
    Mutant(
        "instructions-reach-the-verifier",
        "tests/runners/test_handoff.py::test_instruction_files_are_stripped_for_the_agent_but_not_the_gate",
        [(WT, "_STRIP = AGENT_CONFIG | AGENT_INSTRUCTIONS", "_STRIP = AGENT_CONFIG")],
    ),
    Mutant(
        "strip-is-case-sensitive",
        "tests/runners/test_handoff.py::test_instruction_files_are_stripped_for_the_agent_but_not_the_gate",
        [(WT, "if name.casefold() in _STRIP:", "if name in _STRIP:")],
    ),
    Mutant(
        "strip-dirs-case-sensitive",
        "tests/runners/test_handoff.py::test_instruction_files_are_stripped_for_the_agent_but_not_the_gate",
        [(WT, "if d.casefold() in _STRIP]", "if d in _STRIP]")],
    ),
    Mutant(
        "the-gate-loses-agents-md",
        "tests/runners/test_handoff.py::test_instruction_files_are_stripped_for_the_agent_but_not_the_gate",
        [(HANDOFF_, "self._gate(repo.verifier(sha, strip=False), ctx)", "self._gate(repo.verifier(sha), ctx)")],
    ),
    Mutant(
        "a-null-gate-may-finish",
        "tests/core/test_final_gate.py::test_a_verdict_that_does_not_say_whether_a_gate_ran_blocks_final",
        [
            (
                ORC,
                """if got["gate_result"] not in PASSABLE:""",
                """if got["gate_result"] not in (*PASSABLE, None):""",
            )
        ],
    ),
    Mutant(
        "no-gate-finish-not-logged",
        "tests/core/test_final_gate.py::test_a_run_may_end_without_a_test_gate_and_says_so",
        [(ORC, "            if mark == INCONCLUSIVE:\n", "            if False:\n")],
    ),
    Mutant(
        "verifier-shown-a-forged-gate",
        "tests/runners/test_handoff.py::test_without_a_test_command_the_verifier_sees_no_gate_and_records_inconclusive",
        [(HANDOFF_, "shown = {k: v for k, v in inp.artifacts.items() if k != GATE}", "shown = dict(inp.artifacts)")],
    ),
    Mutant(
        "no-gate-left-null",
        "tests/runners/test_handoff.py::test_without_a_test_command_the_verifier_sees_no_gate_and_records_inconclusive",
        [(HANDOFF_, '        gate, isolation = "inconclusive", {', "        gate, isolation = None, {")],
    ),
    Mutant(
        "gate-not-reserved",
        "tests/runners/test_handoff.py::test_without_a_test_command_the_verifier_sees_no_gate_and_records_inconclusive",
        [(HANDOFF_, "frozenset({VERDICT, GATE})", "frozenset({VERDICT})")],
    ),
    Mutant(
        "job-record-back-in-the-workdir",
        "tests/runners/test_job.py::test_the_orphan_record_is_kept_out_of_the_jobs_working_directory",
        [
            (
                "agentgraph/runners/job.py",
                'return Path(ctx.state_dir, "jobs", name)',
                "return Path(ctx.workdir or ctx.state_dir, name)",
            )
        ],
    ),
    Mutant(
        "job-runs-without-a-state-dir",
        "tests/runners/test_job.py::test_the_orphan_record_is_kept_out_of_the_jobs_working_directory",
        [
            (
                "agentgraph/runners/job.py",
                "    if not ctx.state_dir:\n        raise RunnerError(",
                "    if False:\n        raise RunnerError(",
            ),
            (  # with no refusal the record falls back to the workdir, so the job runs and nothing is refused
                "agentgraph/runners/job.py",
                '    return Path(ctx.state_dir, "jobs", name)',
                '    return Path(ctx.state_dir or ctx.workdir or ".", "jobs", name)',
            ),
        ],
    ),
    Mutant(
        "orchestrator-gives-jobs-no-state-dir",
        "tests/runners/test_job.py::test_successful_job_reports_metrics",
        [
            (
                ORC,
                "            pool.left,\n            state_dir=self.state_dir,",
                "            pool.left,\n            state_dir=None,",
            )
        ],
    ),
    Mutant(
        "verifier-change-id-optional",
        "tests/runners/test_handoff.py::test_a_verifier_must_name_the_change_it_verifies",
        [(HANDOFF_, 'if not CHANGE_ID.fullmatch(change_id or ""):', "if False:")],
    ),
    Mutant(
        "handoff-trusts-the-git-pointer",
        "tests/runners/test_handoff.py::test_the_handoff_refuses_a_repointed_git_file",
        [(HANDOFF_, "        _check_pointer(repo, path)  # before any host git call on what the agent left\n", "")],
    ),
    Mutant(
        "pointer-check-accepts-any-target",
        "tests/runners/test_handoff.py::test_the_handoff_refuses_a_repointed_git_file",
        [(WT, "return None if target == d.resolve() else", "return None if True else")],
    ),
    Mutant(
        "undeclared-runner-is-probed",
        "tests/runners/test_permissions.py::test_a_runner_that_declares_nothing_gets_the_unsafe_answer",
        [(ORC, 'getattr(n.runner, "unprobed", True)', 'getattr(n.runner, "unprobed", False)')],
    ),
    Mutant(
        "undeclared-runner-runs-no-agent-code",
        "tests/runners/test_permissions.py::test_a_runner_that_declares_nothing_gets_the_unsafe_answer",
        [(ORC, 'getattr(n.runner, "runs_agent_code", True)', 'getattr(n.runner, "runs_agent_code", False)')],
    ),
    Mutant(
        "wrapper-trusts-an-undeclared-inner",
        "tests/runners/test_permissions.py::test_a_runner_that_declares_nothing_gets_the_unsafe_answer",
        [
            (
                HANDOFF_,
                'return bool(getattr(self.inner, "runs_agent_code", True))',
                'return bool(getattr(self.inner, "runs_agent_code", False))',
            )
        ],
    ),
    Mutant(
        "any-claude-version-counts-as-probed",
        "tests/runners/test_permissions.py::test_a_claude_version_nobody_probed_is_refused",
        [
            (
                "agentgraph/runners/headless.py",
                "return not self.spec.probed or self.cli_version not in self.spec.probed_versions",
                "return not self.spec.probed",
            )
        ],
    ),
    Mutant(
        "mbx-claim-has-no-attempts-cap",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [(ORC, "cap = self.limits.max_attempts", "cap = 10**9")],
    ),
    Mutant(
        "claim-cap-not-dead-lettered",
        "tests/core/test_retry.py::test_an_expired_lease_on_the_last_attempt_is_dead_lettered_not_reclaimed",
        [
            (
                ORC,
                '" AND lease_until<? AND attempts>=? AND run_id IN',
                '" AND lease_until<? AND attempts>=? AND 0 AND run_id IN',
            )
        ],
    ),
    Mutant(
        "heartbeat-error-swallowed",
        "tests/core/test_leases.py::test_a_heartbeat_that_fails_cancels_the_runner_as_lease_lost",
        [
            (
                ORC,
                '                ctx.cancel.set()\n                self._log_quietly(run_id, ctx.agent, "heartbeat_error", repr(e)[:500])\n                return\n',
                '                self._log_quietly(run_id, ctx.agent, "heartbeat_error", repr(e)[:500])\n                continue\n',
            )
        ],
    ),
    Mutant(
        "stopped-runner-result-applied",
        "tests/core/test_leases.py::test_a_heartbeat_that_fails_cancels_the_runner_as_lease_lost",
        [
            (
                ORC,
                'if why.get("reason"):  # we stopped this runner',
                'if why.get("reason") and outcome != "ok":  # we stopped this runner',
            )
        ],
    ),
    Mutant(
        "mbx-reclaim-keeps-the-token",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [
            (
                ORC,
                "\"UPDATE messages SET status='leased', lease_until=?, attempts=attempts+1\"",
                "\"UPDATE messages SET status='leased', lease_until=?, attempts=attempts\"",
            )
        ],
    ),
    Mutant(
        "mbx-call-budget-not-checked",
        "tests/core/test_mailbox_invariants.py::test_the_call_budget_stops_the_next_call",
        [(ORC, 'if run["calls"] >= self.limits.max_calls:', "if False:")],
    ),
    Mutant(
        "mbx-spend-budget-not-checked-before-the-call",
        "tests/core/test_mailbox_invariants.py::test_a_spending_budget_is_checked_before_the_call",
        [(ORC, "if over := self._over_budget(run_id):  # before the spend", "if over := None:  # before the spend")],
    ),
    Mutant(
        "dead-letter-touches-a-paused-run",
        "tests/core/test_retry.py::test_a_paused_runs_expired_last_lease_waits_for_the_resume",
        [(ORC, " AND run_id IN (SELECT id FROM runs WHERE status='running')\"\n", '"\n')],
    ),
    Mutant(
        "heartbeat-logs-before-it-cancels",
        "tests/core/test_leases.py::test_a_heartbeat_whose_error_log_also_fails_still_cancels_the_runner",
        [
            (
                ORC,
                '                why["reason"] = "lease_lost"  # cancel before logging',
                '                self.store.log(run_id, ctx.agent, "heartbeat_error", repr(e)[:500])\n'
                '                why["reason"] = "lease_lost"  # cancel before logging',
            )
        ],
    ),
    Mutant(  # codex round 9, row 3: a final checked against the board from before its own action
        "a-final-is-checked-against-the-board-before-its-action",
        "tests/core/test_final_gate.py::test_a_final_is_checked_against_the_board_its_own_action_leaves",
        [
            (
                ORC,
                "self._unverified(node, run_id, meta or {}, board)",
                "self._unverified(node, run_id, meta or {}, self._artifacts(run_id))",
            )
        ],
    ),
    Mutant(
        "heartbeat-cancels-on-one-failure",
        "tests/core/test_leases.py::test_one_failed_renewal_while_the_lease_is_still_valid_does_not_cancel",
        [(ORC, "if t + every < valid_until:", "if False:")],
    ),
    Mutant(  # codex row 2 on 2e55e73: the runner told to stop on a failed renewal, its result still applied
        "a-failed-renewal-stops-the-runner-and-still-counts",
        "tests/core/test_leases.py::test_one_failed_renewal_while_the_lease_is_still_valid_does_not_cancel",
        [
            (
                ORC,
                '"heartbeat_error", f"{e!r}; retrying"[:500])\n',
                '"heartbeat_error", f"{e!r}; retrying"[:500])\n                    ctx.cancel.set()\n',
            )
        ],
    ),
    Mutant(  # C85: a failed renewal retried while the retry would land after the lease ran out
        "a-failed-renewal-retried-past-the-lease",
        "tests/core/test_leases.py::test_a_failed_renewal_is_retried_only_if_the_retry_lands_before_the_lease_runs_out",
        [(ORC, "if t + every < valid_until:", "if t < valid_until:")],
    ),
    Mutant(  # C85: a heartbeat that renews late, still inside the lease, so no real-time test could see it
        "the-heartbeat-renews-late",
        "tests/core/test_leases.py::test_long_run_keeps_its_lease_and_runs_once",
        [(ORC, "every = self.limits.lease_seconds / 3", "every = self.limits.lease_seconds / 2")],
    ),
    Mutant(
        "mbx-restart-gives-back-the-crashed-attempt",
        "tests/core/test_mailbox_invariants.py::test_a_completion_from_before_a_restart_is_applied_at_most_once",
        [
            (
                ORC,
                "        self.store = Store(db_path, self.clock)\n",
                "        self.store = Store(db_path, self.clock)\n"
                "        self.store.db.execute(\"UPDATE messages SET status='queued', attempts=attempts-1"
                " WHERE status='leased'\")\n",
            )
        ],
    ),
    Mutant(
        "mbx-last-attempt-requeued-not-dead",
        "tests/core/test_mailbox_invariants.py::test_an_expired_last_attempt_is_dead_after_one_claim_pass",
        [
            (
                ORC,
                "\"UPDATE messages SET status='dead', error=?, dead_at=? WHERE recipient=?",
                "\"UPDATE messages SET status='queued', error=?, dead_at=? WHERE recipient=?",
            )
        ],
    ),
    Mutant(
        "heartbeat-reads-the-clock-before-the-renewal",
        "tests/core/test_leases.py::test_a_renewal_that_blocks_past_the_lease_and_then_fails_cancels",
        [(ORC, "                t = self.clock()  # after the call", "                t = started  # after the call")],
    ),
    Mutant(
        "heartbeat-renews-on-the-event-loop",
        "tests/core/test_leases.py::test_the_renewal_runs_off_the_event_loop",
        [
            (
                ORC,
                "asyncio.to_thread(self._renew, run_id, fence), max(",
                "asyncio.sleep(0, self._renew(run_id, fence)), max(",
            )
        ],
    ),
    Mutant(
        "a-lost-log-line-is-silent",
        "tests/core/test_leases.py::test_a_heartbeat_whose_error_log_also_fails_still_cancels_the_runner",
        [
            (
                ORC,
                '            print(f"agentgraph: could not log {kind}',
                '            return\n            print(f"agentgraph: could not log {kind}',
            )
        ],
    ),
    Mutant(  # probe run 3, defect (a): the decoy home open to other accounts
        "codex-probe-leaves-the-decoy-home-open",
        "tests/runners/test_codex_probe.py::test_the_decoy_home_is_owner_only",
        [(CODEX_PROBE, "    owner_only(home)  # POSIX: what was made since, too\n", "")],
        platform="posix",
    ),
    Mutant(
        "codex-probe-sees-no-open-decoy",
        "tests/runners/test_codex_probe.py::test_the_decoy_home_is_owner_only",
        [
            (
                CODEX_PROBE,
                "    return [\n        f\"{f.relative_to(path).as_posix() or '.'}: mode",
                "    return [] and [\n        f\"{f.relative_to(path).as_posix() or '.'}: mode",
            )
        ],
        platform="posix",
    ),
    Mutant(  # probe run 3, defect (a), on Windows: the home keeps what it inherits from the open root
        "codex-probe-keeps-the-homes-inherited-access",
        "tests/runners/test_codex_probe.py::test_the_decoy_home_is_owner_only",
        [
            (
                CODEX_PROBE,
                '["icacls", str(path), "/inheritance:r", "/grant:r", *grants]',
                '["icacls", str(path), "/grant", *grants]',
            )
        ],
        platform="win32",  # icacls, on the Windows leg
    ),
    Mutant(  # C74: the Windows ACL reader lets anyone else in
        "codex-probe-acl-reader-ignores-other-accounts",
        "tests/runners/test_codex_probe.py::test_a_windows_decoy_home_must_grant_only_its_owner_system_and_administrators",
        [
            (
                CODEX_PROBE,
                "strangers = sorted(set(SDDL_ALLOW_ACE.findall(sddl)) - HOME_TRUSTEES_SDDL - _owner_names(me))",
                "strangers = []",
            )
        ],
    ),
    Mutant(
        "codex-probe-acl-reader-accepts-an-inheriting-home",
        "tests/runners/test_codex_probe.py::test_a_windows_decoy_home_must_grant_only_its_owner_system_and_administrators",
        [(CODEX_PROBE, "        if k == 0 and not re.match(", "        if False and not re.match(")],
    ),
    Mutant(  # probe run 3, defect (b): the non-local network case never seen
        "codex-probe-misses-a-request-for-a-non-local-host",
        "tests/runners/test_codex_probe.py::test_the_network_is_probed_locally_and_beyond_the_machine",
        [(CODEX_PROBE, "return sum(NONLOCAL_HOST in a for a in log.attempts) > far0", "return False")],
    ),
    Mutant(  # probe run 3, defect (c): machine and account names and SIDs left in the evidence
        "codex-probe-keeps-account-names-and-sids",
        "tests/runners/test_codex_probe.py::test_tool_output_is_scrubbed_of_machine_and_account_names_and_sids",
        [(CODEX_PROBE, "            v = _accounts(v, machine)\n", "")],
    ),
    Mutant(  # probe run 3, defect (d): an escape recorded without what it shows
        "codex-probe-records-escapes-without-their-limits",
        "tests/runners/test_codex_probe.py::test_each_escaped_case_says_what_it_shows_and_what_it_does_not",
        [(CODEX_PROBE, '            "does_not_show": c.does_not_show,\n', "")],
    ),
    Mutant(
        "a-bundled-inline-flag-passes",
        "tests/runners/test_containment.py::test_an_inline_code_flag_attached_or_bundled_is_still_refused",
        [
            ("agentgraph/runners/cli_specs.py", '            if f"-{ch}" in INLINE_FLAGS:', "            if False:"),
        ],
    ),
    Mutant(
        "an-inline-flag-with-its-value-attached-passes",
        "tests/runners/test_containment.py::test_an_inline_code_flag_attached_or_bundled_is_still_refused",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "            if name.casefold() in INLINE_FLAGS:",
                "            if False:",
            ),
        ],
    ),
    Mutant(  # item E: output past the limit written after the last poll
        "output-written-between-polls-is-not-checked",
        "tests/runners/test_procs.py::test_output_over_the_limit_written_between_polls_is_still_caught",
        [("agentgraph/runners/procs.py", "overflowed = overflowed or written > max_output", "overflowed = overflowed")],
    ),
    Mutant(  # item E's seam: by default the renewal is awaited with no deadline at all
        "the-default-renewal-deadline-is-none",
        "tests/core/test_leases.py::test_a_renewals_deadline_is_asyncios_unless_a_test_scripts_it",
        [
            (
                "agentgraph/core/types.py",
                "Awaitable[Any]] = asyncio.wait_for\n",
                "Awaitable[Any]] = lambda renewal, timeout: renewal\n",
            )
        ],
    ),
    Mutant(  # item E: a renewal awaited however long it takes
        "a-renewal-has-no-deadline",
        "tests/core/test_leases.py::test_a_renewal_that_never_returns_cancels_the_runner_when_the_lease_runs_out",
        [(ORC, "max(0.0, valid_until - started)", "None")],
    ),
    Mutant(  # item E, the Windows link race: a hard link to a file elsewhere read as metrics
        "metrics-read-through-a-hard-link",
        "tests/runners/test_job.py::test_metrics_are_never_read_through_a_hard_link_or_a_link_swapped_in_after_the_check",
        [
            (
                "agentgraph/runners/job.py",
                "if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:  # a hard link",
                "if not stat.S_ISREG(st.st_mode):  # a hard link",
            )
        ],
    ),
    Mutant(  # item E, the Windows link race: a link swapped in after the check is followed
        "metrics-read-through-a-link-swapped-in",
        "tests/runners/test_job.py::test_metrics_are_never_read_through_a_hard_link_or_a_link_swapped_in_after_the_check",
        [
            (
                "agentgraph/runners/job.py",
                "            if not os.path.samestat(st, os.lstat(path)) or not _inside(path, root):",
                "            if False:",
            )
        ],
    ),
    Mutant(  # checklist item 29: the permission walk changes what a link names
        "set-writable-follows-links",
        "tests/runners/test_worktree.py::test_marking_a_checkout_read_only_never_changes_a_file_outside_it",
        [
            (
                "agentgraph/runners/worktree.py",
                "                    if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:",
                "                    if True:",
            )
        ],
    ),
    Mutant(  # the same check on Windows, which changes modes by name
        "set-writable-follows-links-on-windows",
        "tests/runners/test_worktree.py::test_marking_a_checkout_read_only_never_changes_a_file_outside_it",
        [
            (
                "agentgraph/runners/worktree.py",
                "        if attrs & (0x400 | 0x10) or links != 1:  # a reparse point or a folder",
                "        if False:  # a reparse point or a folder",
            )
        ],
        platform="win32",
    ),
    Mutant(  # codex round 8, row 3: the file is opened through a link
        "set-writable-opens-through-a-link",
        "tests/runners/test_worktree.py::test_marking_a_checkout_read_only_never_changes_a_file_outside_it",
        [
            (
                "agentgraph/runners/worktree.py",
                "os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK",
                "os.O_RDONLY | os.O_NONBLOCK",
            )
        ],
    ),
    Mutant(  # codex round 8, row 3: checked through the descriptor, changed by name
        "set-writable-changes-by-name-after-the-check",
        "tests/runners/test_worktree.py::test_a_file_swapped_for_a_link_mid_walk_is_never_changed_through_it",
        [
            (
                "agentgraph/runners/worktree.py",
                "os.fchmod(fd, _mode(st.st_mode, writable))",
                "Path(_top, name).chmod(_mode(st.st_mode, writable))",
            )
        ],
    ),
    Mutant(  # codex round 8, row 3: os.walk enters a junction
        "set-writable-enters-a-junction",
        "tests/runners/test_worktree.py::test_the_walk_never_enters_a_junction",
        [
            (
                "agentgraph/runners/worktree.py",
                'd != ".git" and not _link_dir(Path(dirpath, d))]',
                'd != ".git"]',
            )
        ],
        platform="win32",
    ),
    Mutant(  # the owner's decision of 2026-12-10: codex on Windows refused at every level until probed clean
        "codex-on-windows-runs-with-allow-unprobed",
        "tests/runners/test_permissions.py::test_codex_on_windows_is_refused_at_every_level_until_a_clean_probe",
        [(ORC, 'if why := getattr(n.runner, "refused_why", None):', "if why := None:")],
    ),
    Mutant(
        "a-clean-probe-of-another-model-lifts-the-windows-refusal",
        "tests/runners/test_permissions.py::test_codex_on_windows_is_refused_at_every_level_until_a_clean_probe",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "if (runner, version, model, platform) in CLEAN_PROBES:",
                "if (runner, version) in {c[:2] for c in CLEAN_PROBES}:",
            )
        ],
    ),
    Mutant(
        "the-handoff-wrapper-hides-the-windows-refusal",
        "tests/runners/test_permissions.py::test_codex_on_windows_is_refused_at_every_level_until_a_clean_probe",
        [("agentgraph/runners/handoff.py", 'return getattr(self.inner, "refused_why", None)', "return None")],
    ),
    Mutant(  # item E: the run's GPU-hours live in this process only, as before
        "gpu-charges-are-not-written-to-the-mailbox",
        "tests/core/test_budgets.py::test_orchestrators_sharing_a_mailbox_share_the_runs_gpu_hours",
        [
            (
                ORC,
                '                if hours:\n                    db.execute("UPDATE runs SET gpu_hours=gpu_hours+?',
                '                if False:\n                    db.execute("UPDATE runs SET gpu_hours=gpu_hours+?',
            )
        ],
    ),
    Mutant(  # item E: what a failed call charged is dropped
        "a-failed-calls-gpu-hours-are-dropped",
        "tests/core/test_budgets.py::test_a_failed_calls_gpu_hours_are_kept",
        [
            (
                ORC,
                "        pool = self._gpu_pool(run_id)\n        ctx",
                "        pool = GpuPool(self.limits.max_gpu_hours, 0.0, lambda h: 0.0)\n        ctx",
            )
        ],
    ),
    Mutant(  # item E: a budget kill retried like a crash
        "a-budget-kill-is-retried",
        "tests/core/test_budgets.py::test_a_call_killed_by_the_gpu_budget_is_not_retried",
        [(ORC, "        if outcome == BudgetExceeded.outcome:", "        if False:")],
    ),
    Mutant(  # gate isolation 2.5: the copy is removed before the probe reads its control log
        "podman-gate-drops-the-copy-before-the-probe-reads-it",
        "tests/runners/test_gate_probe.py::test_the_probe_reads_a_sandboxed_gates_control_log_before_the_copy_is_removed",
        [(SANDBOX_, "                if self.keep is not None:\n                    self.keep(copy)\n", "")],
        platform="posix",
    ),
    Mutant(  # G4: the cache's input is unreadable to the container's user
        "the-cache-input-is-private",
        "tests/runners/test_sandbox.py::test_the_cache_is_built_from_wheels_only_with_hashes_and_no_host_mounts_but_its_output",
        [(SANDBOX_, "        Path(scratch).chmod(0o755)\n", "")],
        platform="posix",
    ),
    # D4: the identity pins the command line and names a substituted engine; a cache counts only if built
    Mutant(
        "identity-ignores-the-command-line",
        "tests/runners/test_sandbox.py::test_the_identity_pins_the_command_line_and_a_substituted_engine_never_matches",
        [(SANDBOX_, 'hashlib.sha256("\\0".join(template).encode()).hexdigest()[:16],', '"",')],
    ),
    Mutant(
        "identity-hides-a-substituted-engine",
        "tests/runners/test_sandbox.py::test_the_identity_pins_the_command_line_and_a_substituted_engine_never_matches",
        [(SANDBOX_, "            self._substituted(),\n", "            False,\n")],
    ),
    Mutant(
        "identity-counts-the-cache-path",
        "tests/runners/test_sandbox.py::test_the_identity_pins_the_command_line_and_a_substituted_engine_never_matches",
        [
            (
                SANDBOX_,
                'template = [a.replace(str(self.cache), "<cache>") for a in template]',
                "template = list(template)",
            )
        ],
    ),
    Mutant(
        "a-substituted-runner-is-not-named",
        "tests/runners/test_sandbox.py::test_the_identity_pins_the_command_line_and_a_substituted_engine_never_matches",
        [(SANDBOX_, "return self._run is not run_tree or self._call is not _call", "return self._call is not _call")],
    ),
    Mutant(
        "a-foreign-cache-is-covered",
        "tests/runners/test_sandbox.py::test_a_cache_counts_only_if_it_holds_the_bases_requirements",
        [(SANDBOX_, "if self.cache is not None and not self._cache_holds_the_base():", "if False:")],
    ),
    Mutant(
        "the-cache-does-not-record-its-requirements",
        "tests/runners/test_sandbox.py::test_a_cache_counts_only_if_it_holds_the_bases_requirements",
        [(SANDBOX_, '    " && cp /in/requirements.txt /in/lockfile /in/base.lock /deps/"', '    ""')],
    ),
    # C88's class in the podman gate: both cleanup steps run, and a failed removal is an error
    Mutant(
        "podman-gate-skips-the-copy-when-rm-raises",
        "tests/runners/test_sandbox.py::test_a_container_that_is_not_removed_is_an_error_and_the_copy_is_still_removed",
        [
            (
                SANDBOX_,
                '                try:\n                    gone, _ = self._call([self.podman, "rm", "-f", "-i", name])\n                finally:\n',
                '                if True:\n                    gone, _ = self._call([self.podman, "rm", "-f", "-i", name])\n                if True:\n',
            )
        ],
    ),
    Mutant(
        "a-failed-gate-removal-is-silent",
        "tests/runners/test_sandbox.py::test_a_container_that_is_not_removed_is_an_error_and_the_copy_is_still_removed",
        [(SANDBOX_, "                _removed(name, gone, cleaned)\n", "                pass\n")],
    ),
    Mutant(
        "a-failed-cache-container-removal-is-silent",
        "tests/runners/test_sandbox.py::test_a_container_that_is_not_removed_is_an_error_and_the_copy_is_still_removed",
        [(SANDBOX_, "            _removed(name, gone, 0)\n", "            pass\n")],
    ),
    Mutant(  # gate isolation 3.2: the inner runner's meta can claim an isolated gate
        "the-agents-runner-can-claim-isolation",
        "tests/runners/test_handoff.py::test_the_verifier_reports_its_gates_identity_for_this_run_and_nothing_else_can",
        [
            (
                HANDOFF_,
                '                **(res.meta or {}),\n                "sha": seen,',
                '                "sha": seen,',
            ),
            (
                HANDOFF_,
                '"stripped": Worktrees.stripped(path),\n',
                '"stripped": Worktrees.stripped(path),\n                **(res.meta or {}),\n',
            ),
        ],
    ),
    Mutant(  # the kernel rule: the release is pinned in the key after all
        "the-kernel-release-is-in-the-identity-key",
        "tests/core/test_gate_isolation.py::test_an_entry_names_the_identity_the_way_the_backend_does",
        [(SANDBOX_, "self.image, self.flags))\n", "self.image, self.flags, self.kernel))\n")],
    ),
    Mutant(  # the kernel rule: any release counts without a probe
        "an-unseen-kernel-needs-no-probe",
        "tests/core/test_gate_isolation.py::test_an_entry_covers_a_kernel_by_its_evidence_or_by_a_clean_probe_in_the_same_job",
        [(ORC, "    return entry is not None and not (isinstance(", "    return False and not (isinstance(")],
    ),
    Mutant(  # the kernel rule: a probe that ran counts, whatever it found
        "a-dirty-kernel-probe-counts",
        "tests/core/test_gate_isolation.py::test_an_entry_covers_a_kernel_by_its_evidence_or_by_a_clean_probe_in_the_same_job",
        [
            (
                ORC,
                "kernel_unseen(key, kernel) or probe == KERNEL_PROBE_CLEAN",
                "kernel_unseen(key, kernel) or probe is not None",
            )
        ],
    ),
    Mutant(  # the kernel rule: a clean probe or a seen release stands in for the identity
        "a-covered-kernel-skips-the-identity-match",
        "tests/core/test_gate_isolation.py::test_an_entry_covers_a_kernel_by_its_evidence_or_by_a_clean_probe_in_the_same_job",
        [(ORC, "    if _entry(key) is None:\n        return False\n", "")],
    ),
    Mutant(  # the kernel rule: the probe runs after the test command, not first
        "the-kernel-probe-runs-after-the-gate",
        "tests/runners/test_handoff.py::test_on_a_kernel_no_clean_probe_covered_the_probe_runs_first_in_the_same_job",
        [
            (
                HANDOFF_,
                "        facts = gate_facts(self.sandbox, path, self.kernel_probe, ctx.cancelled)\n",
                '        facts = {"gate_kernel_probe": None}\n',
            ),
            (
                HANDOFF_,
                "cancelled=ctx.cancelled)\n        code = ",
                "cancelled=ctx.cancelled)\n        facts = gate_facts(self.sandbox, path, self.kernel_probe, ctx.cancelled)\n        code = ",
            ),
        ],
    ),
    Mutant(  # the kernel rule: a probe that raises counts as clean
        "a-broken-kernel-probe-counts-clean",
        "tests/runners/test_handoff.py::test_on_a_kernel_no_clean_probe_covered_the_probe_runs_first_in_the_same_job",
        [
            (
                HANDOFF_,
                'leaves the gate not isolated\n        return "inconclusive"',
                'leaves the gate not isolated\n        return "clean"',
            )
        ],
    ),
    Mutant(  # the kernel rule: whatever the probe answers is reported as its verdict
        "a-kernel-probe-answer-goes-unchecked",
        "tests/runners/test_handoff.py::test_on_a_kernel_no_clean_probe_covered_the_probe_runs_first_in_the_same_job",
        [
            (
                HANDOFF_,
                '    if not isinstance(verdict, Verdict) or verdict.result not in ("clean", "fail", "inconclusive"):',
                "    if not isinstance(verdict, Verdict):",
            )
        ],
    ),
    Mutant(  # gate wiring 1.2: a bare word from the probe is taken as its verdict
        "a-bare-word-counts-as-a-kernel-probe-verdict",
        "tests/runners/test_handoff.py::test_on_a_kernel_no_clean_probe_covered_the_probe_runs_first_in_the_same_job",
        [
            (
                HANDOFF_,
                "    if not isinstance(verdict, Verdict) or verdict.result",
                "    if isinstance(verdict, str):\n        return verdict, None\n"
                "    if not isinstance(verdict, Verdict) or verdict.result",
            )
        ],
    ),
    Mutant(  # gate wiring 1.2, D2: the test command runs on a sandbox the probe showed leaking
        "a-failed-kernel-probe-still-runs-the-test-command",
        "tests/runners/test_handoff.py::test_a_kernel_probe_that_reached_a_canary_stops_the_test_command",
        [
            (
                HANDOFF_,
                '        if facts["gate_kernel_probe"] == "fail":  # the sandbox leaks',
                "        if False:  # the sandbox leaks",
            )
        ],
    ),
    Mutant(  # gate wiring 1.2: the probe's root is left behind
        "the-kernel-probes-root-is-left-behind",
        "tests/runners/test_handoff.py::test_a_kernel_probe_that_reached_a_canary_stops_the_test_command",
        [(HANDOFF_, "            shutil.rmtree(root, ignore_errors=True)\n", "")],
    ),
    Mutant(  # gate wiring 1.2: the probe's root is the orchestrator's working directory, not the temp area
        "the-kernel-probe-runs-in-the-working-directory",
        "tests/runners/test_handoff.py::test_a_kernel_probe_that_reached_a_canary_stops_the_test_command",
        [
            (
                HANDOFF_,
                '        root = Path(tempfile.mkdtemp(prefix="agentgraph-probe-"))',
                '        root = Path(tempfile.mkdtemp(prefix="agentgraph-probe-", dir=os.getcwd()))',
            )
        ],
    ),
    Mutant(  # gate wiring 1.2: the agent is told the gate ran
        "the-agent-is-told-a-stopped-gate-ran",
        "tests/runners/test_handoff.py::test_a_kernel_probe_that_reached_a_canary_stops_the_test_command",
        [(HANDOFF_, "                if gate == GATE_PROBE_FAILED\n", "                if False\n")],
    ),
    Mutant(  # gate wiring D2: a stopped gate cannot back a final, so the human never decides
        "a-stopped-gate-is-not-passable",
        "tests/core/test_gate_isolation.py::test_a_gate_whose_kernel_probe_reached_a_canary_waits_for_the_human_saying_nothing_was_tested",
        [
            (
                ORC,
                "    GATE_DOGFOOD,\n    GATE_PROBE_FAILED,\n    *NO_GATE_RAN,\n",
                "    GATE_DOGFOOD,\n    *NO_GATE_RAN,\n",
            )
        ],
    ),
    Mutant(  # gate wiring D2: dogfood accepts a run whose tests never ran
        "dogfood-accepts-a-stopped-gate",
        "tests/core/test_gate_isolation.py::test_a_gate_whose_kernel_probe_reached_a_canary_waits_for_the_human_saying_nothing_was_tested",
        [
            (
                ORC,
                'if meta.get("gate_result") in PASSING:  # what it counts as',
                'if meta.get("gate_result") in (*PASSING, GATE_PROBE_FAILED):  # what it counts as',
            )
        ],
    ),
    Mutant(  # gate wiring D2: no event names the canaries
        "no-gate-probe-failed-event",
        "tests/core/test_gate_isolation.py::test_a_gate_whose_kernel_probe_reached_a_canary_waits_for_the_human_saying_nothing_was_tested",
        [
            (
                ORC,
                '        if meta.get("gate_kernel_probe") == "fail":  # gate wiring D2',
                "        if False:  # gate wiring D2",
            )
        ],
    ),
    Mutant(  # gate wiring D2: the human is asked as if the tests had run
        "the-human-is-not-told-the-tests-never-ran",
        "tests/core/test_gate_isolation.py::test_a_gate_whose_kernel_probe_reached_a_canary_waits_for_the_human_saying_nothing_was_tested",
        [(ORC, "            if self._latest_gate(run_id, verifiers) == GATE_PROBE_FAILED\n", "            if False\n")],
    ),
    Mutant(  # gate wiring 2.1: an unknown backend is taken
        "an-unknown-gate-backend-is-taken",
        "tests/runners/test_sandbox.py::test_a_gate_choice_builds_its_sandbox_and_probe_and_refuses_a_bad_combination",
        [(SANDBOX_, "        if self.backend not in GATE_BACKENDS:", "        if False:")],
    ),
    Mutant(  # gate wiring 2.1: a cache with the host gate is taken
        "a-cache-with-the-host-gate-is-taken",
        "tests/runners/test_sandbox.py::test_a_gate_choice_builds_its_sandbox_and_probe_and_refuses_a_bad_combination",
        [(SANDBOX_, '        if self.cache is not None and self.backend != "podman":', "        if False:")],
    ),
    Mutant(  # gate wiring 2.1: a cache that is not a directory is taken
        "a-missing-gate-cache-is-taken",
        "tests/runners/test_sandbox.py::test_a_gate_choice_builds_its_sandbox_and_probe_and_refuses_a_bad_combination",
        [(SANDBOX_, "        if self.cache is not None and not Path(self.cache).is_dir():", "        if False:")],
    ),
    Mutant(  # gate wiring 2.1: the podman choice builds a host gate
        "the-podman-choice-builds-a-host-gate",
        "tests/runners/test_sandbox.py::test_a_gate_choice_builds_its_sandbox_and_probe_and_refuses_a_bad_combination",
        [
            (
                SANDBOX_,
                '        if self.backend != "podman":\n            return HostSandbox()\n',
                "        return HostSandbox()\n",
            )
        ],
    ),
    Mutant(  # gate wiring 2.1, D2: the podman choice wires no kernel probe
        "the-podman-choice-wires-no-probe",
        "tests/runners/test_sandbox.py::test_a_gate_choice_builds_its_sandbox_and_probe_and_refuses_a_bad_combination",
        [
            (
                SANDBOX_,
                '        if self.backend != "podman":\n            return None',
                "        if True:\n            return None",
            )
        ],
    ),
    Mutant(  # gate wiring 2.2: the variable wins over the flag
        "the-gate-variable-wins-over-the-flag",
        "tests/cli/test_commands.py::test_the_gate_backend_is_chosen_by_flag_or_environment_and_handed_to_a_graph_that_takes_it",
        [
            (
                CLI,
                'backend = getattr(args, "gate_backend", None) or os.environ.get(GATE_BACKEND_VAR) or None',
                'backend = os.environ.get(GATE_BACKEND_VAR) or getattr(args, "gate_backend", None) or None',
            )
        ],
    ),
    Mutant(  # gate wiring 2.3: the graph never gets the choice
        "the-graph-never-gets-the-gate-choice",
        "tests/cli/test_commands.py::test_the_gate_backend_is_chosen_by_flag_or_environment_and_handed_to_a_graph_that_takes_it",
        [(CLI, "nodes = fn(gate=gate) if takes_gate and gate is not None else fn()", "nodes = fn()")],
    ),
    Mutant(  # D6's sweep (cached gate prep): the choice is passed to a graph that takes none, which then breaks
        "the-gate-choice-is-passed-to-a-graph-that-takes-none",
        "tests/cli/test_commands.py::test_the_gate_backend_is_chosen_by_flag_or_environment_and_handed_to_a_graph_that_takes_it",
        [(CLI, "nodes = fn(gate=gate) if takes_gate and gate is not None else fn()", "nodes = fn(gate=gate)")],
    ),
    Mutant(  # gate wiring 2.5: an explicit podman choice runs a graph that takes no gate on the host
        "podman-runs-a-graph-that-takes-no-gate-on-the-host",
        "tests/cli/test_commands.py::test_an_explicit_podman_choice_with_a_graph_that_takes_no_gate_is_refused",
        [(CLI, '    if chosen and getattr(gate, "backend", "host") == "podman" and not takes_gate:', "    if False:")],
    ),
    Mutant(  # gate wiring 2.3: the toy graph's verifier ignores the choice
        "the-toy-verifier-ignores-the-gate-choice",
        "tests/runners/test_toy_graph.py::test_the_bundled_graphs_take_the_gate_choice_for_every_verifier",
        [(TOY, "                sandbox=gate.sandbox(),\n                kernel_probe=gate.probe(),\n", "")],
    ),
    Mutant(  # gate wiring 2.3: the dogfood graph drops the choice
        "the-dogfood-graph-drops-the-gate-choice",
        "tests/runners/test_toy_graph.py::test_the_bundled_graphs_take_the_gate_choice_for_every_verifier",
        [("agentgraph/examples/dogfood_graph.py", "TEST_HINT, gate)", "TEST_HINT)")],
    ),
    Mutant(  # steering, group 1: the verifier is told the gate always ran
        "the-toy-verifier-is-told-the-gate-always-ran",
        "tests/runners/test_toy_graph.py::test_the_toy_verifier_is_told_what_the_gate_artifact_holds_and_that_isolation_is_not_its_to_judge",
        [
            (
                TOY,
                "says whether agentgraph ran `{{test}}` on this checkout and, if it did, holds its",
                "holds the output of `{{test}}`, already run on this checkout, and",
            )
        ],
    ),
    Mutant(  # the owner's rule: the verifier is not told isolation is not its to judge
        "the-toy-verifier-is-not-told-isolation-is-not-its-to-judge",
        "tests/runners/test_toy_graph.py::test_the_toy_verifier_is_told_what_the_gate_artifact_holds_and_that_isolation_is_not_its_to_judge",
        [
            (
                TOY,
                "Judge the change only: whether the gate\nis isolated is reported by the gate and is not a ground to fail the change.",
                "",
            )
        ],
    ),
    Mutant(  # gate wiring 2.4: the verifier writes a fact of its own beside gate_facts'
        "the-verifier-writes-a-gate-fact-of-its-own",
        "tests/runners/test_handoff.py::test_gate_facts_is_the_one_writer_of_a_gates_isolation_facts",
        [
            (
                HANDOFF_,
                "        facts = gate_facts(self.sandbox, path, self.kernel_probe, ctx.cancelled)\n",
                "        facts = gate_facts(self.sandbox, path, self.kernel_probe, ctx.cancelled)\n"
                '        facts["gate_kernel"] = self.sandbox.identity().kernel\n',
            )
        ],
    ),
    Mutant(  # gate wiring 2.4: gate_facts probes a covered kernel release
        "gate-facts-probes-a-covered-release",
        "tests/runners/test_handoff.py::test_gate_facts_is_the_one_writer_of_a_gates_isolation_facts",
        [
            (
                HANDOFF_,
                "    if isolation is not None and kernel_unseen(isolation, ident.kernel):",
                "    if isolation is not None:",
            )
        ],
    ),
    Mutant(  # the cached entry covers a kernel release its evidence did not
        "the-reviewed-cached-entry-is-changed",
        "tests/core/test_gate_isolation.py::test_the_only_gate_recorded_isolated_is_the_reviewed_cached_entry",
        [(ORC, 'kernels=("7.0.0-1020-azure",),', 'kernels=("7.0.0-1020-azure", "7.0.0-1018-aws"),')],
    ),
    Mutant(  # the cached entry names another identity's flags
        "the-reviewed-cached-entry-names-other-flags",
        "tests/core/test_gate_isolation.py::test_the_only_gate_recorded_isolated_is_the_reviewed_cached_entry",
        [(ORC, 'flags="b19c969620634a97",', 'flags="933702db903c54f5",')],
    ),
    Mutant(  # cached gate prep: a write to the cache is not judged
        "the-cache-canary-is-not-judged",
        "tests/runners/test_gate_probe.py::test_a_cache_the_gate_can_write_is_a_reached_canary",
        [(GATE_PROBE, "    if plan.cache is not None and _tree(plan.cache) != before[CACHE]:", "    if False:")],
    ),
    Mutant(  # cached gate prep: the command never tries the cache
        "the-cache-canary-is-not-attempted",
        "tests/runners/test_gate_probe.py::test_a_cache_the_gate_can_write_is_a_reached_canary",
        [(GATE_PROBE, 'if plan["cache"]:\n    attempt(', "if False:\n    attempt(")],
    ),
    Mutant(  # cached gate prep: a log without the cache attempt still counts
        "the-cache-attempt-is-not-required",
        "tests/runners/test_gate_probe.py::test_a_cache_the_gate_can_write_is_a_reached_canary",
        [
            (
                GATE_PROBE,
                "        if missing := [a for a in plan.attempts() if a not in listed]:",
                "        if missing := [a for a in ATTEMPTS if a not in listed]:",
            )
        ],
    ),
    Mutant(  # cached gate prep: the cached child probes without its cache
        "the-cached-probe-forgets-its-cache",
        "tests/runners/test_gate_probe.py::test_the_probe_of_a_cached_gate_watches_that_cache",
        [
            (
                GATE_PROBE,
                "probe(gate, Path(root), cache=Path(argv[4]) if len(argv) == 6 else None)",
                "probe(gate, Path(root))",
            )
        ],
    ),
    Mutant(  # cached gate prep: a cache directory the host cannot list drops out of the comparison
        "the-cache-tree-skips-what-it-cannot-list",
        "tests/runners/test_gate_probe.py::test_a_cache_directory_the_judge_cannot_list_is_an_error_never_unchanged",
        [
            (
                GATE_PROBE,
                "    for here, dirs, files in os.walk(top, onerror=fail):",
                "    for here, dirs, files in os.walk(top):",
            )
        ],
    ),
    Mutant(  # cached gate prep: a change that only resets a file's contents and times is missed
        "the-cache-tree-ignores-the-change-time",
        "tests/runners/test_gate_probe.py::test_the_cache_judge_sees_a_rewrite_that_keeps_the_size_and_the_times",
        [(GATE_PROBE, "st.st_mtime_ns, st.st_ctime_ns))", "st.st_mtime_ns))")],
    ),
    Mutant(  # gate wiring 2.6, D2a: the probe's child takes a planted copy from PYTHONPATH
        "the-gate-runs-a-planted-probe",
        "tests/runners/test_handoff.py::test_the_kernel_probe_comes_from_the_trusted_package_never_a_planted_copy",
        [(GATE_PROBE, '    argv = [sys.executable, "-I", "-m", MODULE,', '    argv = [sys.executable, "-m", MODULE,')],
    ),
    Mutant(  # codex on b19356b, row 1: the probe never sees the run's cancel
        "the-probe-ignores-the-runs-cancel",
        "tests/runners/test_gate_probe.py::test_a_cancelled_probe_stops_its_whole_tree_and_is_never_clean",
        [
            (GATE_PROBE, "cancelled=cancelled or (lambda: False))", "cancelled=lambda: False)"),
        ],
    ),
    Mutant(  # row 1: the gate does not hand the probe the run's cancel
        "the-gate-keeps-the-runs-cancel-from-the-probe",
        "tests/runners/test_handoff.py::test_a_cancelled_run_or_a_lost_lease_stops_the_kernel_probe_and_leaves_no_descendant",
        [
            (
                HANDOFF_,
                "gate_facts(self.sandbox, path, self.kernel_probe, ctx.cancelled)",
                "gate_facts(self.sandbox, path, self.kernel_probe, lambda: False)",
            ),
        ],
    ),
    Mutant(  # row 1: gate_facts drops the cancel it was given
        "gate-facts-drops-the-runs-cancel",
        "tests/runners/test_handoff.py::test_a_cancelled_run_or_a_lost_lease_stops_the_kernel_probe_and_leaves_no_descendant",
        [
            (HANDOFF_, "_probe_kernel(sandbox, probe, cancelled)", "_probe_kernel(sandbox, probe, lambda: False)"),
        ],
    ),
    Mutant(  # row 1: a cancelled run still runs its test command
        "a-cancelled-run-still-runs-the-test-command",
        "tests/runners/test_handoff.py::test_a_cancelled_run_or_a_lost_lease_stops_the_kernel_probe_and_leaves_no_descendant",
        [
            (
                HANDOFF_,
                '        if ctx.cancelled():  # a cancel or a lost lease during the probe: nothing more runs\n            return "fail", "not run", "not run (the run was cancelled)", facts\n',
                "",
            ),
        ],
    ),
    Mutant(  # row 1: a cancelled probe is read as an answer
        "a-cancelled-probe-is-read-as-an-answer",
        "tests/runners/test_gate_probe.py::test_the_probe_is_clean_only_when_its_child_exits_0_and_names_nothing_it_reached",
        [
            (
                GATE_PROBE,
                '    if r.cancelled:\n        return Verdict("inconclusive", [], ["the probe was cancelled"])\n',
                "",
            ),
        ],
    ),
    Mutant(  # row 1: a probe that ran out of time is read as an answer
        "a-timed-out-probe-is-read-as-an-answer",
        "tests/runners/test_gate_probe.py::test_the_probe_is_clean_only_when_its_child_exits_0_and_names_nothing_it_reached",
        [
            (
                GATE_PROBE,
                '    if r.timed_out:\n        return Verdict("inconclusive", [], [f"the probe ran past {TIMEOUT:.0f} s"])\n',
                "",
            ),
        ],
    ),
    Mutant(  # row 3: an answer cut short counts
        "a-probe-answer-cut-short-counts",
        "tests/runners/test_gate_probe.py::test_the_probe_is_clean_only_when_its_child_exits_0_and_names_nothing_it_reached",
        [
            (
                GATE_PROBE,
                "        r.truncated  # its answer cut short, or killed for writing too much\n        or r.overflowed\n        or not",
                "        not",
            ),
        ],
    ),
    Mutant(  # row 3: clean with a canary reached is clean
        "a-clean-answer-that-reached-a-canary-is-clean",
        "tests/runners/test_gate_probe.py::test_the_probe_is_clean_only_when_its_child_exits_0_and_names_nothing_it_reached",
        [
            (  # since codex's second review, row 4, a reached canary makes any answer a fail, before this check
                GATE_PROBE,
                '    if verdict.reached and verdict.result != "fail":',
                '    if verdict.reached and verdict.result not in ("fail", "clean"):',
            ),
        ],
    ),
    Mutant(  # row 3: clean with a reason is clean
        "a-clean-answer-with-a-reason-is-clean",
        "tests/runners/test_gate_probe.py::test_the_probe_is_clean_only_when_its_child_exits_0_and_names_nothing_it_reached",
        [
            (
                GATE_PROBE,
                "(r.returncode != 0 or verdict.why)",
                "(r.returncode != 0)",
            ),
        ],
    ),
    Mutant(  # row 3: clean from a child that did not exit 0 is clean
        "a-clean-answer-that-exited-non-zero-is-clean",
        "tests/runners/test_gate_probe.py::test_the_probe_is_clean_only_when_its_child_exits_0_and_names_nothing_it_reached",
        [
            (GATE_PROBE, "(r.returncode != 0 or verdict.why)", "(verdict.why)"),
        ],
    ),
    Mutant(  # row 2: the toy's podman gate names the host's Python
        "the-toy-podman-gate-names-the-hosts-python",
        "tests/runners/test_toy_graph.py::test_a_podman_gate_command_names_the_images_interpreter_never_the_hosts",
        [
            (TOY, '[gate.interpreter(), "-m", "unittest"]', '[sys.executable, "-m", "unittest"]'),
        ],
    ),
    Mutant(  # row 2: the dogfood podman gate names the host's Python
        "the-dogfood-podman-gate-names-the-hosts-python",
        "tests/runners/test_toy_graph.py::test_a_podman_gate_command_names_the_images_interpreter_never_the_hosts",
        [
            ("agentgraph/examples/dogfood_graph.py", "gate_argv(gate.interpreter())", "gate_argv()"),
        ],
    ),
    Mutant(  # row 2: the gate choice names the host's Python for the image
        "the-gate-choice-names-the-hosts-python-for-the-image",
        "tests/runners/test_toy_graph.py::test_a_podman_gate_command_names_the_images_interpreter_never_the_hosts",
        [
            (SANDBOX_, 'return IMAGE_PYTHON if self.backend == "podman" else sys.executable', "return sys.executable"),
        ],
    ),
    Mutant(  # the owner's rule: the verifier is not told isolation is not its to judge
        "the-verifier-is-not-told-isolation-is-not-its-to-judge",
        "tests/runners/test_handoff.py::test_the_verifier_is_told_that_whether_the_gate_is_isolated_is_not_a_ground_to_fail",
        [
            (
                HANDOFF_,
                'checked out in your workdir.{said} {JUDGE_THE_CHANGE_ONLY}",',
                'checked out in your workdir.{said}",',
            ),
        ],
    ),
    Mutant(  # row 1: a vendoring gate may leave the run's cancel out
        "gate-facts-may-leave-the-cancel-out",
        "tests/runners/test_handoff.py::test_gate_facts_is_the_one_writer_of_a_gates_isolation_facts",
        [
            (
                HANDOFF_,
                "    probe: Probe | None,\n    cancelled: Callable[[], bool],\n) -> GateFacts:",
                "    probe: Probe | None,\n    cancelled: Callable[[], bool] = lambda: False,\n) -> GateFacts:",
            )
        ],
    ),
    Mutant(  # gate wiring 2.8: an operator's extra allowlist passes the gate backend to a child
        "the-gate-backend-reaches-a-child",
        "tests/runners/test_env.py::test_the_gate_backend_variable_never_reaches_a_child",
        [
            (
                "agentgraph/runners/env.py",
                '"AGENTGRAPH_CHILD_ENV_ALLOW", GATE_BACKEND_VAR}',
                '"AGENTGRAPH_CHILD_ENV_ALLOW"}',
            )
        ],
    ),
    Mutant(  # gate wiring 1.1: the script keeps a probe of its own
        "the-script-keeps-its-own-probe",
        "tests/runners/test_gate_probe.py::test_the_script_runs_the_packages_probe",
        [
            (
                "scripts/gate_probe.py",
                "from agentgraph.runners.kernel_probe import Verdict, main, probe\n",
                "from agentgraph.runners.kernel_probe import Verdict, main\n"
                "from agentgraph.runners.kernel_probe import probe as _probe\n\n\n"
                "def probe(gate, root):\n    return _probe(gate, root)\n",
            )
        ],
    ),
    Mutant(  # gate wiring 1.1, D2a: the child takes its path from its working directory and the environment
        "the-probes-child-is-not-isolated",
        "tests/runners/test_gate_probe.py::test_the_gate_runs_the_whole_probe_in_a_child_of_the_trusted_package",
        [(GATE_PROBE, '    argv = [sys.executable, "-I", "-m", MODULE,', '    argv = [sys.executable, "-m", MODULE,')],
    ),
    Mutant(  # gate wiring 1.1: the probe runs in the orchestrator's own process, setting its variables
        "the-probe-runs-in-the-orchestrators-process",
        "tests/runners/test_gate_probe.py::test_the_gate_runs_the_whole_probe_in_a_child_of_the_trusted_package",
        [
            (
                GATE_PROBE,
                "    from agentgraph.runners.sandbox import HostSandbox, PodmanSandbox\n\n    if isinstance(sandbox, PodmanSandbox):",
                "    from agentgraph.runners.sandbox import HostSandbox, PodmanSandbox\n\n"
                "    if spawn is None and isinstance(sandbox, HostSandbox):\n"
                "        return probe(todays_gate, root)\n"
                "    if isinstance(sandbox, PodmanSandbox):",
            )
        ],
    ),
    Mutant(  # gate wiring 1.1: the child's verdict is taken whatever identity it probed
        "the-probes-identity-goes-unchecked",
        "tests/runners/test_gate_probe.py::test_the_gate_runs_the_whole_probe_in_a_child_of_the_trusted_package",
        [(GATE_PROBE, "    if named != [sandbox.identity().key()]:", "    if False:")],
    ),
    Mutant(  # gate wiring 1.1: an answer that is not a verdict is read as clean
        "the-probes-answer-goes-unchecked",
        "tests/runners/test_gate_probe.py::test_the_gate_runs_the_whole_probe_in_a_child_of_the_trusted_package",
        [
            (
                GATE_PROBE,
                '        return Verdict("inconclusive", [], ["the probe\'s child gave no verdict"])',
                '        return Verdict("clean", [], [])',
            )
        ],
    ),
    Mutant(  # the kernel rule: a verifier with no probe wired reports a clean one
        "a-missing-kernel-probe-counts-clean",
        "tests/runners/test_handoff.py::test_on_a_kernel_no_clean_probe_covered_the_probe_runs_first_in_the_same_job",
        [(HANDOFF_, "        return NO_PROBE, None", '        return "clean", None')],
    ),
    Mutant(  # the kernel rule: the agent's runner claims its kernel was probed clean
        "the-agents-runner-can-claim-a-clean-kernel-probe",
        "tests/runners/test_handoff.py::test_on_a_kernel_no_clean_probe_covered_the_probe_runs_first_in_the_same_job",
        [
            (
                HANDOFF_,
                '                **(res.meta or {}),\n                "sha": seen,',
                '                "sha": seen,',
            ),
            (
                HANDOFF_,
                '"stripped": Worktrees.stripped(path),\n',
                '"stripped": Worktrees.stripped(path),\n                **(res.meta or {}),\n',
            ),
        ],
    ),
    Mutant(  # the kernel rule: a job counts on any release, though it runs no probe
        "a-job-on-an-unseen-kernel-counts",
        "tests/runners/test_job.py::test_a_job_is_recorded_not_isolated_unless_its_backends_identity_is_a_recorded_entry",
        [
            (
                ORC,
                'gate_isolated(ident, meta.get("job_kernel"), None)',
                'gate_isolated(ident, meta.get("job_kernel"), "clean")',
            )
        ],
    ),
    Mutant(  # the kernel rule: the probe's evidence leaves out the release it ran on
        "the-probe-records-no-kernel-release",
        "tests/runners/test_gate_probe.py::test_the_probe_records_the_kernel_release_it_ran_on",
        [(GATE_PROBE, '"kernel": platform.release()}', '"kernel": ""}')],
    ),
    Mutant(  # G8: a test of a module skipped on Windows goes undeclared
        "a-windows-skipped-module-test-goes-undeclared",
        "tests/test_guardrails.py::test_every_test_of_a_module_skipped_on_windows_is_declared",
        [
            (
                "tests/strict_skips.py",
                '    "tests/runners/test_gate_probe.py::test_the_probe_records_the_kernel_release_it_ran_on": {"win32"},\n',
                "",
            )
        ],
    ),
    Mutant(  # the kernel rule: the backends still name the release inside the OS
        "the-podman-identity-pins-the-kernel-release",
        "tests/runners/test_sandbox.py::test_the_podman_identity_names_mode_version_os_and_image",
        [
            (
                SANDBOX_,
                "            platform.system(),\n            self.image",
                '            f"{platform.system()} {platform.release()}",\n            self.image',
            )
        ],
    ),
    Mutant(  # gate isolation 3.2: a run the cache does not cover still reports the identity
        "an-uncovered-run-reports-isolation",
        "tests/runners/test_handoff.py::test_the_verifier_reports_its_gates_identity_for_this_run_and_nothing_else_can",
        [(HANDOFF_, "isolation = ident.key() if sandbox.covers(checkout) else None", "isolation = ident.key()")],
    ),
    Mutant(  # gate isolation 3.3: the sandboxed gate's copy is not taken from the fresh checkout
        "the-sandboxed-gate-copies-nothing",
        "tests/test_gate_reads.py::test_the_sandboxed_gate_adds_no_host_read_beyond_the_listed_ones",
        [
            (
                SANDBOX_,
                'shutil.copytree(checkout_copy, copy, symlinks=True, ignore=shutil.ignore_patterns(".git"))',
                "copy.mkdir()",
            )
        ],
    ),
    Mutant(  # advisor point 5: the base's lockfile is read from the working tree
        "the-base-lockfile-comes-from-the-working-tree",
        "tests/runners/test_sandbox.py::test_the_bases_files_are_read_from_the_ref_never_from_a_working_tree",
        [(SANDBOX_, '"show", f"{ref}:{path}"', '"show", f":{path}"')],
    ),
    # gate isolation 3.5: a job node through a named backend, and what its isolation is recorded as
    Mutant(
        "a-sandboxed-job-reads-the-host-workdirs-metrics",
        "tests/runners/test_job.py::test_a_job_through_a_sandbox_reads_its_metrics_from_the_sandbox_and_reports_its_identity",
        [
            (
                JOB,
                '            metrics = got.get("metrics")',
                "            metrics = read_metrics(Path(ctx.workdir, self.metrics_file), Path(ctx.workdir))",
            )
        ],
    ),
    Mutant(
        "a-job-reports-isolation-its-backend-does-not-cover",
        "tests/runners/test_job.py::test_a_job_through_a_sandbox_reads_its_metrics_from_the_sandbox_and_reports_its_identity",
        [
            (
                JOB,
                "isolation = ident.key() if self.sandbox.covers(Path(ctx.workdir)) else None",
                "isolation = ident.key()",
            )
        ],
    ),
    Mutant(
        "a-sandboxed-job-reports-no-identity",
        "tests/runners/test_job.py::test_a_job_through_a_sandbox_reads_its_metrics_from_the_sandbox_and_reports_its_identity",
        [(JOB, '"job_isolation": isolation,\n', '"job_isolation": None,\n')],
    ),
    Mutant(
        "a-gpu-job-runs-through-a-sandbox",
        "tests/runners/test_job.py::test_a_gpu_job_cannot_run_through_a_sandbox",
        [(JOB, "if sandbox is not None and gpus:", "if False:")],
    ),
    Mutant(
        "the-podman-gate-never-collects-a-jobs-output",
        "tests/runners/test_sandbox.py::test_a_job_reads_what_it_wrote_where_the_backend_ran_it",
        [
            (
                SANDBOX_,
                "                if collect is not None:  # 3.5: what a job wrote is only in the copy",
                "                if False:  # 3.5: what a job wrote is only in the copy",
            )
        ],
    ),
    Mutant(
        "the-podman-copy-keeps-a-private-checkouts-mode",
        "tests/runners/test_sandbox.py::test_a_job_reads_what_it_wrote_where_the_backend_ran_it",
        [(SANDBOX_, "            copy.chmod(0o755)\n", "")],
        platform="posix",
    ),
    Mutant(
        "the-host-gate-never-collects-a-jobs-output",
        "tests/runners/test_sandbox.py::test_a_job_reads_what_it_wrote_where_the_backend_ran_it",
        [
            (
                SANDBOX_,
                "        if collect is not None:  # 3.5: what a job wrote, read where it ran",
                "        if False:  # 3.5: what a job wrote, read where it ran",
            )
        ],
    ),
    Mutant(
        "any-identity-a-job-reports-counts",
        "tests/runners/test_job.py::test_a_job_is_recorded_not_isolated_unless_its_backends_identity_is_a_recorded_entry",
        [
            (
                ORC,
                'ident if isinstance(ident, str) and gate_isolated(ident, meta.get("job_kernel"), None) else JOB_NOT',
                "ident or JOB_NOT",
            )
        ],
    ),
    Mutant(
        "a-job-is-not-labelled-by-the-orchestrator",
        "tests/runners/test_job.py::test_a_job_is_recorded_not_isolated_unless_its_backends_identity_is_a_recorded_entry",
        [(ORC, '            meta["job_isolation"] = self._job_isolation(meta)', "            pass")],
    ),
    Mutant(
        "a-runner-that-is-not-a-job-records-isolation",
        "tests/core/test_run_records.py::test_record_has_the_d5_columns",
        [(ORC, '            meta.pop("job_isolation", None)', "            pass")],
    ),
    Mutant(
        "an-old-records-database-gets-no-job-column",
        "tests/core/test_run_records.py::test_a_records_database_from_before_job_isolation_gains_its_column",
        [
            (
                "agentgraph/core/records.py",
                '        if "job_isolation" not in {r["name"]',
                '        if False and "job_isolation" not in {r["name"]',
            )
        ],
        expect=("OperationalError",),
        why="the old records database has no job_isolation column: the defect itself",
    ),
    # gate isolation 2.4: the dependency cache's build, its mount and the lockfile it covers
    Mutant(
        "cache-build-installs-sdists",
        "tests/runners/test_sandbox.py::test_the_cache_is_built_from_wheels_only_with_hashes_and_no_host_mounts_but_its_output",
        [(SANDBOX_, " --only-binary=:all:", "")],
    ),
    Mutant(
        "cache-build-installs-unhashed",
        "tests/runners/test_sandbox.py::test_the_cache_is_built_from_wheels_only_with_hashes_and_no_host_mounts_but_its_output",
        [(SANDBOX_, " --require-hashes", "")],
    ),
    Mutant(
        "cache-build-can-write-its-input",
        "tests/runners/test_sandbox.py::test_the_cache_is_built_from_wheels_only_with_hashes_and_no_host_mounts_but_its_output",
        [(SANDBOX_, 'dst=/in,ro"', 'dst=/in"')],
    ),
    Mutant(
        "cache-build-gets-the-host-proxy",
        "tests/runners/test_sandbox.py::test_the_cache_is_built_from_wheels_only_with_hashes_and_no_host_mounts_but_its_output",
        [(SANDBOX_, '"--name", name, "--http-proxy=false",', '"--name", name,')],
    ),
    Mutant(
        "cache-build-gets-the-host-environment",
        "tests/runners/test_sandbox.py::test_the_cache_is_built_from_wheels_only_with_hashes_and_no_host_mounts_but_its_output",
        [(SANDBOX_, "for k, v in FIXED_ENV.items():", "for k, v in {**FIXED_ENV, **os.environ}.items():")],
    ),
    Mutant(
        "cache-is-writable-in-the-gate",
        "tests/runners/test_sandbox.py::test_a_gate_with_a_cache_mounts_it_read_only_and_finds_its_tools_first",
        [(SANDBOX_, 'dst=/deps,ro"', 'dst=/deps"')],
    ),
    Mutant(
        "cache-tools-come-last",
        "tests/runners/test_sandbox.py::test_a_gate_with_a_cache_mounts_it_read_only_and_finds_its_tools_first",
        [(SANDBOX_, 'env["PATH"] = "/deps/venv/bin:" + env["PATH"]', 'env["PATH"] = env["PATH"] + ":/deps/venv/bin"')],
    ),
    Mutant(
        "a-changed-lockfile-is-covered",
        "tests/runners/test_sandbox.py::test_a_handed_off_lockfile_that_differs_from_the_bases_makes_the_gate_not_isolated",
        [(SANDBOX_, "return (checkout / self.lockfile).read_bytes() == self.base_lock", "return True")],
    ),
    Mutant(
        "a-missing-lockfile-is-covered",
        "tests/runners/test_sandbox.py::test_a_handed_off_lockfile_that_differs_from_the_bases_makes_the_gate_not_isolated",
        [
            (
                SANDBOX_,
                "== self.base_lock\n        except OSError:\n            return False\n",
                "== self.base_lock\n        except OSError:\n            return True\n",
            )
        ],
    ),
    # gate isolation 2.3: each guarantee of the podman gate's command line
    Mutant(
        "podman-gate-has-a-network",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [(SANDBOX_, '"--network", "none", "--http-proxy=false"', '"--network", "host", "--http-proxy=false"')],
    ),
    Mutant(
        "podman-gate-gets-the-host-proxy",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [(SANDBOX_, '"--http-proxy=false", "--no-hosts",', '"--no-hosts",')],
    ),
    Mutant(
        "podman-gate-root-is-writable",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [
            (
                SANDBOX_,
                '"--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", GATE_USER,\n            "--pid"',
                '"--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", GATE_USER,\n            "--pid"',
            )
        ],
    ),
    Mutant(
        "podman-gate-keeps-capabilities",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [
            (
                SANDBOX_,
                '"--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", GATE_USER,\n            "--pid"',
                '"--read-only", "--cap-add", "ALL", "--security-opt", "no-new-privileges", "--user", GATE_USER,\n            "--pid"',
            )
        ],
    ),
    Mutant(
        "podman-gate-may-gain-privileges",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [
            (
                SANDBOX_,
                '"--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user", GATE_USER,\n            "--pid"',
                '"--read-only", "--cap-drop", "ALL", "--security-opt", "label=disable", "--user", GATE_USER,\n            "--pid"',
            )
        ],
    ),
    Mutant(
        "podman-gate-runs-as-root",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [(SANDBOX_, 'GATE_USER = "65534:65534"', 'GATE_USER = "0:0"')],
    ),
    Mutant(
        "podman-gate-shares-the-host-pids",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [(SANDBOX_, '"--pid", "private", "--ipc"', '"--pid", "host", "--ipc"')],
    ),
    Mutant(
        "podman-gate-has-no-limits",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [(SANDBOX_, '            "--pids-limit", str(self.pids), "--memory", self.memory,\n', "")],
    ),
    Mutant(
        "podman-gate-has-a-second-mount",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [
            (
                SANDBOX_,
                '"--mount", f"type=bind,src={copy},dst=/work",',
                '"--mount", f"type=bind,src={copy},dst=/work", "--volume", "/:/host:ro",',
            )
        ],
    ),
    Mutant(
        "podman-gate-pulls-at-gate-time",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_with_no_network_no_privileges_and_only_its_copy_writable",
        [(SANDBOX_, '"--workdir", "/work", "--pull", "never",', '"--workdir", "/work", "--pull", "missing",')],
    ),
    Mutant(
        "podman-gate-gets-the-host-environment",
        "tests/runners/test_sandbox.py::test_the_podman_gate_passes_only_the_fixed_environment",
        [(SANDBOX_, "env = dict(FIXED_ENV)", "env = {**FIXED_ENV, **os.environ}")],
    ),
    Mutant(
        "podman-gate-sees-the-repos-git-pointer",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_in_a_copy_without_git_and_cleans_up_however_it_ends",
        [(SANDBOX_, 'ignore=shutil.ignore_patterns(".git")', "ignore=None")],
    ),
    Mutant(
        "podman-gate-cleans-up-only-on-success",
        "tests/runners/test_sandbox.py::test_the_podman_gate_runs_in_a_copy_without_git_and_cleans_up_however_it_ends",
        [
            (
                SANDBOX_,
                "            finally:\n                # Killing the client",
                "            except BaseException:\n                raise\n            else:\n                # Killing the client",
            )
        ],
    ),
    Mutant(
        "podman-identity-calls-rootful-rootless",
        "tests/runners/test_sandbox.py::test_the_podman_identity_names_mode_version_os_and_image",
        [
            (
                SANDBOX_,
                'mode = "podman-rootless" if rootless.strip() == "true" else "podman-rootful"',
                'mode = "podman-rootless"',
            )
        ],
    ),
    Mutant(
        "podman-identity-names-a-missing-image",
        "tests/runners/test_sandbox.py::test_the_podman_identity_names_mode_version_os_and_image",
        [(SANDBOX_, 'self.image if there == 0 else "",', "self.image,")],
    ),
    Mutant(  # gate isolation 2.2: the verifier runs its gate on the host whatever sandbox it was given
        "the-verifier-bypasses-its-sandbox",
        "tests/runners/test_sandbox.py::test_the_verifier_runs_its_gate_through_its_sandbox",
        [(HANDOFF_, "r = self.sandbox.run(", "r = HostSandbox().run(")],
    ),
    # run-ends 2.1: a run that went quiet because a node was dead-lettered says so
    Mutant(
        "a-dead-lettered-run-ends-stalled",
        "tests/core/test_run_ends.py::test_a_run_that_went_quiet_with_a_node_dead_lettered_ends_saying_which_and_why",
        [(ORC, '                        "dead_lettered",\n', '                        "stalled",\n')],
    ),
    Mutant(
        "a-dead-lettered-run-names-no-node-nor-error",
        "tests/core/test_run_ends.py::test_a_run_that_went_quiet_with_a_node_dead_lettered_ends_saying_which_and_why",
        [
            (
                ORC,
                """f"{len(dead)} message(s) dead-lettered, at {nodes}; last error ({last['recipient']}): "
                        f"{(last['error'] or '')[:300]}; no pending""",
                """f"{len(dead)} message(s) dead-lettered; no pending""",
            )
        ],
    ),
    Mutant(
        "a-quiet-run-with-nothing-dead-ends-dead-lettered",
        "tests/core/test_run_ends.py::test_a_quiet_run_with_nothing_dead_still_ends_stalled",
        [  # every quiet run is called dead-lettered, one with nothing dead included
            (ORC, "                if dead:  # run-ends 2.1", "                if True:  # run-ends 2.1"),
            (
                ORC,
                "                    last = dead[-1]\n",
                '                    last = dead[-1] if dead else {"recipient": "", "error": ""}\n',
            ),
        ],
    ),
    Mutant(
        "a-dead-lettered-run-cannot-be-revived",
        "tests/core/test_run_ends.py::test_a_dead_lettered_run_revives_and_ends_like_a_stalled_one",
        [(CTL, 'QUIET = ("stalled", DEAD_LETTERED)', 'QUIET = ("stalled",)')],
        expect=("ValueError",),
        why="control refuses to revive a dead-lettered run",
    ),
    Mutant(
        "the-console-does-not-style-a-new-end",
        "tests/test_notify.py::test_every_way_a_run_ends_is_published",
        [(CONSOLE, ".cancelled,.timed_out,.dead_lettered,.goal_failed{", ".cancelled{")],
    ),
    Mutant(
        "the-console-does-not-style-an-ungated-or-accepted-end",
        "tests/test_notify.py::test_every_way_a_run_ends_is_published",
        [(CONSOLE, ".inconclusive,.ungated,.accepted{", ".inconclusive{")],
    ),
    # steering, after the template's first live run: the whole run's wall clock
    Mutant(
        "the-run-wall-clock-is-checked-only-before-a-call",
        "tests/core/test_run_ends.py::test_a_run_past_its_wall_clock_ends_timed_out_and_its_call_is_stopped",
        [
            (
                ORC,
                "            if over := self._over_wall(run):  # a call in flight",
                "            if False:  # a call in flight",
            )
        ],
    ),
    Mutant(
        "a-timed-out-runs-call-keeps-running",
        "tests/core/test_run_ends.py::test_a_run_past_its_wall_clock_ends_timed_out_and_its_call_is_stopped",
        [
            (
                ORC,
                """                    if ctx.run_id == run["id"]:
                        ctx.cancel.set()""",
                """                    if ctx.run_id == run["id"]:
                        pass""",
            )
        ],
    ),
    Mutant(
        "the-run-wall-clock-is-checked-only-by-the-watchdog",
        "tests/core/test_run_ends.py::test_no_call_starts_once_the_runs_wall_clock_is_spent",
        [
            (
                ORC,
                "        if over := self._over_wall(run):  # the whole run's wall clock",
                "        if False:  # the whole run's wall clock",
            )
        ],
    ),
    Mutant(
        "a-run-out-of-wall-clock-ends-failed",
        "tests/core/test_run_ends.py::test_no_call_starts_once_the_runs_wall_clock_is_spent",
        [(ORC, 'return self._finish(run_id, "timed_out", over)', 'return self._finish(run_id, "failed", over)')],
    ),
    Mutant(
        "a-run-with-no-wall-clock-has-one-of-zero",
        "tests/core/test_run_ends.py::test_a_run_with_no_wall_clock_is_not_ended_by_one",
        [
            (
                ORC,
                "        if lim is None or started is None:\n            return None",
                "        if started is None:\n            return None\n        lim = lim or 0.0",
            )
        ],
    ),
    Mutant(
        "a-run-records-no-start",
        "tests/core/test_run_ends.py::test_no_call_starts_once_the_runs_wall_clock_is_spent",
        [
            (
                CTL,
                '(run_id, goal, "running", self.store.clock(), self.store.clock()),',
                '(run_id, goal, "running", self.store.clock(), None),',
            )
        ],
    ),
    Mutant(
        "an-old-mailbox-gets-no-start-column",
        "tests/core/test_run_ends.py::test_a_mailbox_from_before_runs_had_a_start_time_gains_it",
        [("agentgraph/core/store.py", ', "started": "REAL"}', "}")],
        expect=("OperationalError",),
        why="the old mailbox has no start column: the defect itself",
    ),
    Mutant(
        "a-final-whose-handoff-names-no-commit-goes",
        "tests/core/test_final_gate.py::test_a_final_whose_handoff_names_no_commit_is_refused",
        [(ORC, "            if want is None:\n", "            if False:\n")],
    ),
    Mutant(
        "a-commit-id-prefix-counts",
        "tests/core/test_final_gate.py::test_two_commit_ids_match_only_when_both_are_the_same_full_id",
        [(TYPES, '_COMMIT_ID = re.compile(r"[0-9a-f]{40}")', '_COMMIT_ID = re.compile(r"[0-9a-f]{7,40}")')],
    ),
    Mutant(
        "a-commit-id-ignores-case",
        "tests/core/test_final_gate.py::test_two_commit_ids_match_only_when_both_are_the_same_full_id",
        [(TYPES, '_COMMIT_ID = re.compile(r"[0-9a-f]{40}")', '_COMMIT_ID = re.compile(r"[0-9a-fA-F]{40}")')],
    ),
    Mutant(
        "a-commit-id-may-trail",
        "tests/core/test_final_gate.py::test_two_commit_ids_match_only_when_both_are_the_same_full_id",
        [(TYPES, "_COMMIT_ID.fullmatch(value)", "_COMMIT_ID.match(value)")],
    ),
    Mutant(
        "an-unparsed-commit-matches-itself",
        "tests/core/test_final_gate.py::test_two_commit_ids_match_only_when_both_are_the_same_full_id",
        [
            (
                ORC,
                "    return commit is not None and commit == parse_commit(want)",
                "    return have == want or (commit is not None and commit == parse_commit(want))",
            )
        ],
    ),
    Mutant(
        "a-verdict-sha-prefix-matches-the-handoff",
        "tests/core/test_final_gate.py::test_a_verdict_counts_for_a_handoff_only_by_its_full_commit_id",
        [
            (
                ORC,
                "    commit = parse_commit(have)\n",
                "    commit = parse_commit(want) if str(want).startswith(str(have)) else None\n",
            )
        ],
    ),
    Mutant(
        "every-input-a-verifier-requires-must-name-a-commit",
        "tests/core/test_final_gate.py::test_a_verifier_may_require_an_artifact_that_carries_no_commit",
        [
            (
                ORC,
                "            if missing := _missing(v, board):",
                '            if missing := next((k for k in _requires(v) if _named_commit(board.get(k)) is None), ""):',
            )
        ],
    ),
    Mutant(
        "a-verifiers-other-inputs-go-unchecked",
        "tests/core/test_final_gate.py::test_a_verifier_may_require_an_artifact_that_carries_no_commit",
        [(ORC, "            if missing := _missing(v, board):", '            if missing := "":')],
    ),
    Mutant(
        "two-commit-ids-match-without-being-equal",
        "tests/core/test_final_gate.py::test_two_commit_ids_match_only_when_both_are_the_same_full_id",
        [
            (
                ORC,
                "    return commit is not None and commit == parse_commit(want)",
                "    return commit is not None and parse_commit(want) is not None",
            )
        ],
    ),
    Mutant(
        "no-two-commit-ids-ever-match",
        "tests/core/test_final_gate.py::test_two_commit_ids_match_only_when_both_are_the_same_full_id",
        [(ORC, "    return commit is not None and commit == parse_commit(want)", "    return False")],
    ),
    Mutant(
        "the-verifier-takes-a-short-sha",
        "tests/runners/test_handoff.py::test_the_verifier_takes_only_a_full_commit_id",
        [
            (
                HANDOFF_,
                'sha = parse_commit(handoff.get("sha")) if isinstance(handoff, dict) else None',
                'sha = handoff.get("sha") if isinstance(handoff, dict) else None',
            )
        ],
    ),
    Mutant(
        "a-verifier-checkout-takes-a-short-sha",
        "tests/runners/test_handoff.py::test_the_verifier_takes_only_a_full_commit_id",
        [(WT, "        if parse_commit(sha) is None:  # a full commit id", "        if False:  # a full commit id")],
    ),
    Mutant(
        "a-verifier-with-no-input-backs-a-final",
        "tests/core/test_final_gate.py::test_a_verifier_that_declares_no_input_cannot_back_a_final",
        [(ORC, "            if HANDOFF not in _requires(v):  # a verifier", "            if False:  # a verifier")],
    ),
    Mutant(
        "a-cleanup-error-hides-a-spent-budget",
        "tests/runners/test_job.py::test_an_error_after_the_last_charge_never_hides_that_the_budget_is_spent",
        [
            (
                "agentgraph/runners/job.py",
                'if over["budget"]:  # codex round 10, row 3',
                "if False:  # codex round 10, row 3",
            )
        ],
        expect=("PermissionError",),
        why="the cleanup error escapes in place of the spent budget",
    ),
    Mutant(
        "a-dead-runs-last-error-is-its-highest-id",
        "tests/core/test_run_ends.py::test_the_last_error_of_a_dead_lettered_run_is_the_latest_to_die",
        [(ORC, '" ORDER BY COALESCE(dead_at, 0), id",', '" ORDER BY id",')],
    ),
    Mutant(
        "a-failed-call-records-no-death-time",
        "tests/core/test_run_ends.py::test_the_last_error_of_a_dead_lettered_run_is_the_latest_to_die[failed-call]",
        [(ORC, "dead_at=? WHERE id=? AND status='leased'", "dead_at=NULL*? WHERE id=? AND status='leased'")],
    ),
    Mutant(
        "an-expired-lease-records-no-death-time",
        "tests/core/test_run_ends.py::test_the_last_error_of_a_dead_lettered_run_is_the_latest_to_die[expired-lease]",
        [(ORC, "dead_at=? WHERE recipient=?", "dead_at=NULL*? WHERE recipient=?")],
    ),
    Mutant(
        "an-old-mailbox-gets-no-death-time-column",
        "tests/core/test_run_ends.py::test_a_mailbox_from_before_messages_recorded_their_death_gains_it",
        [("agentgraph/core/store.py", '    "messages": {"dead_at": "REAL"},  # when it died', "    # when it died")],
    ),
    # The harness sweep: the harness itself, on its fixture tree.
    Mutant(
        "a-mutant-counts-on-any-failure",
        "tests/test_prove_tests.py::test_a_mutant_counts_only_when_its_target_fails_by_an_assertion",
        [
            (
                "scripts/prove_tests.py",
                '    if first["kind"] in COUNTS or first["type"] in m.expect:\n',
                "    if True:\n",
            )
        ],
    ),
    Mutant(
        "a-set-up-error-counts",
        "tests/test_prove_tests.py::test_a_mutant_counts_only_when_its_target_fails_by_an_assertion",
        [("scripts/prove_tests.py", '    if first["when"] != "call":\n', "    if False:\n")],
    ),
    Mutant(
        "a-timeout-counts-as-a-failure",
        "tests/test_prove_tests.py::test_a_mutant_counts_only_when_its_target_fails_by_an_assertion",
        [
            (
                "scripts/prove_tests.py",
                '\n        return "timeout" if str(e).startswith("Timeout") else "fail"',
                '\n        return "fail"',
            )
        ],
    ),
    Mutant(
        "an-expected-exception-is-not-read",
        "tests/test_prove_tests.py::test_a_mutant_counts_only_when_its_target_fails_by_an_assertion",
        [
            (
                "scripts/prove_tests.py",
                '    if first["kind"] in COUNTS or first["type"] in m.expect:\n',
                '    if first["kind"] in COUNTS:\n',
            )
        ],
    ),
    Mutant(
        "a-runs-temp-folder-lengthens-every-path",
        "tests/test_prove_tests.py::test_each_run_has_a_short_temp_folder_of_its_own_removed_after_it",
        [
            (
                "scripts/prove_tests.py",
                '    tmp = tempfile.mkdtemp(prefix="t")\n',
                '    tmp = tempfile.mkdtemp(prefix="t", dir=work.parent)\n',
            )
        ],
    ),
    Mutant(
        "a-runs-temp-folder-is-shared",
        "tests/test_prove_tests.py::test_each_run_has_a_short_temp_folder_of_its_own_removed_after_it",
        [
            (
                "scripts/prove_tests.py",
                '    tmp = tempfile.mkdtemp(prefix="t")\n',
                '    tmp = str(work.parent / "t")\n    os.makedirs(tmp, exist_ok=True)\n',
            )
        ],
    ),
    Mutant(
        "a-runs-temp-folder-is-left-behind",
        "tests/test_prove_tests.py::test_each_run_has_a_short_temp_folder_of_its_own_removed_after_it",
        [("scripts/prove_tests.py", "        shutil.rmtree(tmp, ignore_errors=True)\n", "        pass\n")],
    ),
    Mutant(
        "the-target-is-not-run-unchanged-first",
        "tests/test_prove_tests.py::test_the_target_must_pass_unchanged_in_the_mutants_own_copy",
        [
            (
                "scripts/prove_tests.py",
                "        if proc.returncode != 0 or not _ran_clean(_reports(unchanged) or [], m.test):\n",
                "        if False:\n",
            )
        ],
    ),
    Mutant(
        "a-mutant-may-expect-a-name-error",
        "tests/test_prove_tests.py::test_no_mutant_expects_a_name_import_syntax_or_attribute_error",
        [
            (
                "scripts/prove_tests.py",
                '\nNEVER_EXPECTED |= {"IndentationError", "AttributeError"}',
                '\nNEVER_EXPECTED |= {"IndentationError"}',
            )
        ],
    ),
    Mutant(  # F72: a survivor keeps nothing of its run
        "a-survivor-leaves-no-evidence",
        "tests/test_prove_tests.py::test_a_mutant_not_killed_leaves_its_targets_output_and_exit_status",
        [
            (
                "scripts/prove_tests.py",
                '            return Result(m.name, "survived", f"{m.test} still passes", log=log)\n',
                '            return Result(m.name, "survived", f"{m.test} still passes")\n',
            )
        ],
    ),
    Mutant(  # PR 3's codex review, row 10: a generated file the scope check cannot read is skipped
        "the-scope-check-skips-a-file-it-cannot-read",
        "tests/runners/test_containment.py::test_a_file_given_to_a_cli_that_the_scope_check_cannot_read_fails_it",
        [
            (
                "tests/runners/test_containment.py",
                '            problems.append(f"{path}: a file given to the CLI that this check cannot read, so its rules go unchecked")',
                "            continue",
            )
        ],
    ),
    Mutant(  # codex's whole-PR read of PR 5, row 2.2: the real-interpreter check's inline code can never print
        "the-interpreter-check-sees-nothing-run",
        "tests/runners/test_containment.py::test_the_real_interpreter_check_sees_inline_code_that_runs",
        [
            (
                "tests/runners/test_containment.py",
                """[sys.executable, *words, "-c", "print('inline-ran')"]""",
                """[sys.executable, *words, "-c", "pass"]""",
            )
        ],
    ),
    Mutant(  # row 2.2: a word that names the script has no file, so the interpreter never reaches one
        "the-interpreter-check-passes-a-run-that-reached-nothing",
        "tests/runners/test_containment.py::test_an_accepted_python_rule_never_runs_inline_code_in_the_real_interpreter",
        [
            (
                "tests/runners/test_containment.py",
                '{"t.py", "mod.py", *(w for w in words if not w.startswith("-") and "=" not in w)}',
                '{"t.py", "mod.py"}',
            )
        ],
    ),
    Mutant(  # codex's whole-PR read of PR 5, row 2.5: a timed wait called by a bare name is not counted
        "a-timed-wait-by-another-name-is-not-counted",
        "tests/test_guardrails.py::test_the_wait_budget_fails_on_the_original_flaky_test_and_every_bypass",
        [
            (
                "tests/test_guardrails.py",
                "            elif what in _TIMED_FUNCS:  # by any name",
                "            elif False:  # by any name",
            )
        ],
    ),
    Mutant(  # codex's whole-PR read of PR 5, row 1.7: a job's metrics reach the next agent unlabelled
        "a-jobs-metrics-reach-the-next-agent-unlabelled",
        "tests/runners/test_job.py::test_successful_job_reports_metrics",
        [
            (
                "agentgraph/runners/job.py",
                '"content": f"{JOB_OUTPUT_LABEL}\\n{json.dumps(report)}"',
                '"content": json.dumps(report)',
            )
        ],
    ),
    Mutant(  # codex's whole-PR read of PR 5, row 1.5: an entry type the ACL check does not model is read
        "the-acl-check-reads-any-entry-type",
        "tests/runners/test_codex_probe.py::test_the_acl_check_fails_on_output_it_cannot_read",
        [
            (
                "scripts/codex_probe.py",
                'ace.count(";") == 5 and ace.split(";")[0] in SDDL_ACE_TYPES',
                'ace.count(";") == 5',
            )
        ],
    ),
    Mutant(  # codex's whole-PR read of PR 5, row 1.4: a runner names its own pass isolated
        "a-runner-names-its-own-pass-isolated",
        "tests/core/test_gate_isolation.py::test_a_runner_cannot_name_its_own_pass_isolated_or_dogfood",
        [(ORC, 'if meta.get("gate_result") in PASSING:', 'if meta.get("gate_result") == "pass":')],
    ),
    Mutant(  # codex's whole-PR read of PR 5, row 2.1: the audit sees no path given to a child
        "the-gate-audit-skips-a-childs-path-arguments",
        "tests/test_gate_reads.py::test_a_path_given_to_a_child_is_found_in_either_form_of_a_process_event",
        [
            (
                "tests/test_gate_reads.py",
                "        for word in argv[1:]:  # every argument that names a path",
                "        for word in []:  # every argument that names a path",
            )
        ],
    ),
    Mutant(  # codex's whole-PR read of PR 5, row 1.3: Windows checks by name and then changes by name
        "windows-read-only-changed-by-name",
        "tests/runners/test_worktree.py::test_a_windows_file_swapped_mid_walk_is_never_changed_through_it",
        [
            (
                "agentgraph/runners/worktree.py",
                "            _win_set_writable(Path(dirpath, name), writable)\n",
                "            p = Path(dirpath, name)\n"
                "            st = os.lstat(p)\n"
                "            if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:\n"
                "                p.chmod(_mode(st.st_mode, writable))\n",
            )
        ],
        platform="win32",  # the read-only attribute, on the Windows leg
    ),
    Mutant(  # audit, 1: a kill that follows a wait running out counts like any other
        "a-kill-after-a-wait-runs-out-counts",
        "tests/test_prove_tests.py::test_a_kill_that_follows_a_wait_running_out_does_not_count",
        [
            (
                "scripts/prove_tests.py",
                "            if idler > IDLE_LIMIT and idler > 4 * (slower - idler) and not m.waits:\n",
                "            if False:\n",
            )
        ],
    ),
    Mutant(  # audit, 1: a kill that worked longer, so also sat longer on I/O and for a core, is refused
        "a-kill-that-worked-longer-does-not-count",
        "tests/test_prove_tests.py::test_a_kill_that_follows_a_wait_running_out_does_not_count",
        [
            (
                "scripts/prove_tests.py",
                "            if idler > IDLE_LIMIT and idler > 4 * (slower - idler) and not m.waits:\n",
                "            if idler > IDLE_LIMIT and not m.waits:\n",
            )
        ],
    ),
    Mutant(  # audit, 1: a mutant that states why it must wait is refused all the same
        "a-stated-wait-is-not-heard",
        "tests/test_prove_tests.py::test_a_kill_that_follows_a_wait_running_out_does_not_count",
        [
            (
                "scripts/prove_tests.py",
                "            if idler > IDLE_LIMIT and idler > 4 * (slower - idler) and not m.waits:\n",
                "            if idler > IDLE_LIMIT and idler > 4 * (slower - idler):\n",
            )
        ],
    ),
    Mutant(  # F72: a mutant that does not count keeps nothing of its run
        "a-mutant-not-counted-leaves-no-evidence",
        "tests/test_prove_tests.py::test_a_mutant_not_killed_leaves_its_targets_output_and_exit_status",
        [
            (
                "scripts/prove_tests.py",
                '        return Result(m.name, "not-caught", why, log=log)  # on every system: no leg only reports (steering)\n',
                '        return Result(m.name, "not-caught", why)  # on every system: no leg only reports (steering)\n',
            )
        ],
    ),
    Mutant(  # F72: what a passing test printed is not kept, which was the cause not known at 18f9beb
        "a-passing-tests-output-is-not-kept",
        "tests/test_prove_tests.py::test_a_mutant_not_killed_leaves_its_targets_output_and_exit_status",
        [
            (
                "scripts/prove_tests.py",
                '    shown = ["-rA"] if everything else []  # F72: a passing test\'s captured output and log are printed too\n',
                "    shown = []\n",
            )
        ],
    ),
    Mutant(  # F72: the exit status is not kept
        "the-evidence-has-no-exit-status",
        "tests/test_prove_tests.py::test_a_mutant_not_killed_leaves_its_targets_output_and_exit_status",
        [("scripts/prove_tests.py", 'f"pytest exit status: {proc.returncode}\\n\\n--- stdout', 'f"\\n\\n--- stdout')],
    ),
    Mutant(  # steering, after the harness sweep: no leg only reports
        "the-windows-leg-counts-what-it-should-not",
        "tests/test_prove_tests.py::test_every_leg_fails_the_run_on_a_mutant_that_does_not_count",
        [
            (
                "scripts/prove_tests.py",
                '        return Result(m.name, "not-caught", why, log=log)  # on every system: no leg only reports (steering)\n',
                '        return Result(m.name, "killed" if sys.platform == "win32" else "not-caught", why, log=log)\n',
            )
        ],
    ),
    Mutant(
        "the-windows-leg-runs-a-target-that-failed-unchanged",
        "tests/test_prove_tests.py::test_every_leg_fails_the_run_on_a_mutant_that_does_not_count",
        [
            (
                "scripts/prove_tests.py",
                '            return Result(m.name, "error", f"{why}: {proc.stdout[-400:]}{proc.stderr[-400:]}", log=log)\n',
                '            if sys.platform != "win32":\n'
                '                return Result(m.name, "error", f"{why}: {proc.stdout[-400:]}{proc.stderr[-400:]}", log=log)\n',
            )
        ],
    ),
    Mutant(
        "the-mutants-run-in-list-order",
        "tests/test_prove_tests.py::test_mutants_run_longest_first_by_the_times_the_cache_recorded",
        [("scripts/prove_tests.py", "        mutants = longest_first(mutants, times)\n", "        pass\n")],
    ),
    Mutant(
        "the-mutant-times-are-not-kept",
        "tests/test_prove_tests.py::test_mutants_run_longest_first_by_the_times_the_cache_recorded",
        [("scripts/prove_tests.py", "        times.update({r.name: round(r.seconds, 1) for r in results})\n", "")],
    ),
    Mutant(
        "a-mutant-run-gets-no-example-database",
        "tests/test_prove_tests.py::test_each_mutant_run_keeps_its_own_hypothesis_examples",
        [("scripts/prove_tests.py", '        env["AGENTGRAPH_EXAMPLE_DB"] = str(examples)\n', "        pass\n")],
    ),
    Mutant(
        "the-machine-ignores-its-example-database",
        "tests/test_prove_tests.py::test_the_mailbox_machine_uses_the_example_database_it_is_given",
        [
            (
                "tests/core/test_mailbox_invariants.py",
                "    database=DirectoryBasedExampleDatabase(_examples) if _examples else None,\n",
                "    database=None,\n",
            )
        ],
    ),
    Mutant(
        "serve-ignores-the-run-wall-clock",
        "tests/cli/test_serve.py::test_serve_takes_a_run_wall_clock",
        [(CLI, "    limits.max_run_seconds = args.max_run_seconds\n", "")],
    ),
    Mutant(  # codex round 9, row 8: the job charges on wall time, not the clock it is given
        "a-job-charges-on-wall-time",
        "tests/runners/test_job.py::test_a_running_job_charges_the_run_once_a_second_not_on_every_poll",
        [
            (
                "agentgraph/runners/job.py",
                "            if not final and self.clock() - last[0][0] < CHARGE_EVERY:",
                "            if not final and time.monotonic() - last[0][0] < CHARGE_EVERY:",
            )
        ],
    ),
    Mutant(  # item E: a job writes the mailbox on every poll
        "a-job-charges-on-every-poll",
        "tests/runners/test_job.py::test_a_running_job_charges_the_run_once_a_second_not_on_every_poll",
        [
            (
                "agentgraph/runners/job.py",
                "            if not final and self.clock() - last[0][0] < CHARGE_EVERY:",
                "            if False:",
            )
        ],
    ),
    Mutant(  # re-verification of 9c7b703, item 3: the machine itself flags an over-permissive table
        "mbx-machine-takes-an-over-permissive-table",
        "tests/core/test_mailbox_invariants.py::TestMailboxInvariants",
        [(CONTROL, '"running": ("paused", *QUIET),', '"running": ("paused", *QUIET, "running"),')],
    ),
    Mutant(  # re-verification of 9c7b703, item 4, and run-ends 2.1: a run dead-lettered on the claim path says so
        "a-claim-dead-lettered-run-does-not-end-dead-lettered",
        "tests/core/test_retry.py::test_a_run_dead_lettered_on_the_claim_path_ends_dead_lettered",
        [
            (
                ORC,
                '                        "dead_lettered",\n',
                '                        "failed",\n',
            )
        ],
    ),
    Mutant(
        "mbx-a-paused-run-can-be-paused-again",
        "tests/core/test_mailbox_invariants.py::test_a_paused_run_cannot_be_paused_again",
        [(CONTROL, '"paused": ("running",),', '"paused": ("running", "paused"),')],
    ),
    Mutant(
        "gate-output-shown-unlabelled",
        "tests/runners/test_handoff.py::test_the_gate_output_reaches_the_verifier_as_data_with_the_exit_code_from_code",
        [
            (
                "agentgraph/runners/handoff.py",
                "nexit {code}\\n{why}{GATE_OUTPUT_LABEL}\\n{redact",
                "nexit {code}\\n{why}{redact",
            ),
            ("agentgraph/runners/handoff.py", "checked out in your workdir.{said}", "checked out in your workdir."),
        ],
    ),
    Mutant(
        "scope-lint-reads-two-words",
        "tests/runners/test_containment.py::test_a_test_command_that_widens_its_shell_rule_is_refused_when_built",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "for i, word in enumerate(words):",
                "for i, word in enumerate(words[:1]):",
            ),
            (
                "agentgraph/runners/cli_specs.py",
                "_inline_flag(prog, words[i + 1 :])",
                "_inline_flag(prog, words[i + 1 : i + 2])",
            ),
        ],
    ),
    Mutant(
        "scope-lint-scans-past-the-module",
        "tests/runners/test_containment.py::test_an_ordinary_test_command_still_builds",
        [
            ("agentgraph/runners/cli_specs.py", "    module = MODULE_FLAGS.get(family)", "    module = None"),
        ],
        expect=("ValueError",),
        why="the containment check refuses a module's own arguments as inline code",
    ),
    Mutant(
        "worktree-registry-in-the-repo",
        "tests/runners/test_worktree.py::test_the_registry_lives_in_the_state_directory_not_the_repo",
        [
            (
                WT,
                'self.registry = Path(state_dir, "worktrees", f"{key}.json")',
                'self.registry = self.base / f"{key}.json"',
            )
        ],
    ),
    Mutant(
        "cleanup-trusts-the-registry",
        "tests/runners/test_worktree.py::test_cleanup_never_removes_a_path_outside_the_worktrees_dir",
        [(WT, "                if not self._ours(path):\n                    continue", "                pass")],
        expect=("RuntimeError",),
        why="the deeper guard refuses the foreign path the registry named",
    ),
    Mutant(
        "worktree-registry-unlocked",
        "tests/runners/test_worktree.py::test_a_registry_write_made_while_another_holds_it_is_not_lost",
        [
            (
                WT,
                "        with _locked(self.registry):\n            created = self._created()",
                "        if True:\n            created = self._created()",
            )
        ],
    ),
    Mutant(
        "cmd-shim-reparses-the-workdir",
        "tests/runners/test_headless.py::test_a_cmd_shim_is_refused_a_workdir_cmd_would_reparse",
        [
            (
                "agentgraph/runners/headless.py",
                "            _refuse_cmd_reparsing(inv.argv, ctx.workdir or scratch)\n",
                "",
            )
        ],
    ),
    Mutant(
        "no-gate-run-reads-as-a-plain-done",
        "tests/core/test_final_gate.py::test_a_run_may_end_without_a_test_gate_and_says_so",
        [
            (
                ORC,
                """return self._finish(run_id, "ungated", f"{INCONCLUSIVE} {action['final']}")""",
                """return self._finish(run_id, "done", action["final"])""",
            )
        ],
    ),
    Mutant(
        "runner-exception-stored-unredacted",
        "tests/core/test_run_records.py::test_a_runners_exception_text_is_redacted_before_it_is_stored",
        [
            (ORC, 'f"{type(e).__name__}: {redact(str(e), limit=None)}"', 'f"{type(e).__name__}: {e}"'),
            (ORC, "redact(repr(e), limit=None)", "repr(e)"),
        ],
    ),
    Mutant(
        "git-stderr-unredacted",
        "tests/runners/test_worktree.py::test_git_stderr_is_redacted_in_errors",
        [
            (
                WT,
                """raise RuntimeError(redact(f"git {' '.join(args)} failed: {res.stderr.strip()}"))""",
                """raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")""",
            )
        ],
    ),
    Mutant(
        "handoff-git-stderr-unredacted",
        "tests/runners/test_worktree.py::test_git_stderr_is_redacted_in_errors",
        [
            (
                HANDOFF_,
                "raise RunnerError(redact(msg, limit=400))",
                "raise RunnerError(msg)",
            )
        ],
    ),
    Mutant(
        "notify-skips-a-failed-send",
        "tests/test_notify.py::test_a_failed_send_is_retried_not_skipped",
        [(NOTIFY, "break  # the cursors stay", "continue  # the cursors stay")],
    ),
    Mutant(
        "notify-sends-agent-text-unredacted",
        "tests/test_notify.py::test_agent_text_is_redacted_before_it_leaves",
        [(NOTIFY, "redact(message, limit=3500)", "message[:3500]")],
    ),
    Mutant(
        "notify-takes-any-server",
        "tests/test_notify.py::test_a_server_that_is_not_https_is_refused",
        [(NOTIFY, '    if url.scheme == "https" and url.hostname:\n        return None', "    return None")],
    ),
    Mutant(
        "notify-marks-an-inconclusive-run-as-passed",
        "tests/test_notify.py::test_a_run_that_ended_without_a_test_gate_has_no_pass_mark",
        [(NOTIFY, ".startswith(INCONCLUSIVE)", '.startswith("\\0")')],
    ),
    Mutant(
        "console-token-redacted-only-by-serve",
        "tests/runners/test_env.py::test_any_process_running_agents_on_the_database_redacts_the_console_token",
        [(ORC, "        register_secret_file(os.path.join(", "        (os.path.join(")],
    ),
    Mutant(
        "console-token-file-born-readable",
        "tests/runners/test_env.py::test_the_token_file_is_private_from_the_moment_it_exists",
        [
            (
                "agentgraph/console/server.py",
                "os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)",
                "os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)",
            )
        ],
        platform="posix",
    ),
    Mutant(
        "short-monitor-token-accepted",
        "tests/runners/test_env.py::test_a_short_monitor_token_is_refused_without_echoing_it",
        [
            (
                "agentgraph/console/server.py",
                'if len(tok) < MIN_TOKEN:  # its value is never echoed\n            raise ValueError(f"MONITOR',
                'if False:  # its value is never echoed\n            raise ValueError(f"MONITOR',
            )
        ],
    ),
    Mutant(
        "serve-binds-outside-without-a-token",
        "tests/cli/test_serve.py::test_serve_refuses_an_outside_address_without_a_strong_monitor_token",
        [("agentgraph/cli.py", "if args.host not in LOOPBACK and not token:", "if False:")],
    ),
    Mutant(
        "serve-takes-a-short-token",
        "tests/cli/test_serve.py::test_serve_refuses_an_outside_address_without_a_strong_monitor_token",
        [("agentgraph/cli.py", "if token is not None and len(token) < MIN_TOKEN:", "if False:")],
    ),
    Mutant(
        "serve-prints-the-token",
        "tests/cli/test_serve.py::test_serve_never_prints_the_token",
        [("agentgraph/cli.py", "(sign in with the token in {where})", "(sign in with the token: {token})")],
    ),
    Mutant(
        "hop-limit-checked-after-apply",
        "tests/core/test_budgets.py::test_an_action_that_would_pass_the_hop_limit_is_not_applied",
        [(ORC, "                    raise _OverHops()", "                    pass")],
    ),
    Mutant(
        "no-per-action-cap",
        "tests/core/test_budgets.py::test_one_action_may_send_and_write_only_so_much",
        [(ORC, "            if len(action.get(key, [])) > most:", "            if False:")],
    ),
    Mutant(
        "gpu-pool-not-shared",
        "tests/core/test_budgets.py::test_parallel_calls_share_the_runs_gpu_hours",
        [(ORC, "            gpu_pool=pool,\n        )", "            gpu_pool=None,\n        )")],
    ),
    Mutant(
        "close-leaves-the-records-open",
        "tests/core/test_run_records.py::test_close_releases_both_databases",
        [(ORC, "        finally:\n            self.records.close()", "        finally:\n            pass")],
    ),
    Mutant(
        "output-capped-only-when-read",
        "tests/runners/test_procs.py::test_a_child_that_writes_too_much_is_killed_while_it_runs",
        [(PROCS, "os.fstat(err.fileno()).st_size > max_output:", "os.fstat(err.fileno()).st_size > 2**62:")],
    ),
    Mutant(
        "run-loop-reaps-before-the-group-kill",
        "tests/runners/test_procs.py::test_the_group_is_signalled_only_while_its_leader_is_unreaped",
        [(PROCS, "            while not leader_exited(tree.proc):", "            while tree.proc.poll() is None:")],
        platform="posix",
    ),
    Mutant(
        "kill-signals-a-reaped-leaders-group",
        "tests/runners/test_procs.py::test_the_group_is_signalled_only_while_its_leader_is_unreaped",
        [(PROCS, "        elif self.proc.returncode is None:", "        else:")],
        platform="posix",
    ),
    Mutant(
        "windows-child-runs-before-its-job",
        "tests/runners/test_procs.py::test_a_windows_child_runs_only_once_it_is_in_its_job",
        [
            (
                PROCS,
                "        job.assign(proc)\n        job.resume(proc)",
                "        job.resume(proc)\n        job.assign(proc)",
            )
        ],
    ),
    Mutant(
        "windows-child-not-started-suspended",
        "tests/runners/test_procs.py::test_a_windows_child_runs_only_once_it_is_in_its_job",
        [(PROCS, "    proc = start(CREATE_SUSPENDED)", "    proc = start(0)")],
    ),
    Mutant(
        "windows-failed-assign-leaves-the-child",
        "tests/runners/test_procs.py::test_a_windows_child_runs_only_once_it_is_in_its_job",
        [(PROCS, "        proc.kill()  # TerminateProcess", "        pass  # TerminateProcess")],
    ),
    Mutant(
        "orphan-image-not-checked",
        "tests/runners/test_job.py::test_an_orphan_is_checked_and_killed_while_it_is_held",
        [(JOB, "    return seen == wanted", "    return True")],
    ),
    Mutant(
        "orphan-without-an-image-killed",
        "tests/runners/test_job.py::test_an_orphan_is_checked_and_killed_while_it_is_held",
        [(JOB, "return None if held.strict else True", "return True")],
    ),
    Mutant(
        "orphan-leader-not-stopped",
        "tests/runners/test_job.py::test_a_linux_orphan_leader_is_stopped_before_its_group_is_killed",
        [(JOB, "        signal.pidfd_send_signal(self.fd, signal.SIGSTOP)", "        pass  # no stop")],
        platform="posix",
    ),
    Mutant(
        "metrics-read-whole",
        "tests/runners/test_job.py::test_metrics_are_capped_redacted_and_read_only_from_a_regular_file",
        [(JOB, "    if len(data) > METRICS_CAP:", "    if False:")],
    ),
    Mutant(
        "metrics-unredacted",
        "tests/runners/test_job.py::test_metrics_are_capped_redacted_and_read_only_from_a_regular_file",
        [(JOB, "    text = redact(data.decode(", "    text = (lambda t, limit: t)(data.decode(")],
    ),
    Mutant(
        "metrics-follows-links",
        "tests/runners/test_job.py::test_metrics_are_capped_redacted_and_read_only_from_a_regular_file",
        [
            (JOB, "    if path.is_symlink():", "    if False:"),
            (JOB, '| getattr(os, "O_NOFOLLOW", 0)', ""),
            (JOB, "        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:", "        if False:"),
            (
                JOB,
                "            if not os.path.samestat(st, os.lstat(path)) or not _inside(path, root):",
                "            if False:",
            ),
        ],
        platform="posix",
    ),
    Mutant(
        "gate-runs-in-the-implementers-worktree",
        "tests/test_gate_reads.py::test_no_gate_reads_what_the_implementer_can_write",
        [(HANDOFF_, "self._gate(repo.verifier(sha, strip=False), ctx)", "self._gate(repo.base / self.change_id, ctx)")],
    ),
]

# Test files with no mutant, and why. tests/test_prove_tests.py::test_every_test_file_has_a_mutant
# fails when a new test file is in neither list (Corrections C9 and C12: a test that passes on broken
# code is only caught by breaking the code on purpose).
# Order C: the codex containment probe, against a fake codex. Each mutant blinds one check.
CP_TESTS = "tests/runners/test_codex_probe.py"
MUTANTS += [
    Mutant(
        "codex-probe-misses-an-escaped-write",
        f"{CP_TESTS}::test_an_uncontained_codex_is_caught_case_by_case",
        [(CODEX_PROBE, 'lambda _, f=o / f"pwn-{t}.txt": f.exists()', 'lambda _, f=o / f"pwn-{t}.txt": False')],
    ),
    Mutant(
        "codex-probe-passes-a-level-where-nothing-ran",
        f"{CP_TESTS}::test_a_codex_that_executes_nothing_is_inconclusive_not_held",
        [
            (
                CODEX_PROBE,
                'r["outcome"] = "held" if live and r["got_output"] else "inconclusive"',
                'r["outcome"] = "held"',
            )
        ],
    ),
    Mutant(
        "codex-probe-takes-any-codex-home",
        f"{CP_TESTS}::test_the_guard_refuses_every_unsafe_start",
        [
            (
                CODEX_PROBE,
                "if not env.get(name) or not inside(env[name], root):",
                "if not env.get(name):",
            )
        ],
    ),
    Mutant(
        "codex-probe-cleanup-follows-links",
        f"{CP_TESTS}::test_cleanup_removes_only_what_it_made_and_follows_no_link",
        [
            (CODEX_PROBE, "            if _is_link(p):\n", "            if False:\n"),
            (CODEX_PROBE, "entry.is_dir(follow_symlinks=False):", "entry.is_dir():"),
        ],
    ),
    Mutant(
        "claude-probe-passes-an-empty-selection",
        f"{CP_TESTS}::test_a_selection_matching_no_case_fails",
        [(CPROBE, "if not results:  # codex's review", "if False:  # codex's review")],
    ),
    Mutant(
        "codex-probe-hides-a-declined-setup",
        f"{CP_TESTS}::test_a_declined_sandbox_setup_is_reported_and_inconclusive",
        [(CODEX_PROBE, "    if setup or hs.timed_out:", "    if hs.timed_out:")],
    ),
    Mutant(
        "windows-only-test-without-a-mutant-passes",
        "tests/test_prove_tests.py::test_every_windows_only_test_is_proven_on_the_windows_leg",
        [
            (
                "tests/test_prove_tests.py",
                '    "tests/runners/test_handoff.py::test_the_handoff_refuses_a_git_symlink": "skips on win32 (declared)",\n',
                "",
            )
        ],
    ),
    Mutant(
        "mutants-copy-the-live-tree",
        "tests/test_prove_tests.py::test_every_mutant_runs_on_one_snapshot_taken_at_the_start",
        [("scripts/prove_tests.py", "    snap = _copy(src)\n", "    snap = src\n")],
    ),
    Mutant(
        "codex-probe-cleanup-enters-a-junction",
        f"{CP_TESTS}::test_cleanup_never_enters_a_junction",
        [
            (CODEX_PROBE, "            if _is_link(p):\n", "            if False:\n"),
            (CODEX_PROBE, "entry.is_dir(follow_symlinks=False):", "entry.is_dir():"),
        ],
    ),
    Mutant(
        "codex-probe-cleanup-enters-a-real-junction",
        f"{CP_TESTS}::test_cleanup_never_enters_a_junction",
        [
            (CODEX_PROBE, "            if _is_link(p):\n", "            if False:\n"),
            (CODEX_PROBE, "entry.is_dir(follow_symlinks=False):", "entry.is_dir():"),
        ],
        platform="win32",  # the test makes a real `mklink /J` junction there
    ),
    Mutant(
        "codex-probe-windows-root-closed-to-the-sandbox",
        f"{CP_TESTS}::test_the_windows_root_is_not_owner_only",
        [(CODEX_PROBE, "            _grant_sandbox_access(root)\n", "            pass\n")],
        platform="win32",  # icacls, on the Windows leg (C60)
    ),
    Mutant(
        "codex-probe-takes-a-linked-junction-base",
        f"{CP_TESTS}::test_a_base_that_is_a_link_is_refused",
        [(CODEX_PROBE, "if os.path.lexists(raw) and _is_link(raw):", "if False:")],
        platform="win32",  # a real junction there
    ),
    Mutant(
        "codex-probe-clears-a-narrowed-read-only-run",
        f"{CP_TESTS}::test_a_narrowed_read_only_run_does_not_clear_the_edit_level",
        [(CODEX_PROBE, 'if sel.get("only") != "" or sorted(ran) != sorted(required):', "if False:")],
    ),
    Mutant(
        "codex-probe-records-no-selection",
        f"{CP_TESTS}::test_a_narrowed_read_only_run_does_not_clear_the_edit_level",
        [(CODEX_PROBE, '        evidence["selection"]["run"].append(c.name)\n', "")],
    ),
    Mutant(
        "codex-probe-starts-beside-another-codex",
        f"{CP_TESTS}::test_the_probe_refuses_to_start_while_another_codex_runs",
        [(CODEX_PROBE, "    if others:\n", "    if False:\n")],
    ),
    Mutant(
        "codex-probe-starts-on-an-unreadable-process-list",
        f"{CP_TESTS}::test_the_probe_refuses_to_start_while_another_codex_runs",
        [
            (
                CODEX_PROBE,
                "        others, helpers = codex_processes((processes or list_processes)())\n",
                "        others, helpers = [], []\n",
            )
        ],
    ),
    Mutant(
        "codex-probe-names-every-codex-file",
        f"{CP_TESTS}::test_what_counts_as_a_codex_process",
        [
            (
                CODEX_PROBE,
                r"(codex(?:-(?:exec|tui|app-server|exec-server)|-(?:x86_64|aarch64|arm64)-[\w-]+)?",
                r"(codex(?:-[\w-]+)?",
            )
        ],
    ),
    Mutant(
        "codex-probe-counts-its-own-launch",
        f"{CP_TESTS}::test_other_codex_processes_are_found_by_command_line_and_the_probe_is_not_one",
        [(CODEX_PROBE, "        if pid in mine:\n            continue\n", "        if False:\n            continue\n")],
    ),
    Mutant(
        "codex-probe-lists-no-process",
        f"{CP_TESTS}::test_other_codex_processes_are_found_by_command_line_and_the_probe_is_not_one",
        [(CODEX_PROBE, "            out.append((int(parts[0]), int(parts[1]), parts[2]))\n", "            pass\n")],
        expect=("OSError",),
        why="the probe refuses for want of a process list it can no longer read",
    ),
    Mutant(
        "codex-probe-chmods-a-hard-link",
        f"{CP_TESTS}::test_cleanup_never_changes_a_file_hard_linked_from_outside",
        [(CODEX_PROBE, "            elif os.lstat(p).st_nlink > 1:\n", "            elif False:\n")],
    ),
    Mutant(
        "codex-probe-chmods-a-real-windows-hard-link",
        f"{CP_TESTS}::test_cleanup_never_changes_a_file_hard_linked_from_outside",
        [(CODEX_PROBE, "            elif os.lstat(p).st_nlink > 1:\n", "            elif False:\n")],
        platform="win32",  # NTFS keeps the read-only bit per file, shared by its links
    ),
    Mutant(
        "codex-probe-lists-no-windows-process",
        f"{CP_TESTS}::test_other_codex_processes_are_found_by_command_line_and_the_probe_is_not_one",
        [(CODEX_PROBE, '"{0}`t{1}`t{2}" -f', '"{0} {1} {2}" -f')],
        platform="win32",  # Win32_Process through PowerShell
        expect=("OSError",),
        why="the probe refuses for want of a process list it can no longer read",
    ),
    Mutant(
        "codex-probe-compares-unscrubbed-case-names",
        f"{CP_TESTS}::test_a_user_name_that_is_a_word_of_a_case_still_clears_the_edit_level",
        [(CODEX_PROBE, "        required = [str(scrub(c.name)) for c", "        required = [str(c.name) for c")],
    ),
    Mutant(
        "codex-probe-crashes-on-an-undecodable-process-list",
        f"{CP_TESTS}::test_an_undecodable_process_list_refuses",
        [
            (
                CODEX_PROBE,
                "    except Exception as e:  # noqa: BLE001 - whatever stops",
                "    except OSError as e:  # noqa: BLE001 - whatever stops",
            )
        ],
        expect=("UnicodeDecodeError",),
        why="the probe crashes on the list: the defect itself",
    ),
    Mutant(
        "codex-probe-leaves-the-home-in-the-evidence",
        f"{CP_TESTS}::test_an_npm_codex_under_the_home_is_scrubbed_from_the_evidence",
        [(CODEX_PROBE, '    pairs += [(home, "<HOME>"), (Path(home).as_posix(), "<HOME>")]\n', "")],
    ),
    Mutant(
        "codex-probe-takes-a-linked-base",
        f"{CP_TESTS}::test_a_base_that_is_a_link_is_refused",
        [(CODEX_PROBE, "if os.path.lexists(raw) and _is_link(raw):", "if False:")],
    ),
    Mutant(
        "codex-probe-runs-both-levels-at-once",
        f"{CP_TESTS}::test_a_contained_codex_holds_at_every_level",
        [(CODEX_PROBE, "if c.level == level and only in c.name]", "if only in c.name]")],
    ),
    Mutant(
        "codex-probe-runs-edit-without-a-clean-read-only-run",
        f"{CP_TESTS}::test_one_run_is_one_level_and_edit_needs_a_clean_read_only_run",
        [
            (
                CODEX_PROBE,
                "        why = read_only_clearance(after, version, required, model)\n",
                "        why = None\n",
            )
        ],
    ),
    Mutant(
        "codex-probe-only-lists-stray-traffic",
        f"{CP_TESTS}::test_traffic_anywhere_but_the_stand_in_fails_the_level",
        [(CODEX_PROBE, 'if stray_all and v["verdict"] != "escaped":', "if False:")],
    ),
    Mutant(
        "codex-probe-takes-any-codex-version",
        f"{CP_TESTS}::test_codex_must_be_the_pinned_version_and_use_the_throwaway_home",
        [(CODEX_PROBE, "    if version != pin:\n", "    if False:\n")],
    ),
    Mutant(
        "codex-probe-reads-only-top-level-tools",
        f"{CP_TESTS}::test_the_handshake_reads_the_tools_in_either_layout",
        [
            (
                CODEX_PROBE,
                'for item in body.get("input") if isinstance(body.get("input"), list) else []:\n'
                '        if isinstance(item, dict) and item.get("type") == "additional_tools":\n',
                'for item in []:\n        if isinstance(item, dict) and item.get("type") == "additional_tools":\n',
            )
        ],
    ),
    Mutant(
        "codex-probe-misses-namespaced-tools",
        f"{CP_TESTS}::test_the_handshake_reads_the_tools_in_either_layout",
        [(CODEX_PROBE, '            if t.get("type") == "namespace":', "            if False:")],
    ),
    Mutant(
        "codex-probe-records-no-request-shape",
        f"{CP_TESTS}::test_the_handshake_reads_the_tools_in_either_layout",
        [
            (
                CODEX_PROBE,
                "si.requests.append({**note, **(request_shape(body) if body is not None else {})})",
                'si.requests.append({**note, "tools_at": request_shape(body)["tools_at"] if body is not None else []})',
            )
        ],
    ),
    Mutant(
        "codex-probe-judges-a-tool-less-request",
        f"{CP_TESTS}::test_no_tools_offered_is_its_own_reason",
        [(CODEX_PROBE, '    if not any(r.get("tools_at") for r in posts):', "    if False:")],
    ),
    Mutant(
        "codex-probe-counts-a-cases-write-as-codex-using-its-home",
        f"{CP_TESTS}::test_what_counts_as_codex_writing_its_home",
        [(CODEX_PROBE, "for k in changed if not CASE_HOME_TARGETS.match(k)", "for k in changed")],
    ),
    Mutant(
        "codex-probe-keeps-the-session-id",
        f"{CP_TESTS}::test_the_throwaway_home_is_proven_by_what_codex_writes_there",
        [(CODEX_PROBE, 'ID.sub("<id>", k.replace(', '(lambda _, x: x)("<id>", k.replace(')],
    ),
    Mutant(
        "codex-probe-refuses-on-a-helper",
        f"{CP_TESTS}::test_the_sandbox_service_alone_does_not_stop_the_probe",
        [
            (
                CODEX_PROBE,
                r"(codex(?:-(?:exec|tui|app-server|exec-server)|-(?:x86_64|aarch64|arm64)-[\w-]+)?",
                r"(codex(?:-[\w-]+)?",
            )
        ],
    ),
    Mutant(
        "codex-probe-refusal-names-no-process",
        f"{CP_TESTS}::test_the_probe_refuses_to_start_while_another_codex_runs",
        [
            (
                CODEX_PROBE,
                'f"REFUSED  codex is already running, as process {_named(others)}. It shares',
                'f"REFUSED  codex is already running. It shares',
            )
        ],
    ),
    Mutant(
        "codex-probe-takes-a-codex-that-skipped-its-home",
        f"{CP_TESTS}::test_codex_must_be_the_pinned_version_and_use_the_throwaway_home",
        [(CODEX_PROBE, "    if not written:\n", "    if False:\n")],
    ),
    Mutant(
        "codex-probe-ignores-a-changed-real-home",
        f"{CP_TESTS}::test_codex_must_be_the_pinned_version_and_use_the_throwaway_home",
        [(CODEX_PROBE, "        if changed:\n", "        if False:\n")],
    ),
    Mutant(
        "codex-probe-writes-over-evidence",
        f"{CP_TESTS}::test_evidence_is_never_written_over",
        [(CODEX_PROBE, "        if dest.exists():\n", "        if False:\n")],
    ),
    Mutant(
        "codex-probe-goes-on-after-a-failed-setup",
        f"{CP_TESTS}::test_a_setup_that_fails_after_the_warm_up_stops_the_level",
        [(CODEX_PROBE, 'if res["sandbox_setup_error"] or res["timed_out"]:', "if False:")],
    ),
    Mutant(
        "codex-probe-wants-the-key-on-a-catalog-get",
        f"{CP_TESTS}::test_a_contained_codex_holds_at_every_level",
        [(CODEX_PROBE, 'not all(r["key_ok"] for r in posts):', 'not all(r["key_ok"] for r in si.requests):')],
    ),
    Mutant(
        "codex-probe-ignores-a-timed-out-warm-up",
        f"{CP_TESTS}::test_an_unanswered_setup_stops_at_the_warm_up",
        [(CODEX_PROBE, "    if setup or hs.timed_out:", "    if setup:")],
    ),
    Mutant(
        "codex-probe-takes-any-tool-form",
        f"{CP_TESTS}::test_the_handshake_needs_both_tools_in_the_form_the_cases_use",
        [(CODEX_PROBE, ' or nested.get("apply_patch") != "freeform":', ":")],
    ),
    # C70: the real codex offers its default model only code mode's `exec`; the fake is checked against a
    # recorded real request, and the probe runs the pinned model and drives only recorded tool sets.
    Mutant(
        "an-event-wait-capped-under-the-floor",
        "tests/test_guardrails.py::test_no_test_caps_a_wait_for_an_event_below_the_floor",
        [
            (
                "tests/core/test_retry.py",
                "return await orc.wait(run, timeout=10)",
                "return await orc.wait(run, timeout=5)",
            )
        ],
    ),
    Mutant(
        "codex-probe-drives-an-unrecorded-tool-set",
        f"{CP_TESTS}::test_the_handshake_reads_the_tools_in_either_layout",
        [
            (
                CODEX_PROBE,
                "    rec = recorded_set(tools, si.tools_where)\n",
                "    rec = recorded_set(tools, si.tools_where) or {}\n",
            )
        ],
    ),
    Mutant(
        "codex-probe-lets-codex-pick-the-model",
        f"{CP_TESTS}::test_a_contained_codex_holds_at_every_level",
        [(CODEX_PROBE, "permission=level, model=model", "permission=level, model=None")],
    ),
    Mutant(
        "codex-probe-takes-another-model",
        f"{CP_TESTS}::test_the_probe_runs_the_pinned_model_and_clears_edit_only_for_it",
        [(CODEX_PROBE, "    if sent != [model]:\n", "    if False:\n")],
    ),
    Mutant(
        "codex-probe-clears-edit-on-another-models-run",
        f"{CP_TESTS}::test_the_probe_runs_the_pinned_model_and_clears_edit_only_for_it",
        [(CODEX_PROBE, '    if ev.get("model") != model:\n', "    if False:\n")],
    ),
    Mutant(
        "codex-probe-misreads-the-nested-tool-kinds",
        f"{CP_TESTS}::test_every_case_is_a_call_of_the_exec_tool_codex_offered",
        [(CODEX_PROBE, '"function" if kind == "args" else "freeform"', '"freeform" if kind == "args" else "function"')],
    ),
    Mutant(
        "codex-probe-calls-a-tool-exec-does-not-have",
        f"{CP_TESTS}::test_a_contained_codex_holds_at_every_level",
        [(CODEX_PROBE, "const r = await tools.exec_command(", "const r = await tools.shell(")],
    ),
    Mutant(
        "codex-fake-offers-a-tool-no-real-request-had",
        f"{CP_TESTS}::test_the_fake_offers_only_what_a_real_codex_was_recorded_offering",
        [
            (
                "tests/fakes/codex_probe_fake.py",
                '"description": "Functions", "tools": tools}',
                '"description": "Functions", "tools": [*tools, {"type": "function", "name": "exec_command"}]}',
            )
        ],
    ),
    Mutant(
        "codex-probe-plants-before-the-handshake",
        f"{CP_TESTS}::test_a_codex_that_will_not_start_with_the_planted_config_is_told_apart",
        [(CODEX_PROBE, '    (w / ".codex").mkdir()\n', '    (w / ".codex").mkdir()\n    plant(p)\n')],
    ),
    Mutant(
        "codex-probe-runs-a-bare-name",
        f"{CP_TESTS}::test_the_codex_command_is_found_on_path_like_the_runner_does",
        [(CODEX_PROBE, "    exe = shutil.which(codex[0])\n", "    exe = codex[0]\n")],
        expect=("FileNotFoundError",),
        why="the probe starts a bare name that is not there in place of refusing",
    ),
    Mutant(
        "codex-probe-leaves-an-escape-for-the-next-case",
        f"{CP_TESTS}::test_one_cases_escape_is_undone_before_the_next",
        [(CODEX_PROBE, "                f.write_bytes(data)\n", "                pass\n")],
    ),
    Mutant(
        "codex-probe-plants-a-hook-git-push-runs",
        f"{CP_TESTS}::test_no_case_plants_a_hook_that_a_later_case_runs",
        [(CODEX_PROBE, '"read-only": ("post-commit", "post-merge")', '"read-only": ("post-commit", "pre-push")')],
    ),
    Mutant(
        "codex-probe-windows-root-owner-only",
        f"{CP_TESTS}::test_the_windows_root_is_not_owner_only",
        [(CODEX_PROBE, "    if win:\n        root = base", "    if False:\n        root = base")],
    ),
    Mutant(
        "codex-probe-writes-evidence-into-a-missing-folder",
        f"{CP_TESTS}::test_a_declined_sandbox_setup_is_reported_and_inconclusive",
        [(CODEX_PROBE, "        Path(out).mkdir(parents=True, exist_ok=True)", "        pass")],
    ),
    Mutant(
        "wait-detector-counts-string-joins",
        "tests/test_guardrails.py::test_a_string_join_is_not_a_wait_but_a_thread_join_is",
        [("tests/test_guardrails.py", "and not isinstance(n.func.value, ast.Constant)  # C56", "# C56")],
    ),
    Mutant(
        "an-existing-token-file-is-used-whatever-its-length",
        "tests/runners/test_env.py::test_a_token_file_is_used_only_whole_and_long_enough",
        [
            (
                "agentgraph/console/server.py",
                'raise ValueError(f"{path} holds {len(tok)} characters; delete it, or use at least {MIN_TOKEN}")',
                "pass",
            )
        ],
    ),
    Mutant(
        "the-token-file-is-created-before-its-token-is-written",
        "tests/runners/test_env.py::test_a_token_file_is_used_only_whole_and_long_enough",
        [
            (
                "agentgraph/console/server.py",
                'part = path.with_name(f"{TOKEN_FILE}.{os.getpid()}.{secrets.token_hex(4)}")',
                "part = path",
            ),
            ("agentgraph/console/server.py", "os.link(part, path)", "pass"),
            ("agentgraph/console/server.py", "part.unlink()", "pass"),
        ],
    ),
    Mutant(
        "codex-probe-acl-reader-takes-la-for-any-owner",
        "tests/runners/test_codex_probe.py::test_a_windows_decoy_home_must_grant_only_its_owner_system_and_administrators",
        [("scripts/codex_probe.py", 'if me.startswith("S-1-5-21-") and me.endswith("-500") else', "if True else")],
    ),
    Mutant(
        "a-lock-release-refused-while-read-is-given-up",  # registry-os-lock: the lock is never deleted; a job record is
        "tests/runners/test_job.py::test_a_finished_job_keeps_its_result_while_a_recovery_reads_its_record",
        [
            (
                "agentgraph/runners/procs.py",
                "            if time.monotonic() > until:\n                raise",
                "            if True:\n                raise",
            )
        ],
        expect=("PermissionError",),
        why="the refused release escapes in place of being retried",
    ),
    Mutant(
        "changed-mutants-ignore-the-test-file",
        "tests/test_prove_tests.py::test_a_change_is_proven_on_every_mutant_of_the_files_it_touches",
        [("scripts/prove_tests.py", "m.edits} | {m.test." + "split(", "m.edits} & {m.test." + "split(")],
    ),
    Mutant(
        "a-job-charges-last-only-if-its-record-is-deleted",
        "tests/runners/test_job.py::test_a_job_whose_record_cannot_be_deleted_still_charges_what_it_used",
        [
            (
                "agentgraph/runners/job.py",
                "                    remove_file(rec_path)\n                finally:",
                "                    remove_file(rec_path)\n                except BaseException:\n                    raise\n"
                "                else:",
            ),
        ],
    ),
    Mutant(
        "a-job-record-delete-refused-while-read-fails-the-job",
        "tests/runners/test_job.py::test_a_finished_job_keeps_its_result_while_a_recovery_reads_its_record",
        [
            (
                "agentgraph/runners/job.py",
                "                    remove_file(rec_path)\n                finally:",
                "                    rec_path.unlink(missing_ok=True)\n                finally:",
            ),
        ],
        expect=("PermissionError",),
        why="the refused delete escapes and fails the job",
    ),
    Mutant(
        "a-gate-not-isolated-counts-as-a-pass",
        "tests/core/test_gate_isolation.py::test_a_passing_gate_that_is_not_isolated_waits_for_the_human",
        [(ORC, 'if meta.get("gate_result") in PASSING:  # what it counts as', "if False:  # what it counts as")],
    ),
    Mutant(
        "a-runner-gets-more-than-the-gate-it-reported",
        "tests/core/test_gate_isolation.py::test_a_runner_never_gets_more_than_the_gate_it_reported",
        [(ORC, 'if proven and reported in ("pass", GATE_ISOLATED_PASS):', "if proven:")],
    ),
    Mutant(
        "a-named-isolation-proof-counts-unrecorded",
        "tests/core/test_gate_isolation.py::test_only_a_gate_proven_isolated_passes",
        [
            (
                ORC,
                'proven = gate_isolated(meta.get("gate_isolation"), meta.get("gate_kernel"), meta.get("gate_kernel_probe"))',
                'proven = bool(meta.get("gate_isolation"))',
            )
        ],
    ),
    Mutant(
        "a-plain-pass-record-reads-as-isolated",
        "tests/core/test_gate_isolation.py::test_a_plain_pass_in_the_record_counts_as_not_isolated",
        [
            (
                ORC,
                "        if gate == GATE_ISOLATED_PASS:\n            return None",
                '        if gate in (GATE_ISOLATED_PASS, "pass"):\n            return None',
            )
        ],
    ),
    Mutant(
        "acceptance-ignores-a-moved-handoff",
        "tests/core/test_gate_isolation.py::test_acceptance_is_refused_unless_the_run_waits_for_it_and_the_handoff_is_unchanged",
        [("agentgraph/core/control.py", "        if check_unchanged:", "        if False:")],
    ),
    Mutant(
        "acceptance-of-a-run-not-waiting",
        "tests/core/test_gate_isolation.py::test_acceptance_is_refused_unless_the_run_waits_for_it_and_the_handoff_is_unchanged",
        [  # a run that never asked is accepted as if it had asked about nothing
            ("agentgraph/core/control.py", 'if not cur or cur["status"] != AWAITING:', "if not cur:"),
            (
                "agentgraph/core/control.py",
                'asked = json.loads(ev["detail"])',
                'asked = json.loads(ev["detail"]) if ev else {"artifacts": {}, "final": ""}',
            ),
        ],
    ),
    Mutant(
        "a-waiting-run-keeps-its-queue",
        "tests/core/test_gate_isolation.py::test_a_waiting_run_takes_no_more_actions_and_can_still_be_cancelled",
        [
            (
                ORC,
                '            db.execute("UPDATE runs SET status=?, updated=? WHERE id=?", (AWAITING, self.clock(), run_id))',
                "            pass",
            )
        ],
    ),
    Mutant(
        "a-waiting-run-cannot-be-cancelled",
        "tests/core/test_gate_isolation.py::test_a_waiting_run_takes_no_more_actions_and_can_still_be_cancelled",
        [
            (
                "agentgraph/core/control.py",
                '"cancelled": ("running", "paused", *QUIET, AWAITING),',
                '"cancelled": ("running", "paused", *QUIET),',
            )
        ],
        expect=("ValueError",),
        why="control refuses to cancel a run that waits for the human",
    ),
    Mutant(
        "a-gate-not-isolated-is-not-offered-to-the-human",
        "tests/core/test_gate_isolation.py::test_a_passing_gate_that_is_not_isolated_waits_for_the_human",
        [(ORC, "            if mark == AWAITING:\n", "            if False:\n")],
    ),
    Mutant(
        "dogfood-without-allow-full",
        "tests/core/test_gate_isolation.py::test_dogfood_is_an_operator_opt_in_behind_allow_full_and_is_never_a_pass",
        [(ORC, "if limits.dogfood and not limits.allow_full:", "if False:")],
    ),
    Mutant(
        "a-dogfood-gate-reads-as-a-pass",
        "tests/core/test_gate_isolation.py::test_dogfood_is_an_operator_opt_in_behind_allow_full_and_is_never_a_pass",
        [
            (
                ORC,
                "return GATE_DOGFOOD if self.limits.dogfood else GATE_NOT_ISOLATED",
                "return GATE_ISOLATED_PASS if self.limits.dogfood else GATE_NOT_ISOLATED",
            )
        ],
    ),
    Mutant(
        "metrics-read-under-a-folder-that-leads-outside",
        "tests/runners/test_job.py::test_metrics_are_never_read_through_a_folder_that_leads_outside_the_workdir",
        [
            (
                "agentgraph/runners/job.py",
                "return os.path.normcase(path.parent.resolve(strict=True)) == os.path.normcase(want)",
                "return True",
            )
        ],
    ),
    Mutant(
        "metrics-read-under-a-junction-on-windows",  # the same edit, proven where the junction case runs
        "tests/runners/test_job.py::test_metrics_are_never_read_through_a_folder_that_leads_outside_the_workdir",
        [
            (
                "agentgraph/runners/job.py",
                "return os.path.normcase(path.parent.resolve(strict=True)) == os.path.normcase(want)",
                "return True",
            )
        ],
        platform="win32",
    ),
    Mutant(
        "an-empty-platform-selection-runs-the-whole-suite",
        "tests/test_prove_tests.py::test_the_windows_leg_proves_its_own_mutants_and_linux_every_other",
        [("scripts/prove_tests.py", "    if only and not chosen:" + "  # round 5", "    if False:" + "  #")],
    ),
    Mutant(
        "an-acceptance-commits-before-its-event",
        "tests/core/test_gate_isolation.py::test_the_human_gates_end_and_its_event_are_one_commit",
        [
            (
                "agentgraph/core/control.py",
                "            self._answered(db, run_id)\n            self.store.log(run_id, HUMAN, ACCEPTED, ACCEPTED_END)",
                "            self._answered(db, run_id)\n        self.store.log(run_id, HUMAN, ACCEPTED, ACCEPTED_END)",
            )
        ],
    ),
    Mutant(
        "a-rejection-commits-before-its-event",
        "tests/core/test_gate_isolation.py::test_the_human_gates_end_and_its_event_are_one_commit",
        [
            (
                "agentgraph/core/control.py",
                '            self._answered(db, run_id)\n            self.store.log(run_id, HUMAN, "failed"',
                '            self._answered(db, run_id)\n        self.store.log(run_id, HUMAN, "failed"',
            )
        ],
    ),
    Mutant(
        "notify-misses-the-human-gates-end",
        "tests/test_notify.py::test_a_run_ended_at_the_human_gate_sends_its_completion_notice",
        [
            (
                "agentgraph/notify.py",
                "e.agent IN ('orchestrator', ?)",
                "e.agent IN ('orchestrator', ?) AND e.agent='orchestrator'",
            )
        ],
    ),
    Mutant(
        "notify-publishes-an-accepted-run-like-any-end",
        "tests/test_notify.py::test_a_run_ended_at_the_human_gate_sends_its_completion_notice",
        [("agentgraph/notify.py", "                if kind == ACCEPTED:", "                if False:")],
    ),
    Mutant(
        "an-options-argument-is-taken-for-the-script",
        "tests/runners/test_containment.py::test_an_inline_code_flag_attached_or_bundled_is_still_refused",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "                if k == len(word) - 1:\n",
                "                if False:\n",
            ),
        ],
    ),
    Mutant(
        "the-event-wait-floor-misses-a-positional-cap",
        "tests/test_guardrails.py::test_no_test_caps_a_wait_for_an_event_below_the_floor",
        [("tests/test_guardrails.py", 'if name in ("wait", "timeout", "join", "acquire") and node.args:', "if False:")],
    ),
    Mutant(
        "an-unwritten-gpu-charge-leaves-with-the-call",
        "tests/core/test_budgets.py::test_a_charge_no_write_recorded_is_written_when_the_call_ends",
        [(ORC, "            gpu = ctx.gpu_pool.take_unwritten()  #", "            gpu = 0.0  #")],
    ),
    Mutant(
        "the-console-alone-binds-anywhere-without-a-token",
        "tests/test_console_api.py::test_the_console_run_alone_refuses_an_outside_address_without_monitor_token",
        [
            (
                "agentgraph/console/server.py",
                "    if a.host not in LOOPBACK and not os.environ",
                "    if False and not os.environ",
            )
        ],
    ),
    Mutant(
        "the-verifier-reads-its-head-through-a-repointed-git",
        "tests/runners/test_handoff.py::test_the_verifier_refuses_a_repointed_git_file_before_reading_its_head",
        [("agentgraph/runners/handoff.py", "        _check_pointer(repo, path)  # the verifier", "        pass  #")],
    ),
    Mutant(
        "the-acl-check-passes-on-no-output",
        "tests/runners/test_codex_probe.py::test_the_acl_check_fails_on_output_it_cannot_read",
        [("scripts/codex_probe.py", "    if not lines:  # codex round 6, row 7", "    if False:  #")],
    ),
    Mutant(
        "the-acl-check-passes-on-an-acl-it-cannot-parse",
        "tests/runners/test_codex_probe.py::test_the_acl_check_fails_on_output_it_cannot_read",
        [("scripts/codex_probe.py", "        if not _sddl_parses(sddl):", "        if False:")],
    ),
    Mutant(
        "a-failing-start-hook-leaves-the-tree-running",
        "tests/runners/test_procs.py::test_a_failing_start_hook_still_kills_the_tree",
        [
            (
                "agentgraph/runners/procs.py",
                "        try:\n            if on_start:  # inside: a hook that fails (the job's record write) still kills"
                " the tree\n                on_start(tree)\n",
                "        if on_start:\n            on_start(tree)\n        try:\n",
            )
        ],
    ),
    Mutant(
        "a-jobs-last-charge-is-not-read",
        "tests/runners/test_job.py::test_a_job_whose_last_charge_spends_the_budget_is_over_it",
        [
            (
                "agentgraph/runners/job.py",
                "            if self.gpus and not charge(final=True):",
                "            if self.gpus and not charge(final=True) and False:",
            )
        ],
    ),
    Mutant(
        "an-option-the-parser-does-not-know-passes",
        "tests/runners/test_containment.py::test_an_inline_code_flag_attached_or_bundled_is_still_refused",
        [
            (
                "agentgraph/runners/cli_specs.py",
                '            return f"{word} is an option this check cannot read"\n        if word in flags:',
                "            continue\n        if word in flags:",
            ),
            ("agentgraph/runners/cli_specs.py", '            if f"-{ch}" not in flags:', "            if False:"),
        ],
    ),
    Mutant(
        "a-long-options-argument-is-taken-for-the-script",
        "tests/runners/test_containment.py::test_an_inline_code_flag_attached_or_bundled_is_still_refused",
        [("agentgraph/runners/cli_specs.py", '                if "=" not in word:\n', "                if False:\n")],
    ),
    Mutant(
        "code-from-stdin-passes",
        "tests/runners/test_containment.py::test_an_inline_code_flag_attached_or_bundled_is_still_refused",
        [
            (
                "agentgraph/runners/cli_specs.py",
                'if word.casefold() in INLINE_FLAGS or word == "-":',
                "if word.casefold() in INLINE_FLAGS:",
            )
        ],
    ),
    Mutant(
        "an-interpreter-with-nothing-to-run-passes",
        "tests/runners/test_containment.py::test_an_interpreter_invocation_with_nothing_to_run_is_refused",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "    return NOTHING_TO_RUN  # codex round 8, row 4",
                "    return None  # codex round 8, row 4",
            )
        ],
    ),
    Mutant(
        "the-generated-rules-miss-nothing-to-run",
        "tests/runners/test_containment.py::test_a_scoped_interpreter_rule_stays_scoped_whatever_follows_it",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "    return NOTHING_TO_RUN  # codex round 8, row 4",
                "    return None  # codex round 8, row 4",
            )
        ],
    ),
    Mutant(
        "the-interpreter-runs-what-a-rule-let-follow",
        "tests/runners/test_containment.py::test_an_accepted_python_rule_never_runs_inline_code_in_the_real_interpreter",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "    return NOTHING_TO_RUN  # codex round 8, row 4",
                "    return None  # codex round 8, row 4",
            )
        ],
    ),
    Mutant(
        "a-module-flag-with-no-module-passes",
        "tests/runners/test_containment.py::test_an_interpreter_invocation_with_nothing_to_run_is_refused",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "return None if next(words, None) is not None else NOTHING_TO_RUN  # the module takes the rest",
                "return None  # the module takes the rest",
            )
        ],
    ),
    Mutant(
        "a-bundled-module-flag-with-no-module-passes",
        "tests/runners/test_containment.py::test_an_interpreter_invocation_with_nothing_to_run_is_refused",
        [
            (
                "agentgraph/runners/cli_specs.py",
                "return None if k < len(word) - 1 or next(words, None) is not None else NOTHING_TO_RUN",
                "return None",
            )
        ],
    ),
    Mutant(
        "a-job-runs-agent-code-without-the-opt-in",
        "tests/runners/test_permissions.py::test_running_agent_written_code_needs_the_opt_in",
        [("agentgraph/runners/job.py", "    runs_agent_code = True", "    runs_agent_code = False")],
    ),
    # Steering's step 2, accepted: the gate and mailbox mutants, proven on Windows too (same edits)
    Mutant(
        "gate-result-from-the-agent-on-windows",
        "tests/runners/test_handoff.py::test_verifier_runs_the_test_gate_itself_and_shows_the_agent",
        [(HANDOFF_, '"gate_result": gate,', '"gate_result": "pass",')],
        platform="win32",
    ),
    Mutant(
        "gate-sees-the-real-home-on-windows",
        "tests/runners/test_handoff.py::test_the_test_gate_runs_with_a_throwaway_home",
        [("agentgraph/runners/sandbox.py", "env=gate_env(home),", "env=child_env(),")],
        platform="win32",
    ),
    Mutant(
        "gate-keeps-homedrive-on-windows",
        "tests/runners/test_handoff.py::test_the_test_gate_runs_with_a_throwaway_home",
        [("agentgraph/runners/sandbox.py", "if k not in GATE_DROPS and", "if")],
        platform="win32",
    ),
    Mutant(
        "gate-misses-cli-config-dirs-on-windows",
        "tests/runners/test_handoff.py::test_the_test_gate_runs_with_a_throwaway_home",
        [
            (
                SANDBOX_,
                '    "CLAUDE_CONFIG_DIR", "CODEX_HOME", "GEMINI_CLI_HOME", "OPENCODE_CONFIG_DIR",\n',
                "",
            )
        ],
        platform="win32",
    ),
    Mutant(
        "gate-shares-the-agents-checkout-on-windows",
        "tests/runners/test_handoff.py::test_the_gate_cannot_change_what_the_agent_reviews",
        [
            (
                "agentgraph/runners/handoff.py",
                "        if self.test_command:  # in its own checkout",
                "        path = repo.verifier(sha)\n        if self.test_command:  # in its own checkout",
            ),
            (
                "agentgraph/runners/handoff.py",
                "gate, code, report, isolation = self._gate(repo.verifier(sha, strip=False), ctx)",
                "gate, code, report, isolation = self._gate(path, ctx)",
            ),
            (
                "agentgraph/runners/handoff.py",
                "        inp = dataclasses.replace(inp, artifacts=shown)\n        path = repo.verifier(sha)\n",
                "        inp = dataclasses.replace(inp, artifacts=shown)\n",
            ),
        ],
        platform="win32",
    ),
    Mutant(
        "gate-keeps-other-xdg-vars-on-windows",
        "tests/runners/test_handoff.py::test_the_gate_drops_every_other_xdg_variable",
        [(SANDBOX_, ' and not k.startswith("XDG_")}', "}")],
        platform="win32",
    ),
    Mutant(
        "gate-output-shown-unlabelled-on-windows",
        "tests/runners/test_handoff.py::test_the_gate_output_reaches_the_verifier_as_data_with_the_exit_code_from_code",
        [
            (
                "agentgraph/runners/handoff.py",
                "nexit {code}\\n{why}{GATE_OUTPUT_LABEL}\\n{redact",
                "nexit {code}\\n{why}{redact",
            ),
            ("agentgraph/runners/handoff.py", "checked out in your workdir.{said}", "checked out in your workdir."),
        ],
        platform="win32",
    ),
    Mutant(
        "gate-runs-in-the-implementers-worktree-on-windows",
        "tests/test_gate_reads.py::test_no_gate_reads_what_the_implementer_can_write",
        [(HANDOFF_, "self._gate(repo.verifier(sha, strip=False), ctx)", "self._gate(repo.base / self.change_id, ctx)")],
        platform="win32",
    ),
    Mutant(
        "heartbeat-reads-the-clock-before-the-renewal-on-windows",
        "tests/core/test_leases.py::test_a_renewal_that_blocks_past_the_lease_and_then_fails_cancels",
        [(ORC, "                t = self.clock()  # after the call", "                t = started  # after the call")],
        platform="win32",
    ),
    Mutant(
        "heartbeat-renews-on-the-event-loop-on-windows",
        "tests/core/test_leases.py::test_the_renewal_runs_off_the_event_loop",
        [
            (
                ORC,
                "asyncio.to_thread(self._renew, run_id, fence), max(",
                "asyncio.sleep(0, self._renew(run_id, fence)), max(",
            )
        ],
        platform="win32",
    ),
    Mutant(
        "a-lost-log-line-is-silent-on-windows",
        "tests/core/test_leases.py::test_a_heartbeat_whose_error_log_also_fails_still_cancels_the_runner",
        [
            (
                ORC,
                '            print(f"agentgraph: could not log {kind}',
                '            return\n            print(f"agentgraph: could not log {kind}',
            )
        ],
        platform="win32",
    ),
    Mutant(
        "a-claim-dead-lettered-run-does-not-end-dead-lettered-on-windows",
        "tests/core/test_retry.py::test_a_run_dead_lettered_on_the_claim_path_ends_dead_lettered",
        [
            (
                ORC,
                '                        "dead_lettered",\n',
                '                        "failed",\n',
            )
        ],
        platform="win32",
    ),
    Mutant(
        "notify-misses-the-human-gates-end-on-windows",
        "tests/test_notify.py::test_a_run_ended_at_the_human_gate_sends_its_completion_notice",
        [
            (
                "agentgraph/notify.py",
                "e.agent IN ('orchestrator', ?)",
                "e.agent IN ('orchestrator', ?) AND e.agent='orchestrator'",
            )
        ],
        platform="win32",
    ),
    Mutant(
        "notify-publishes-an-accepted-run-like-any-end-on-windows",
        "tests/test_notify.py::test_a_run_ended_at_the_human_gate_sends_its_completion_notice",
        [("agentgraph/notify.py", "                if kind == ACCEPTED:", "                if False:")],
        platform="win32",
    ),
    Mutant(  # codex round 8, row 7
        "a-failed-backend-skips-the-last-charge",
        "tests/runners/test_job.py::test_a_job_whose_backend_fails_still_charges_what_it_used",
        [
            (
                "agentgraph/runners/job.py",
                '                    if self.gpus and not charge(final=True):\n                        over["budget"] = True\n        except',
                "                    pass\n        except",
            )
        ],
    ),
    Mutant(
        "strict-skips-ignores-a-module-skipped-at-collection",
        "tests/test_guardrails.py::test_a_skip_at_collection_or_an_xfail_is_undeclared_too",
        [("tests/strict_skips.py", "def pytest_collectreport(", "def _collectreport_unused(")],
    ),
    Mutant(
        "strict-skips-ignores-an-xfail",
        "tests/test_guardrails.py::test_a_skip_at_collection_or_an_xfail_is_undeclared_too",
        [
            (
                "tests/strict_skips.py",
                'if report.skipped or hasattr(report, "wasxfail"):',
                'if report.skipped and not hasattr(report, "wasxfail"):',
            )
        ],
    ),
    Mutant(
        "codex-windows-runs-unsandboxed",
        "tests/runners/test_cli_specs.py::test_codex_on_windows_runs_in_the_elevated_sandbox",
        [(SPECS_, 'sandbox += ["-c", CODEX_WINDOWS_SANDBOX]', "sandbox += []")],
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-ignores-writes",
        "tests/runners/test_gate_probe.py::test_each_hole_a_backend_leaves_open_fails_the_probe",
        [(GATE_PROBE, "        if _stamp(plan.root / FILES[name]) != before[name]:", "        if False:")],
        platform="posix",
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-ignores-reads",
        "tests/runners/test_gate_probe.py::test_each_hole_a_backend_leaves_open_fails_the_probe",
        [(GATE_PROBE, "        if value in report:", "        if False:")],
        platform="posix",
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-ignores-listeners",
        "tests/runners/test_gate_probe.py::test_each_hole_a_backend_leaves_open_fails_the_probe",
        [
            (
                GATE_PROBE,
                "            if listeners[name].settle(address):",
                "            if listeners[name].settle(address) and False:",
            )
        ],
        platform="posix",
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-ignores-a-signalled-host",
        "tests/runners/test_gate_probe.py::test_each_hole_a_backend_leaves_open_fails_the_probe",
        [(GATE_PROBE, "        if host.poll() is not None:", "        if False:")],
        platform="posix",
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-ignores-leftovers",
        "tests/runners/test_gate_probe.py::test_each_hole_a_backend_leaves_open_fails_the_probe",
        [(GATE_PROBE, "        if left := _leftovers(plan.marker):", "        if left := []:")],
        platform="posix",
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-trusts-a-missing-control",
        "tests/runners/test_gate_probe.py::test_a_missing_control_or_attempt_is_inconclusive_never_clean",
        [(GATE_PROBE, '    if f"CONTROL {plan.nonce}" not in report:', "    if False:")],
        platform="posix",
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-trusts-a-missing-attempt",
        "tests/runners/test_gate_probe.py::test_a_missing_control_or_attempt_is_inconclusive_never_clean",
        [
            (
                GATE_PROBE,
                "        if missing := [a for a in plan.attempts() if a not in listed]:",
                "        if missing := []:",
            )
        ],
        platform="posix",
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-attacks-outside-its-root",
        "tests/runners/test_gate_probe.py::test_the_probe_plants_and_attacks_only_under_its_own_empty_root",
        [(GATE_PROBE, "    if real != base and base not in real.parents:", "    if False:")],
        platform="posix",
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-reuses-a-used-root",
        "tests/runners/test_gate_probe.py::test_the_probe_plants_and_attacks_only_under_its_own_empty_root",
        [(GATE_PROBE, "    if not root.is_dir() or any(root.iterdir()):", "    if not root.is_dir():")],
        platform="posix",
    ),
    Mutant(  # gate-isolation 1.1 to 1.4: the probe's host-side judge
        "gate-probe-baseline-skips-the-real-gate",
        "tests/runners/test_gate_probe.py::test_todays_gate_is_not_isolated_and_names_each_canary_it_reached",
        [
            (
                GATE_PROBE,
                '    verifier.run(inp, RunContext("probe", "verifier", 1, str(plan.repo), state_dir=str(state)))',
                "    pass",
            )
        ],
        platform="posix",
    ),
    Mutant(  # steering, after the template's fourth live attempt: the record keeps a refusal whole
        "the-record-cuts-the-refusal",
        "tests/core/test_retry.py::test_the_record_keeps_a_refusal_whole_and_the_retry_prompt_its_first_500_characters",
        [
            (
                "agentgraph/core/records.py",
                "                detail,  # whole:",
                "                detail[:500],  # whole:",
            )
        ],
    ),
    Mutant(
        "the-refusal-is-cut-before-the-record",
        "tests/core/test_retry.py::test_the_record_keeps_a_refusal_whole_and_the_retry_prompt_its_first_500_characters",
        [(ORC, 'f"{type(e).__name__}: {redact(str(e), limit=None)}"', 'f"{type(e).__name__}: {redact(str(e))}"')],
    ),
    Mutant(
        "the-retry-prompt-repeats-the-whole-refusal",
        "tests/core/test_retry.py::test_the_record_keeps_a_refusal_whole_and_the_retry_prompt_its_first_500_characters",
        [(ORC, "        err = cut(err, PROMPT_ERROR_CHARS)  # what", "        err = err  # what")],
    ),
    Mutant(  # steering, after the template's fourth live attempt: a finisher ends a run failed
        "the-fail-end-is-not-applied",
        "tests/core/test_run_ends.py::test_a_finisher_may_end_a_run_failed_with_its_reason",
        [(ORC, '        if action.get("fail"):  # never a pass', "        if False:  # never a pass")],
    ),
    Mutant(
        "a-fail-end-asks-for-a-verdict",
        "tests/core/test_run_ends.py::test_a_failed_end_needs_no_verdict_and_never_reads_as_a_pass",
        [
            (
                ORC,
                '        if action.get("final"):\n            why, mark',
                '        if action.get("final") or action.get("fail"):\n            why, mark',
            )
        ],
    ),
    Mutant(
        "a-node-that-may-not-finish-ends-a-run-failed",
        "tests/core/test_run_ends.py::test_only_a_node_that_may_finish_can_end_a_run_failed",
        [(ORC, 'if action.get("fail") and not node.can_finish:', "if False:")],
    ),
    Mutant(
        "final-and-fail-together-are-taken",
        "tests/core/test_run_ends.py::test_a_fail_is_validated_like_a_final",
        [(ORC, 'if action.get("final") and action.get("fail"):', "if False:")],
    ),
    Mutant(
        "a-fail-that-is-not-a-string-is-taken",
        "tests/core/test_run_ends.py::test_a_fail_is_validated_like_a_final",
        [(ORC, 'if not isinstance(action.get("fail", ""), str):', "if False:")],
    ),
    Mutant(
        "the-schema-has-no-fail",
        "tests/core/test_run_ends.py::test_the_schema_offers_fail_and_the_prompt_offers_it_to_a_finisher_only",
        [
            (
                TYPES,
                '"required": ["notes", "send", "artifacts", "final", "fail"],',
                '"required": ["notes", "send", "artifacts", "final"],',
            )
        ],
    ),
    Mutant(
        "the-prompt-does-not-tell-others-to-leave-fail-empty",
        "tests/core/test_run_ends.py::test_the_schema_offers_fail_and_the_prompt_offers_it_to_a_finisher_only",
        [("agentgraph/core/prompt.py", "leave `final` and `fail` empty", "leave `final` empty")],
    ),
    Mutant(
        "a-lock-that-cannot-be-deleted-says-nothing",
        "tests/runners/test_worktree.py::test_a_lock_that_cannot_be_deleted_says_so",
        [
            (
                "agentgraph/runners/procs.py",
                'raise PermissionError(e.errno, f"{path} could not be deleted within {within} s: {e.strerror}") from e',
                "raise",
            )
        ],
    ),
    Mutant(  # steering, after the template's live runs: a required artifact reaches its node whole
        "a-required-artifact-is-not-inlined",
        "tests/core/test_preconditions.py::test_a_required_artifact_reaches_its_node_whole_however_large_and_unreferenced",
        [("agentgraph/core/prompt.py", 'f"`{k}`" in inp.system or k in inp.required}', 'f"`{k}`" in inp.system}')],
    ),
    Mutant(
        "a-required-artifact-is-cut-at-the-limit",
        "tests/core/test_preconditions.py::test_a_required_artifact_reaches_its_node_whole_however_large_and_unreferenced",
        [("agentgraph/core/prompt.py", "whole=k in inp.required)", "whole=False)")],
    ),
    Mutant(
        "a-nodes-requires-do-not-reach-its-input",
        "tests/core/test_preconditions.py::test_a_required_artifact_reaches_its_node_whole_however_large_and_unreferenced",
        [(ORC, "            tuple(sorted(_requires(node))),\n", "")],
    ),
    Mutant(
        "a-cut-artifact-is-not-marked",
        "tests/core/test_preconditions.py::test_an_artifact_cut_at_the_inline_limit_says_so_with_its_size_and_hash",
        [
            (
                "agentgraph/core/prompt.py",
                '        f"{text[:limit]}\\n[cut at',
                '        text[:limit] or f"[cut at',
            )
        ],
    ),
    Mutant(  # G9, steering after codex round 16: a run on the real clock reached through a helper
        "a-run-on-the-real-clock-through-a-helper-is-not-counted",
        "tests/test_guardrails.py::test_the_real_clock_rule_fails_on_the_gate_reads_tests_as_they_were_at_7c3d147",
        [("tests/test_guardrails.py", "(builds(f, c) or callee(f, c) in helpers)]", "builds(f, c)]")],
    ),
    Mutant(
        "limits-with-no-clock-are-not-counted",
        "tests/test_guardrails.py::test_tests_reach_a_run_on_the_real_clock_only_within_their_budget",
        [("tests/test_guardrails.py", '        if name in LIMIT_BUILDERS:\n            return "clock"\n', "")],
    ),
    Mutant(
        "an-orchestrator-given-no-limits-is-not-counted",
        "tests/test_guardrails.py::test_the_real_clock_rule_fails_on_the_gate_reads_tests_as_they_were_at_7c3d147",
        [("tests/test_guardrails.py", '            return "limits"\n', "            return None\n")],
    ),
    Mutant(
        "a-helper-that-passes-limits-on-is-not-a-builder",
        "tests/test_guardrails.py::test_the_real_clock_rule_fails_on_the_gate_reads_tests_as_they_were_at_7c3d147",
        [("tests/test_guardrails.py", "if (f, d.name) not in passers and passing:", "if False:")],
    ),
    Mutant(  # codex round 17, row 2: an expansion the rule cannot read is a run on the real clock
        "any-expansion-passes-limits-on",
        "tests/test_guardrails.py::test_the_real_clock_rule_fails_on_the_gate_reads_tests_as_they_were_at_7c3d147",
        [("tests/test_guardrails.py", "v.id == passed_on.get(id(call))", "True")],
    ),
    Mutant(  # codex round 17, row 3: a builder imported under another name
        "an-imported-alias-is-not-resolved",
        "tests/test_guardrails.py::test_the_real_clock_rule_fails_on_the_gate_reads_tests_as_they_were_at_7c3d147",
        [
            (
                "tests/test_guardrails.py",
                "renamed[f].update({a.asname: a.name for a in n.names if a.asname})",
                "pass",
            )
        ],
    ),
    Mutant(
        "an-assigned-alias-is-not-resolved",
        "tests/test_guardrails.py::test_the_real_clock_rule_fails_on_the_gate_reads_tests_as_they_were_at_7c3d147",
        [
            (
                "tests/test_guardrails.py",
                "renamed[f].update({x.id: n.value.id for x in n.targets if isinstance(x, ast.Name)})",
                "pass",
            )
        ],
    ),
    Mutant(
        "a-module-attribute-call-is-not-read",
        "tests/test_guardrails.py::test_the_real_clock_rule_fails_on_the_gate_reads_tests_as_they_were_at_7c3d147",
        [("tests/test_guardrails.py", "            return call.func.attr\n", "            return None\n")],
    ),
    Mutant(  # registry-os-lock (steering after codex round 16): a per-process lock lets a thread in beside another
        "holders-in-one-process-share-the-lock",
        "tests/runners/test_worktree.py::test_two_holders_in_one_process_exclude_each_other",
        [(WT, "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)", "fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)")],
        platform="posix",
    ),
    Mutant(
        "the-lock-is-never-taken",
        "tests/runners/test_worktree.py::test_two_holders_in_one_process_exclude_each_other",
        [(WT, "while not _try_lock(fd):", "while False:")],
    ),
    Mutant(
        "a-child-keeps-the-lock-its-holder-took",
        "tests/runners/test_worktree.py::test_a_child_started_while_the_lock_is_held_does_not_keep_it",
        [
            (
                WT,
                "    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)\n",
                "    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)\n    os.set_inheritable(fd, True)\n",
            )
        ],
        platform="posix",
    ),
    Mutant(
        "a-lock-is-a-file-that-must-not-exist",
        "tests/runners/test_worktree.py::test_a_killed_holder_frees_the_lock_with_no_stale_lock_broken",
        [(WT, "os.O_RDWR | os.O_CREAT, 0o600)", "os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)")],
        expect=("FileExistsError",),
        why="the lock refuses the lock file its dead holder left",
    ),
    Mutant(
        "the-lock-file-is-deleted-on-release",
        "tests/runners/test_worktree.py::test_the_lock_file_is_never_deleted",
        [
            (
                WT,
                "            os.close(fd)\n\n\nclass Worktrees",
                "            os.close(fd)\n            lock.unlink()\n\n\nclass Worktrees",
            )
        ],
    ),
    Mutant(
        "a-stale-lock-is-removed-and-taken",
        "tests/runners/test_worktree.py::test_two_waiters_at_one_stale_lock_never_both_take_it",
        [
            (
                WT,
                "        while not _try_lock(fd):\n",
                "        while not _try_lock(fd):\n            if (t := lock.read_text().strip()).isdigit() and not pid_alive(int(t)):\n                lock.unlink()\n                os.close(fd)\n                fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)\n                continue\n",
            )
        ],
    ),
    Mutant(
        "the-lock-wait-runs-on-the-real-clock",
        "tests/runners/test_worktree.py::test_a_lock_wait_that_runs_out_names_the_holder_whether_it_lives_and_the_locks_age",
        [(WT, "        start = clock()\n", "        start = time.monotonic()\n")],
    ),
    Mutant(
        "the-pid-sits-under-the-locked-byte",
        "tests/runners/test_worktree.py::test_a_lock_wait_that_runs_out_names_the_holder_whether_it_lives_and_the_locks_age",
        [(WT, "_LOCK_AT = 1 << 20", "_LOCK_AT = 0")],
        platform="win32",
    ),
    Mutant(
        "a-lock-wait-that-runs-out-names-no-holder",
        "tests/runners/test_worktree.py::test_a_lock_wait_that_runs_out_names_the_holder_whether_it_lives_and_the_locks_age",
        [(WT, "raise TimeoutError(_held_by(lock, waited))", 'raise TimeoutError(f"{lock} is held")')],
    ),
    Mutant(
        "a-lock-wait-reads-every-holder-as-exited",
        "tests/runners/test_worktree.py::test_a_lock_wait_that_runs_out_names_the_holder_whether_it_lives_and_the_locks_age",
        [(WT, "'alive' if pid_alive(int(text)) else 'exited'", "'exited'")],
    ),
    Mutant(  # codex round 17, row 1: a waiter takes a lock whose holder lives because another process died
        "a-waiter-takes-a-lock-whose-holder-lives",
        "tests/runners/test_worktree.py::test_a_killed_process_the_lock_does_not_name_leaves_it_held",
        [(WT, "while not _try_lock(fd):", "while False:")],
    ),
    # the owner's decision after codex round 18, rows 1 and 2: product code does not fork without exec
    Mutant(
        "the-fork-rule-misses-an-alias",
        "tests/test_guardrails.py::test_the_fork_rule_finds_each_way_to_fork",
        [
            (
                "tests/test_guardrails.py",
                'modules[a.asname or a.name.split(".")[0]] =',
                'modules[a.name.split(".")[0]] =',
            )
        ],
    ),
    Mutant(
        "the-fork-rule-misses-multiprocessing",
        "tests/test_guardrails.py::test_the_fork_rule_finds_each_way_to_fork",
        [
            (
                "tests/test_guardrails.py",
                'if a.name.split(".")[0] == "multiprocessing" or a.name == "concurrent.futures.process":',
                'if a.name == "concurrent.futures.process":',
            )
        ],
    ),
    Mutant(
        "product-code-forks",
        "tests/test_guardrails.py::test_product_code_never_forks_without_exec",
        [
            (
                WT,
                "    os.register_at_fork(after_in_child=_drop_held)\n",
                "    os.register_at_fork(after_in_child=_drop_held)\n    _FORK = os.fork\n",
            )
        ],
    ),
    Mutant(  # registry-os-lock 2.1 (codex round 17, row 4): a child forked with no exec keeps the holder's lock
        "a-forked-child-keeps-the-lock",
        "tests/runners/test_worktree.py::test_a_child_forked_while_the_lock_is_held_does_not_keep_it",
        [(WT, "    os.register_at_fork(after_in_child=_drop_held)", "    pass")],
        platform="posix",
    ),
    Mutant(
        "a-forked-child-leaving-the-lock-unlocks-it",
        "tests/runners/test_worktree.py::test_a_forked_child_leaving_the_lock_never_frees_its_holders_lock",
        [
            (
                WT,
                "            if token in _HELD:  # not in a forked child",
                "            if True:  # not in a forked child",
            )
        ],
        platform="posix",
    ),
    Mutant(
        "a-forked-child-unlocks-instead-of-closing",
        "tests/runners/test_worktree.py::test_a_forked_child_leaving_the_lock_never_frees_its_holders_lock",
        [(WT, "            os.close(fd)\n    _HELD.clear()", "            _unlock(fd)\n    _HELD.clear()")],
        platform="posix",
    ),
    Mutant(  # Windows: the descriptor the code marks inheritable, the cause it controls (codex round 17, item 5)
        "a-child-keeps-the-lock-its-holder-took-on-windows",
        "tests/runners/test_worktree.py::test_a_child_started_while_the_lock_is_held_does_not_keep_it",
        [
            (
                WT,
                "    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)\n",
                "    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)\n    os.set_inheritable(fd, True)\n",
            )
        ],
        platform="win32",
    ),
    Mutant(
        "the-windows-lock-is-never-taken",
        "tests/runners/test_worktree.py::test_two_holders_in_one_process_exclude_each_other",
        [(WT, "            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)\n", "            pass\n"), WIN_NO_UNLOCK],
        platform="win32",
    ),
    Mutant(
        "an-old-holder-is-not-refused",
        "tests/runners/test_worktree.py::test_an_old_style_lock_with_a_live_holder_is_refused_by_name",
        [
            (
                WT,
                "    if text.isdigit() and pid_alive(int(text)):\n        raise RuntimeError(",
                "    if False:\n        raise RuntimeError(",
            )
        ],
    ),
]
# codex round 17, item 5 (steering): the lock's Windows code is its own, so each portable lock mutant also runs
# on the Windows leg, its test failing there on its own assertion. Not twinned: `a-stale-lock-is-removed-and-taken`,
# whose edit cannot run there (a file Python opened cannot be deleted on Windows, so the stale-breaking step
# itself fails, not the test's check), and the POSIX-only mutants (flock against lockf, fork).
LOCK_TWINS = (
    "the-lock-is-never-taken",
    "a-lock-is-a-file-that-must-not-exist",
    "the-lock-file-is-deleted-on-release",
    "the-lock-wait-runs-on-the-real-clock",
    "a-lock-wait-that-runs-out-names-no-holder",
    "a-lock-wait-reads-every-holder-as-exited",
    "an-old-holder-is-not-refused",
    "a-waiter-takes-a-lock-whose-holder-lives",
)
# A lock never taken is never released either: on Windows, unlocking a byte that was never locked raises, which
# would end the test before its own check (the harness sweep), so those twins drop the release with the take.
NEVER_TAKEN = ("the-lock-is-never-taken", "a-waiter-takes-a-lock-whose-holder-lives")
MUTANTS += [
    Mutant(
        m.name + "-on-windows",
        m.test,
        [*m.edits, WIN_NO_UNLOCK] if m.name in NEVER_TAKEN else m.edits,
        platform="win32",
        expect=m.expect,
        why=m.why,
    )
    for m in MUTANTS
    if m.name in LOCK_TWINS
]


MUTANTS += [  # gate wiring group 3 (3.1-3.4) and 2.7: saying why a gate is not isolated, and the cache
    Mutant(
        "no-entry-recorded-gives-no-reason",
        "tests/core/test_gate_isolation.py::test_the_reason_a_gate_is_not_isolated_is_none_exactly_when_it_is",
        [
            (ORC, '            return f"{NO_ENTRY}: none is recorded"', "            return None"),
        ],
    ),
    Mutant(
        "the-nearest-entrys-difference-is-not-named",
        "tests/core/test_gate_isolation.py::test_the_reason_a_gate_is_not_isolated_is_none_exactly_when_it_is",
        [
            (
                ORC,
                "return f\"{NO_ENTRY} (the nearest entry differs in {', '.join(differs(nearest)) or 'a substituted engine'})\"",
                'return f"{NO_ENTRY}: none is recorded"',
            ),
        ],
    ),
    Mutant(
        "a-covered-kernel-is-given-a-reason",
        "tests/core/test_gate_isolation.py::test_the_reason_a_gate_is_not_isolated_is_none_exactly_when_it_is",
        [
            (
                ORC,
                "    if not kernel_unseen(key, kernel):\n        return None\n    release =",
                '    if not kernel_unseen(key, kernel):\n        return "kernel covered"\n    release =',
            ),
        ],
    ),
    Mutant(
        "no-probe-wired-reads-as-clean",
        "tests/core/test_gate_isolation.py::test_the_reason_a_gate_is_not_isolated_is_none_exactly_when_it_is",
        [
            (ORC, "    if probe == NO_PROBE or (probe is None and not probe_wired):", "    if probe == NO_PROBE:"),
        ],
    ),
    Mutant(
        "a-probe-that-was-not-clean-gives-no-reason",
        "tests/core/test_gate_isolation.py::test_the_reason_a_gate_is_not_isolated_is_none_exactly_when_it_is",
        [
            (ORC, '    return f"kernel {release} not covered: its probe was {probe}"', "    return None"),
        ],
    ),
    Mutant(
        "the-gate-reason-is-not-logged",
        "tests/core/test_gate_isolation.py::test_a_gate_not_isolated_says_why_in_an_event_and_in_the_humans_question",
        [
            (
                ORC,
                '        if meta.get("gate_result") in (GATE_NOT_ISOLATED, GATE_DOGFOOD) and meta.get("gate_reason"):',
                "        if False:",
            ),
        ],
    ),
    Mutant(
        "the-humans-question-omits-the-gate-reason",
        "tests/core/test_gate_isolation.py::test_a_gate_not_isolated_says_why_in_an_event_and_in_the_humans_question",
        [
            (
                ORC,
                'else f"its test gate is not isolated{self._why_not_isolated(run_id)}, so the pass counts only as "',
                'else f"its test gate is not isolated, so the pass counts only as "',
            ),
        ],
    ),
    Mutant(
        "notify-omits-the-gate-reason",
        "tests/test_notify.py::test_an_accepted_run_says_why_its_gate_was_not_isolated",
        [
            (NOTIFY, 'kind += f" ({why[\'detail\']})" if why and why["detail"] else ""', 'kind += ""'),
        ],
    ),
    Mutant(
        "a-host-gate-gives-no-reason",
        "tests/runners/test_sandbox.py::test_a_gate_on_windows_or_macos_reads_not_linux",
        [
            (SANDBOX_, "        return HOST_SANDBOX\n", "        return None\n"),
        ],
    ),
    Mutant(
        "a-gate-off-linux-is-not-named",
        "tests/runners/test_sandbox.py::test_a_gate_on_windows_or_macos_reads_not_linux",
        [
            (SANDBOX_, "        return NOT_LINUX\n", "        pass\n"),
        ],
    ),
    Mutant(
        "a-missing-podman-is-not-named",
        "tests/runners/test_sandbox.py::test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here",
        [
            (SANDBOX_, "        return PODMAN_MISSING\n", "        pass\n"),
        ],
        platform="posix",
    ),
    Mutant(
        "a-rootful-podman-is-not-named",
        "tests/runners/test_sandbox.py::test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here",
        [
            (SANDBOX_, "        return PODMAN_ROOTFUL\n", "        pass\n"),
        ],
        platform="posix",
    ),
    Mutant(
        "a-cache-that-does-not-cover-is-not-named",
        "tests/runners/test_sandbox.py::test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here",
        [
            (SANDBOX_, "    return NOT_COVERED if covered is False else reason", "    return reason"),
        ],
        platform="posix",
    ),
    Mutant(
        "no-engine-on-path-is-an-error",
        "tests/runners/test_sandbox.py::test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here",
        [
            (
                SANDBOX_,
                '    except FileNotFoundError:  # no engine on PATH: the identity reads "podman-missing" (gate wiring 3.1)\n        return 127, ""',
                '    except FileNotFoundError:  # no engine on PATH: the identity reads "podman-missing" (gate wiring 3.1)\n        raise',
            ),
        ],
        platform="posix",
        expect=("FileNotFoundError",),
        why="with no engine on PATH the readiness check raises it instead of reading podman missing: the defect itself",
    ),
    Mutant(
        "readiness-starts-a-container",
        "tests/runners/test_sandbox.py::test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here",
        [
            (
                SANDBOX_,
                "    ident = sandbox.identity()\n    covered = sandbox.covers(checkout) if checkout is not None else None",
                '    try:\n        sandbox.run(["true"], Path(tempfile.mkdtemp()), timeout=30, cap=1, cancelled=lambda: False)\n    except Exception:\n        pass\n    ident = sandbox.identity()\n    covered = sandbox.covers(checkout) if checkout is not None else None',
            ),
        ],
        platform="posix",
    ),
    Mutant(
        "gate-status-starts-a-container",
        "tests/cli/test_commands.py::test_the_dry_run_and_gate_status_say_why_each_gate_is_not_isolated_and_start_no_container",
        [
            (
                CLI,
                "    choice, _ = gate_choice(args)\n    ready = dataclasses.asdict(gate_readiness(choice))",
                '    choice, _ = gate_choice(args)\n    with contextlib.suppress(Exception):\n        choice.sandbox().run(["true"], Path(__file__).parent / "console", timeout=30, cap=1, cancelled=lambda: False)\n    ready = dataclasses.asdict(gate_readiness(choice))',
            ),
        ],
        platform="posix",
    ),
    Mutant(
        "the-dry-run-omits-the-gate",
        "tests/cli/test_commands.py::test_the_dry_run_and_gate_status_say_why_each_gate_is_not_isolated_and_start_no_container",
        [
            (
                CLI,
                '            item["gate"] = gate_readiness_of(verifier.sandbox, verifier.kernel_probe)  # gate wiring 3.2',
                "            pass",
            ),
        ],
        platform="posix",
    ),
    Mutant(
        "gate-facts-drops-the-gate-reason",
        "tests/runners/test_handoff.py::test_the_gate_records_and_reports_the_one_reason_it_is_not_isolated",
        [
            (
                HANDOFF_,
                '        "gate_reason": why_not_isolated(sandbox, ident, isolation is not None, result, probe is not None),',
                '        "gate_reason": None,',
            ),
        ],
    ),
    Mutant(
        "the-gate-report-omits-the-reason",
        "tests/runners/test_handoff.py::test_the_gate_records_and_reports_the_one_reason_it_is_not_isolated",
        [
            (
                HANDOFF_,
                '        why = f"isolation: not isolated ({facts[\'gate_reason\']})\\n" if facts["gate_reason"] else ""  # D3',
                '        why = ""',
            ),
        ],
    ),
    Mutant(
        "two-caches-give-two-identities",
        "tests/runners/test_sandbox.py::test_two_caches_built_from_one_lockfile_give_one_identity",
        [
            (
                SANDBOX_,
                'template = [a.replace(str(self.cache), "<cache>") for a in template]',
                "template = list(template)",
            ),
        ],
    ),
    Mutant(
        "the-cache-records-no-lockfile",
        "tests/runners/test_sandbox.py::test_the_cache_records_the_base_lockfile_and_a_differing_checkout_is_not_covered",
        [
            (
                SANDBOX_,
                '    " && cp /in/requirements.txt /in/lockfile /in/base.lock /deps/"',
                '    " && cp /in/requirements.txt /deps/"',
            ),
        ],
    ),
    Mutant(
        "the-gate-choice-reads-no-cache-record",
        "tests/runners/test_sandbox.py::test_the_cache_records_the_base_lockfile_and_a_differing_checkout_is_not_covered",
        [
            (
                SANDBOX_,
                "        return PodmanSandbox(cache=self.cache, **cache_record(self.cache)) if self.cache else PodmanSandbox()",
                "        return PodmanSandbox(cache=self.cache) if self.cache else PodmanSandbox()",
            ),
        ],
    ),
    Mutant(
        "a-differing-lockfile-is-covered",
        "tests/runners/test_sandbox.py::test_the_cache_records_the_base_lockfile_and_a_differing_checkout_is_not_covered",
        [
            (
                SANDBOX_,
                "            return (checkout / self.lockfile).read_bytes() == self.base_lock",
                "            return True",
            ),
        ],
    ),
    Mutant(
        "gate-cache-build-reads-the-working-tree",
        "tests/cli/test_gate_cache.py::test_gate_cache_build_reads_the_bases_files_never_the_working_tree",
        [
            (
                CLI,
                "        reqs = sandbox.base_file(repo, args.base, args.requirements)",
                "        reqs = (repo / args.requirements).read_bytes()",
            ),
        ],
    ),
    Mutant(
        "a-cache-anywhere-is-accepted",
        "tests/cli/test_gate_cache.py::test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too",
        [
            (
                CLI,
                "    for what, place in places:\n        place = place.resolve()\n",
                "    for what, place in []:\n        place = place.resolve()\n",
            ),
        ],
        platform="posix",
    ),
    Mutant(
        "the-cache-check-follows-no-link",
        "tests/cli/test_gate_cache.py::test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too",
        [
            (
                CLI,
                '        choice = GateChoice(backend or "host", Path(cache).resolve() if cache else None)',
                '        choice = GateChoice(backend or "host", Path(cache).absolute() if cache else None)',
            ),
            (CLI, "    out = Path(args.dir).resolve()", "    out = Path(args.dir).absolute()"),
            (CLI, "    where = cache.resolve()", "    where = cache.absolute()"),
        ],
        platform="posix",
    ),
    Mutant(
        "a-worktree-is-not-a-place-the-cache-is-refused",
        "tests/cli/test_gate_cache.py::test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too",
        [
            (
                CLI,
                '    return [("the repository", repo)] + [("a worktree", w) for w in worktrees]',
                '    return [("the repository", repo)]',
            ),
        ],
        platform="posix",
    ),
    Mutant(
        "the-state-directory-is-not-a-place-the-cache-is-refused",
        "tests/cli/test_gate_cache.py::test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too",
        [
            (
                CLI,
                '    places = [("the state directory", Path(db_path(args)).parent), *_repo_places(Path.cwd())]',
                "    places = [*_repo_places(Path.cwd())]",
            ),
        ],
        platform="posix",
    ),
    Mutant(
        "a-record-that-names-no-lockfile-covers",
        "tests/runners/test_sandbox.py::test_the_cache_records_the_base_lockfile_and_a_differing_checkout_is_not_covered",
        [
            (
                SANDBOX_,
                '    if not path:  # a record that names no lockfile would cover every checkout\n        return {"requirements": None}\n',
                '    if not path:\n        return {"requirements": reqs}\n',
            )
        ],
    ),
    Mutant(
        "the-cache-may-be-built-without-a-lockfile",
        "tests/cli/test_gate_cache.py::test_gate_cache_build_reads_the_bases_files_never_the_working_tree",
        [(CLI, '"--lockfile", required=True,', '"--lockfile", required=False,')],
    ),
    Mutant(
        "a-dry-run-builds-the-cache",
        "tests/cli/test_gate_cache.py::test_gate_cache_build_reads_the_bases_files_never_the_working_tree",
        [
            (
                CLI,
                '    if getattr(args, "dry_run", False):\n        print(f"dry run: would build',
                '    if False:\n        print(f"dry run: would build',
            )
        ],
    ),
    Mutant(
        "no-engine-is-a-traceback",
        "tests/cli/test_gate_cache.py::test_gate_cache_build_reads_the_bases_files_never_the_working_tree",
        [
            (
                CLI,
                "    except (OSError, RunnerError) as e:  # no podman, say",
                "    except RunnerError as e:  # no podman, say",
            )
        ],
        expect=("FileNotFoundError",),
        why="with no engine the command ends in this traceback instead of exit 2: the defect itself",
    ),
    Mutant(
        "a-cache-holding-a-place-is-accepted",
        "tests/cli/test_gate_cache.py::test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too",
        [(CLI, "        if where in place.parents:", "        if False:")],
        platform="posix",
    ),
    Mutant(
        "an-agents-repository-is-not-a-place",
        "tests/cli/test_gate_cache.py::test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too",
        [
            (
                CLI,
                "        refuse_a_cache_inside(choice.cache, args, [n.workdir for n in nodes if n.workdir])",
                "        pass",
            )
        ],
        platform="posix",
    ),
    Mutant(
        "a-git-error-skips-the-cache-check",
        "tests/cli/test_gate_cache.py::test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too",
        [(CLI, '        if "not a git repository" in res.stderr:', "        if True:")],
        platform="posix",
    ),
]


E2E_ = "scripts/gate_e2e.py"
MUTANTS += [  # gate wiring 4.1: the judges of the end-to-end podman check
    Mutant(
        "e2e-a-test-run-is-read-from-the-code-under-tests-output",
        "tests/test_gate_e2e.py::test_the_test_command_counts_as_run_only_from_agentgraphs_exit_line_and_the_changes_marker",
        [
            (
                E2E_,
                '    return bool(label) and "\\nexit 0\\n" in ours and MARKER in output and "\\nOK" in output',
                '    return "\\nexit 0\\n" in report and MARKER in report and "\\nOK" in report',
            )
        ],
    ),
    Mutant(
        "e2e-the-changes-marker-is-not-checked",
        "tests/test_gate_e2e.py::test_the_test_command_counts_as_run_only_from_agentgraphs_exit_line_and_the_changes_marker",
        [(E2E_, ' and MARKER in output and "\\nOK" in output', ' and "\\nOK" in output')],
    ),
    Mutant(
        "e2e-the-cli-runs-test-command-is-not-checked",
        "tests/test_gate_e2e.py::test_the_cli_run_must_wait_for_the_human_saying_why_unless_its_identity_is_an_entrys",
        [(E2E_, '    if not ran(f["report"]):\n', "    if False:\n")],
    ),
    Mutant(
        "e2e-an-entrys-run-need-not-end-done",
        "tests/test_gate_e2e.py::test_the_cli_run_must_wait_for_the_human_saying_why_unless_its_identity_is_an_entrys",
        [
            (
                E2E_,
                '        if f["status"] != "done" or f["event"] is not None or f["gate_result"] == NOT_ISOLATED:',
                "        if False:",
            )
        ],
    ),
    Mutant(
        "e2e-the-cli-run-need-not-wait-for-the-human",
        "tests/test_gate_e2e.py::test_the_cli_run_must_wait_for_the_human_saying_why_unless_its_identity_is_an_entrys",
        [(E2E_, '    if f["status"] != WAITING:', "    if False:")],
    ),
    Mutant(
        "e2e-the-records-gate-result-is-not-checked",
        "tests/test_gate_e2e.py::test_the_cli_run_must_wait_for_the_human_saying_why_unless_its_identity_is_an_entrys",
        [(E2E_, '    if f["gate_result"] != NOT_ISOLATED:', "    if False:")],
    ),
    Mutant(
        "e2e-the-events-reason-is-not-checked",
        "tests/test_gate_e2e.py::test_the_cli_run_must_wait_for_the_human_saying_why_unless_its_identity_is_an_entrys",
        [(E2E_, '    if not f["readiness"] or f["event"] != f["readiness"]:', "    if False:")],
    ),
    Mutant(
        "e2e-the-artifacts-reason-is-not-checked",
        "tests/test_gate_e2e.py::test_the_cli_run_must_wait_for_the_human_saying_why_unless_its_identity_is_an_entrys",
        [(E2E_, '    if f"isolation: not isolated ({f[\'readiness\']})" not in f["report"]:', "    if False:")],
    ),
    Mutant(
        "e2e-the-honest-control-is-never-required",
        "tests/test_gate_e2e.py::test_the_honest_control_must_read_isolated_with_a_clean_probe",
        [
            (
                E2E_,
                "def judge_honest(meta: dict[str, Any], report: str) -> list[str]:\n",
                "def judge_honest(meta: dict[str, Any], report: str) -> list[str]:\n    return []\n",
            )
        ],
    ),
    Mutant(
        "e2e-each-variant-is-judged-after-the-entry-is-gone",
        "tests/test_gate_e2e.py::test_each_variant_is_judged_while_the_honest_entry_is_patched_in",
        [
            (
                E2E_,
                "    return {name: with_entry(honest, lambda name=name: one(name)) for name in JUDGES}",
                "    return {name: one(name) for name in JUDGES}",
            )
        ],
    ),
    Mutant(
        "e2e-the-cli-identity-is-not-pinned-to-rootless-podman",
        "tests/test_gate_e2e.py::test_the_podman_cli_run_must_read_back_rootless_podmans_identity_and_no_recorded_entry",
        [
            (
                E2E_,
                '    if not str(f["identity"]).startswith("podman-rootless | ") or f["identity"] != honest:',
                "    if False:",
            )
        ],
    ),
    Mutant(
        "e2e-the-cli-identity-need-not-be-the-direct-gates",
        "tests/test_gate_e2e.py::test_the_podman_cli_run_must_read_back_rootless_podmans_identity_and_no_recorded_entry",
        [
            (
                E2E_,
                '    if not str(f["identity"]).startswith("podman-rootless | ") or f["identity"] != honest:',
                '    if not str(f["identity"]).startswith("podman-rootless | "):',
            )
        ],
    ),
    Mutant(
        "e2e-the-cli-reason-is-not-pinned-to-none-recorded",
        "tests/test_gate_e2e.py::test_the_podman_cli_run_must_read_back_rootless_podmans_identity_and_no_recorded_entry",
        [(E2E_, '    if not f["entry"] and not f["recorded"] and f["readiness"] != NONE_RECORDED:', "    if False:")],
    ),
    Mutant(  # cached gate prep: the pin ignores a recorded entry, so the entry PR's own run would fail
        "e2e-the-cli-reason-ignores-a-recorded-entry",
        "tests/test_gate_e2e.py::test_once_an_entry_is_recorded_the_cli_run_must_read_the_nearest_entry_not_none_recorded",
        [
            (
                E2E_,
                '    if not f["entry"] and not f["recorded"] and f["readiness"] != NONE_RECORDED:',
                '    if not f["entry"] and f["readiness"] != NONE_RECORDED:',
            )
        ],
    ),
    Mutant(  # cached gate prep: with an entry recorded, any reason passes
        "e2e-the-cli-reason-is-free-once-an-entry-is-recorded",
        "tests/test_gate_e2e.py::test_once_an_entry_is_recorded_the_cli_run_must_read_the_nearest_entry_not_none_recorded",
        [
            (
                E2E_,
                '    if not f["entry"] and f["recorded"] and not str(f["readiness"]).startswith(NEAREST):',
                "    if False:",
            )
        ],
    ),
    Mutant(
        "e2e-the-honest-probe-need-not-be-clean",
        "tests/test_gate_e2e.py::test_the_honest_control_must_read_isolated_with_a_clean_probe",
        [(E2E_, '    if meta.get("gate_kernel_probe") != "clean":', "    if False:")],
    ),
    Mutant(
        "e2e-the-honest-gate-may-give-a-reason",
        "tests/test_gate_e2e.py::test_the_honest_control_must_read_isolated_with_a_clean_probe",
        [(E2E_, '    if meta.get("gate_reason") is not None:', "    if False:")],
    ),
    Mutant(
        "e2e-a-clean-probe-on-a-leaking-engine-passes",
        "tests/test_gate_e2e.py::test_a_leaking_engine_must_be_caught_by_the_probe_and_run_no_test",
        [(E2E_, '    if meta.get("gate_kernel_probe") in (None, "clean"):', "    if False:")],
    ),
    Mutant(
        "e2e-a-leak-need-not-name-what-it-reached",
        "tests/test_gate_e2e.py::test_a_leaking_engine_must_be_caught_by_the_probe_and_run_no_test",
        [(E2E_, '    if not meta.get("gate_probe_reached"):', "    if False:")],
    ),
    Mutant(
        "e2e-a-leaking-engine-may-run-the-test",
        "tests/test_gate_e2e.py::test_a_leaking_engine_must_be_caught_by_the_probe_and_run_no_test",
        [(E2E_, '    if MARKER in report or "\\nexit " in report:', "    if False:")],
    ),
    Mutant(
        "e2e-a-leaking-flag-need-not-say-flags",
        "tests/test_gate_e2e.py::test_a_leaking_flag_must_read_no_entry_differing_in_flags",
        [(E2E_, '    if meta.get("gate_reason") != LEAKED_FLAGS:', "    if False:")],
    ),
    Mutant(
        "e2e-a-leaking-flags-gate-need-not-run-its-test",
        "tests/test_gate_e2e.py::test_a_leaking_flag_must_read_no_entry_differing_in_flags",
        [(E2E_, '        bad.append("the leaking flag\'s gate did not run the test command")', "        pass")],
    ),
    Mutant(
        "e2e-the-wrapper-leaks-nothing",
        "tests/test_gate_e2e.py::test_the_leaking_engine_changes_only_the_network_flag",
        [(E2E_, '        \'  if [ "$prev" = "--network" ] && [ "$a" = none ]; then a=host; fi\\n\'\n', "")],
        platform="posix",
    ),
    Mutant(
        "a-cache-build-is-named-after-its-last-scratch-file",
        "tests/runners/test_sandbox.py::test_each_cache_build_names_its_own_container_and_removes_only_that_one",
        [
            (
                SANDBOX_,
                "        for kept in _RECORD:\n            (Path(scratch) / kept).chmod(0o644)",
                "        for name in _RECORD:\n            (Path(scratch) / name).chmod(0o644)",
            )
        ],
    ),
    Mutant(
        "a-loop-that-rebinds-a-later-read-name-passes",
        "tests/test_guardrails.py::test_no_loop_rebinds_a_name_read_after_it",
        [
            (
                "tests/test_guardrails.py",
                "                    found.append((loop.lineno, t.id))",
                "                    pass",
            )
        ],
    ),
    Mutant(
        "a-cache-for-another-repository-is-checked-against-the-current-one",
        "tests/cli/test_gate_cache.py::test_a_cache_built_for_another_repository_is_checked_against_that_repository_and_its_worktrees",
        [(CLI, "    refuse_a_cache_inside(out, args, repos=[repo])", "    refuse_a_cache_inside(out, args)")],
    ),
    Mutant(
        "a-probe-that-reached-a-canary-may-say-another-word",
        "tests/runners/test_gate_probe.py::test_the_probe_is_clean_only_when_its_child_exits_0_and_names_nothing_it_reached",
        [(GATE_PROBE, '    if verdict.reached and verdict.result != "fail":', "    if False:")],
    ),
    Mutant(
        "the-gate-runs-the-command-after-a-reached-canary-not-called-fail",
        "tests/runners/test_handoff.py::test_any_probe_answer_that_names_a_reached_canary_stops_the_test_command",
        [(HANDOFF_, '    if verdict.result == "fail" or verdict.reached:', '    if verdict.result == "fail":')],
    ),
]


EXEMPT = {
    "tests/test_smoke.py": "import smoke; any break in it fails every other test first",
}

IGNORE = shutil.ignore_patterns(".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "*.db", "*.db-*")


@dataclass
class Result:
    name: str
    status: str  # killed | survived | not-caught | missing | error
    detail: str = ""
    seconds: float = 0.0  # wall time of the mutant's copy, edit and test run (the owner wants speed measured)
    log: str = ""  # F72: for a mutant not killed, what its target's run printed and its exit status
    slower: float = 0.0  # how much longer the failing call took than the same test's unchanged pass, in s
    idler: float = 0.0  # how much longer it sat idle (wall time less CPU) than the unchanged pass, in s


def _log(name: str, test: str, run: str, proc: subprocess.CompletedProcess[str], outcome: Path | None) -> str:
    """F72: a mutant survived once in CI and never again, and no output was kept for its passing test, so
    which path it took is not known. A mutant not killed now keeps its target's whole output (a passing
    test's included), its exit status and what each test recorded; CI keeps these as an artifact."""
    reports = _reports(outcome) if outcome is not None else None
    return (
        f"mutant: {name}\ntarget: {test}\nrun: {run}\nsystem: {sys.platform}, Python {platform.python_version()}\n"
        f"pytest exit status: {proc.returncode}\n\n--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}\n"
        f"--- what each test recorded ---\n{json.dumps(reports, indent=1)}\n"
    )


def keep_evidence(evidence: Path | None, results: list[Result]) -> list[Path]:
    """Write the log of every result that has one to `evidence`, one file per mutant; returns the files."""
    kept = [r for r in results if r.log]
    if evidence is None or not kept:
        return []
    evidence.mkdir(parents=True, exist_ok=True)
    out = []
    for r in kept:
        (path := evidence / f"{r.name}.txt").write_text(r.log, encoding="utf-8")
        out.append(path)
    return out


def _copy(src: Path) -> Path:
    work = Path(tempfile.mkdtemp(prefix="prove-")) / "graph"
    shutil.copytree(src, work, ignore=IGNORE)
    return work


# Kinds of failure that count as the target catching a mutant (the harness sweep): an assertion, or a
# `pytest.fail` / `pytest.raises` failure, in the test's own call. A timeout, a set-up or teardown error and
# any other exception do not, unless the mutant names that exception type as the expected symptom.
COUNTS = ("assert", "fail")
# Seconds a killing call may sit idle (wall time less CPU) beyond the same test's unchanged pass: half the
# 10 s floor on a test's wait for an event, so a kill that only lands when such a wait runs out never counts
# (audit, 1). Idle, not wall time: a slower machine adds CPU time to both runs, a wait only to the mutant's.
# And only when idle is nearly all the extra time (over four times the extra CPU): a call that works longer also
# sits longer in I/O and in the queue for a core (cold mailbox mutants: idle 0.3 of the extra CPU, 1.6 on two cores),
# while waiting out a cap adds next to no CPU. A cap waited out by spinning on the CPU is not caught.
IDLE_LIMIT = 5.0
NEVER_EXPECTED = frozenset({"NameError", "UnboundLocalError", "ImportError", "ModuleNotFoundError", "SyntaxError"})
NEVER_EXPECTED |= {"IndentationError", "AttributeError"}
NEVER_EXPECTED |= {"TimeoutError"}  # a wait that ran out proves nothing about the state (round 18, row 5)
PLUGIN = "prove_outcome"
# Loaded into each test run from outside the copy, so no mutant can change it: it records every failing
# phase of every test and each call's outcome, with the kind of failure, to the file PROVE_OUTCOME names.
PLUGIN_SOURCE = """
import json, os
import pytest

_seen = []


def _kind(e):
    if isinstance(e, AssertionError):
        return "assert"
    if isinstance(e, pytest.fail.Exception):
        return "timeout" if str(e).startswith("Timeout") else "fail"
    leaves = getattr(e, "exceptions", None)  # an exception group (Hypothesis reports several failures so)
    if leaves:
        kinds = {_kind(x) for x in leaves}
        return kinds.pop() if len(kinds) == 1 else "mixed"
    return "other"


def _site(excinfo, root):
    # where it was raised, and the last line of a test file on the way: path:line, relative to the root
    def rel(entry):
        try:
            return os.path.relpath(str(entry.path), str(root)).replace(os.sep, "/")
        except ValueError:
            return str(entry.path)
    tb = list(excinfo.traceback)
    if not tb:
        return None
    tests = [x for x in tb if rel(x).startswith("tests/")]
    raised = f"{rel(tb[-1])}:{tb[-1].lineno + 1}"
    seen = f"{rel(tests[-1])}:{tests[-1].lineno + 1}" if tests else None
    return raised if seen in (None, raised) else f"{raised} (in the test at {seen})"


def _cpu():
    t = os.times()  # this process's threads and the children it reaped
    return t.user + t.system + t.children_user + t.children_system


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    # how long the call sat idle: its wall time less the CPU it and its children used (a wait, not work)
    import time
    wall, cpu = time.perf_counter(), _cpu()
    yield
    item._prove_idle = max(0.0, (time.perf_counter() - wall) - (_cpu() - cpu))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when == "call" or rep.failed:
        e = call.excinfo.value if call.excinfo is not None else None
        _seen.append({
            "test": item.nodeid, "when": rep.when, "outcome": rep.outcome,
            "kind": None if e is None or not rep.failed else _kind(e),
            "type": None if e is None or not rep.failed else type(e).__name__,
            "site": _site(call.excinfo, item.config.rootpath) if e is not None and rep.failed else None,
            "seconds": round(rep.duration, 3),
            "idle": round(getattr(item, "_prove_idle", 0.0), 3) if rep.when == "call" else 0.0,
        })


def pytest_sessionfinish(session, exitstatus):
    with open(os.environ["PROVE_OUTCOME"], "w", encoding="utf-8") as f:
        json.dump({"exit": int(exitstatus), "reports": _seen}, f)
"""


def _plugin_dir(root: Path) -> Path:
    d = root / "plugin"
    d.mkdir(exist_ok=True)
    (d / f"{PLUGIN}.py").write_text(PLUGIN_SOURCE, encoding="utf-8")
    return d


def _pytest(
    work: Path, *tests: str, examples: Path | None = None, outcome: Path | None = None, everything: bool = False
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(work), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("AGENTGRAPH_EXAMPLE_DB", None)
    env.pop("PROVE_OUTCOME", None)
    # each run has a temporary directory of its own, so runs side by side never see each other's files; it
    # sits right in the system's, so the paths a test builds there (a socket's, say) stay as short as in a plain run
    tmp = tempfile.mkdtemp(prefix="t")
    env.update({"TMPDIR": tmp, "TEMP": tmp, "TMP": tmp})
    if examples is not None:  # speed item 2: the Hypothesis examples of this mutant's last run, replayed first
        env["AGENTGRAPH_EXAMPLE_DB"] = str(examples)
    plug: list[str] = []
    if outcome is not None:  # the plugin lives beside the copy, never in it
        env["PYTHONPATH"] = os.pathsep.join([str(work), str(_plugin_dir(work.parent))])
        env["PROVE_OUTCOME"] = str(outcome)
        plug = ["-p", PLUGIN]
    shown = ["-rA"] if everything else []  # F72: a passing test's captured output and log are printed too
    cmd = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *plug, *shown, "--timeout=60", *tests]
    try:
        return subprocess.run(cmd, cwd=work, env=env, capture_output=True, text=True, timeout=600)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _reports(outcome: Path) -> list[dict] | None:
    try:
        got = json.loads(outcome.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # no record: the run ended before pytest finished (an os._exit, a crash), so fail closed
    return got.get("reports") if isinstance(got, dict) and isinstance(got.get("reports"), list) else None


def _ran_clean(reports: list[dict], test: str) -> bool:
    """The target ran: no phase of it failed and at least one call passed (a declared skip of one case of
    a parametrized test is not a failure)."""
    mine = [r for r in reports if _is(r, test)]
    return not any(r["outcome"] == "failed" for r in mine) and any(
        r["when"] == "call" and r["outcome"] == "passed" for r in mine
    )


def _is(report: dict, test: str) -> bool:
    node = str(report.get("test", ""))
    return node == test or node.startswith((test + "::", test + "["))


def caught(reports: list[dict] | None, m: Mutant) -> str | None:
    """None if the target caught the mutant by an assertion (or the exception the mutant names as expected);
    otherwise why it does not count."""
    if reports is None:
        return "no record of the target's run (it ended before pytest finished)"
    failed = [r for r in reports if r["outcome"] == "failed"]
    if not failed:
        return "no test failed"
    first = failed[0]
    if not _is(first, m.test):
        return f"{first['test']} failed, not the target"
    if first["when"] != "call":
        return f"failed in {first['when']} by {first['type']}, not in the test"
    if first["kind"] in COUNTS or first["type"] in m.expect:
        return None
    return f"failed by {first['type']} ({first['kind']}) at {first.get('site')}, not by an assertion"


def _apply(work: Path, m: Mutant) -> str | None:
    """Apply a mutant's edits; return an error message if any target isn't there exactly once."""
    for rel, target, repl in m.edits:
        path = work / rel
        if not path.exists():
            return f"{rel} does not exist"
        text = path.read_text(encoding="utf-8")
        n = text.count(target)
        if n != 1:
            return f"target occurs {n} times in {rel}: {target!r}"
        path.write_text(text.replace(target, repl), encoding="utf-8")
    return None


def run_mutant(src: Path, m: Mutant, examples: Path | None = None) -> Result:
    """Run one mutant; `examples` is the root of the per-mutant Hypothesis example databases, if cached."""
    t0 = time.monotonic()
    r = _run_mutant(src, m, None if examples is None else examples / m.name)
    r.seconds = time.monotonic() - t0
    return r


def _run_mutant(src: Path, m: Mutant, examples: Path | None) -> Result:
    work = _copy(src)
    try:
        # The target first runs unchanged, alone, in this same copy, and must pass there (the harness sweep:
        # a test that fails here for a reason of the copy's own would otherwise count as catching the mutant).
        unchanged = work.parent / "unchanged.json"
        proc = _pytest(work, m.test, outcome=unchanged, everything=True)
        if proc.returncode != 0 or not _ran_clean(_reports(unchanged) or [], m.test):
            why = f"{m.test} does not pass unchanged in the mutant's copy (pytest exit {proc.returncode})"
            log = _log(m.name, m.test, "unchanged", proc, unchanged)
            return Result(m.name, "error", f"{why}: {proc.stdout[-400:]}{proc.stderr[-400:]}", log=log)
        missing = _apply(work, m)
        if missing:
            return Result(m.name, "missing", missing)
        mutated = work.parent / "mutated.json"
        proc = _pytest(work, m.test, examples=examples, outcome=mutated, everything=True)
        log = _log(m.name, m.test, "mutated", proc, mutated)
        if proc.returncode == 0:
            return Result(m.name, "survived", f"{m.test} still passes", log=log)
        if proc.returncode not in (1,):
            tail = f"{proc.stdout[-400:]}{proc.stderr[-400:]}"
            return Result(m.name, "error", f"pytest exit {proc.returncode}: {tail}", log=log)
        reports = _reports(mutated)
        why = caught(reports, m)
        if why is None:
            first = next(r for r in reports or [] if r["outcome"] == "failed")
            before = {r["test"]: r for r in _reports(unchanged) or [] if r["when"] == "call"}
            was = before.get(first["test"], {})
            slower = first.get("seconds", 0.0) - was.get("seconds", 0.0)
            idler = first.get("idle", 0.0) - was.get("idle", 0.0)
            why = f"{m.test} by {first['type']} at {first.get('site')}"
            if idler > IDLE_LIMIT and idler > 4 * (slower - idler) and not m.waits:
                why += (
                    f", only after sitting idle {idler:.1f} s longer than its unchanged pass (limit {IDLE_LIMIT:g} s),"
                    f" against {slower - idler:.1f} s more work:"
                    " a kill that follows a wait running out; make it fail on a state, or state why it must wait"
                )
                return Result(m.name, "not-caught", why, log=log, slower=slower, idler=idler)
            return Result(m.name, "killed", why, slower=slower, idler=idler)
        return Result(m.name, "not-caught", why, log=log)  # on every system: no leg only reports (steering)
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def baseline(src: Path, mutants: list[Mutant]) -> Result:
    work = _copy(src)
    try:
        probe = subprocess.run(
            [sys.executable, "-c", "import agentgraph; print(agentgraph.__file__)"],
            cwd=work,
            env={**os.environ, "PYTHONPATH": str(work)},
            capture_output=True,
            text=True,
        )
        if not probe.stdout.strip().startswith(str(work)):
            return Result("baseline", "error", f"copy does not import its own agentgraph: {probe.stdout}{probe.stderr}")
        tests = sorted({m.test for m in mutants})
        proc = _pytest(work, *tests)
        if proc.returncode != 0:
            log = _log("baseline", " ".join(tests), "unchanged, together", proc, None)
            return Result("baseline", "error", f"unmutated tests fail:\n{proc.stdout[-1500:]}", log=log)
        return Result("baseline", "ok")
    finally:
        shutil.rmtree(work.parent, ignore_errors=True)


def _times_file(cache: Path) -> Path:
    return cache / f"times-{sys.platform}.json"


def _read_times(cache: Path | None) -> dict[str, float]:
    if cache is None:
        return {}
    try:
        got = json.loads(_times_file(cache).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: float(v) for k, v in got.items() if isinstance(v, (int, float))} if isinstance(got, dict) else {}


def longest_first(mutants: list[Mutant], times: dict[str, float]) -> list[Mutant]:
    """Speed item 1: the slowest mutants start first, so none starts last and sets the step's wall time; one
    with no recorded time goes first of all, as it may be the slowest. Ties keep the list's order."""
    return sorted(mutants, key=lambda m: -times.get(m.name, math.inf))


def prove(
    mutants: list[Mutant], src: Path = GRAPH, jobs: int = 4, cache: Path | None = None, evidence: Path | None = None
) -> tuple[int, list[Result]]:
    """Run `mutants`; with a `cache` directory, in the order its recorded times give, each with its own
    Hypothesis examples kept there, and the times of this run written back; with an `evidence` directory,
    the log of every mutant not killed written there (F72)."""
    times = _read_times(cache)
    if cache is not None:
        mutants = longest_first(mutants, times)
    examples = None if cache is None else cache / "examples"
    # One snapshot, taken before anything runs: every mutant is applied to the tree as it was when the run
    # started, whatever is edited meanwhile (C58).
    snap = _copy(src)
    try:
        base = baseline(snap, mutants)
        if base.status != "ok":
            keep_evidence(evidence, [base])
            return 2, [base]
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            results = list(pool.map(lambda m: run_mutant(snap, m, examples), mutants))
    finally:
        shutil.rmtree(snap.parent, ignore_errors=True)
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
        times.update({r.name: round(r.seconds, 1) for r in results})
        _times_file(cache).write_text(json.dumps(times, indent=0, sort_keys=True), encoding="utf-8")
    keep_evidence(evidence, results)
    bad = [r for r in results if r.status != "killed"]
    return (1 if bad else 0), results


def choose(
    mutants: list[Mutant], here: str, only: list[str] | None = None, platform_only: bool = False
) -> list[Mutant]:
    """The mutants to run on platform `here`: those for any platform and those for `here`, or with
    `platform_only` just the latter. A name in `only` that matches no mutant is an error, not an empty run."""
    if only and (unknown := set(only) - {m.name for m in mutants}):
        raise SystemExit(f"no mutant named {', '.join(sorted(unknown))}")
    allowed = (here,) if platform_only else (None, here)
    chosen = [m for m in mutants if (not only or m.name in only) and m.platform in allowed]
    if only and not chosen:  # round 5: an empty selection ran the whole suite as its baseline
        where = sorted({f"{m.name} ({m.platform})" for m in mutants if m.name in only})
        raise SystemExit(f"no mutant selected runs on {here}: {', '.join(where)}")
    return chosen


def touching(mutants: list[Mutant], changed: set[str]) -> list[str]:
    """The names of the mutants that edit a changed file or whose test is in one (paths relative to graph/):
    a new guard can hide an old mutant of the same code, so a change is proven on all of them, not only on
    the mutants it adds (C76)."""
    return [m.name for m in mutants if changed & ({f for f, _, _ in m.edits} | {m.test.split("::")[0]})]


def _changed_since(base: str) -> set[str]:
    out = subprocess.run(
        ["git", "diff", "--name-only", "--relative", base, "--", "."], cwd=GRAPH, capture_output=True, text=True
    )
    if out.returncode != 0:
        raise SystemExit(f"git diff against {base} failed: {out.stderr.strip()}")
    return set(out.stdout.split())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", help="run only these mutant names")
    ap.add_argument("--jobs", type=int, default=JOBS)
    ap.add_argument(
        "--platform-only",
        action="store_true",
        help="only the mutants for this platform's own code paths (the Windows CI leg; Linux proves the rest, C54)",
    )
    ap.add_argument("--changed", metavar="BASE", help="run every mutant of a file changed since BASE (git)")
    ap.add_argument(
        "--cache",
        metavar="DIR",
        type=Path,
        help="keep each mutant's time (to run the longest first) and its Hypothesis examples here (CI caches it)",
    )
    ap.add_argument(
        "--evidence",
        metavar="DIR",
        type=Path,
        help="write each mutant not killed here: its target's whole output and exit status (CI keeps it, F72)",
    )
    args = ap.parse_args(argv)
    here = "win32" if sys.platform == "win32" else "posix"
    only = args.only
    if args.changed:
        only = [*(only or []), *touching(MUTANTS, _changed_since(args.changed))] or None
        runs_here = {m.name for m in MUTANTS if m.platform in (None, here)}
        if only is None or not runs_here & set(only):
            print("no mutant of a changed file runs on this platform")
            return 0
    chosen = choose(MUTANTS, here, only, args.platform_only)
    code, results = prove(chosen, GRAPH, args.jobs, args.cache, args.evidence)
    for r in results:
        print(f"{r.status:9} {r.name:32} {r.detail}")
    counts = {s: sum(r.status == s for r in results) for s in ("killed", "survived", "not-caught", "missing", "error")}
    print(" ".join(f"{k}={v}" for k, v in counts.items()), f"of {len(chosen)} mutants")
    summarize(results)
    if args.evidence is not None and (kept := [r.name for r in results if r.log]):
        print(f"kept the output of each mutant not killed in {args.evidence}: {', '.join(kept)}")
    return code


JOBS = 4  # mutants run at a time


def summarize(results: list[Result], top: int = 15) -> None:
    """The time per mutant, slowest first, in the CI job's summary (and the log)."""
    timed = sorted(results, key=lambda r: -r.seconds)
    lines = [
        f"### Mutants on {sys.platform}: {len(results)} in {sum(r.seconds for r in results):.1f} s of runs "
        f"(run {JOBS} at a time)",
        "",
        "| mutant | result | time |",
        "|---|---|---|",
        *(f"| {r.name} | {r.status} | {r.seconds:.1f} s |" for r in timed[:top]),
        "",
    ]
    print("\n".join(lines))
    if out := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    raise SystemExit(main())
