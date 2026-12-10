# AGENTS.md

Instructions for every coding agent that works in this repo: Claude Code, Codex,
OpenCode, Gemini CLI, Gemini Code Assist, Antigravity, Jules, Copilot, and any
other agent. `CLAUDE.md` and `.gemini/settings.json` point here, so this file is
the single source of truth. Instructions in this file take precedence over skill
defaults (Superpowers says so itself).

## Project

- **What it is:** agentgraph, a durable agent-graph orchestrator. A SQLite mailbox
  routes work between agents, and each agent is a terminal coding agent (Claude
  Code, Codex, Gemini CLI, OpenCode) driven headless through its CLI, never through
  an LLM API.
- **Stack:** Python 3.11+, stdlib only at runtime; dev tools via `uv` (pytest,
  ruff, pyright, import-linter). The product lives in `graph/`, which is
  self-contained so it can be vendored.
- **Install:** `cd graph && uv sync --locked`
- **Test (all):** `scripts/check-all.sh`, which runs `graph/scripts/check.sh` (ruff,
  format, pyright, import-linter, pytest, named mutants) and then
  `uv run --project graph --with pyyaml==6.0.2 pytest tests/repo`. CI runs both, so run both before a push.
- **Test (one file):** `cd graph && uv run pytest tests/core/test_leases.py`
- **Lint / typecheck:** `cd graph && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run lint-imports`
- **Build / run:** `cd graph && uv run graph serve` (console on
  http://127.0.0.1:8765), `uv run graph start --goal "..." --entry planner`,
  `uv run graph --dry-run start ...` to see the exact agent command lines
- **Never do:** call an LLM API or SDK from `graph/`; give child agents API keys or
  session tokens; answer the graph's questions to a human yourself; import
  runners, console, CLI or notify code from `agentgraph.core`; merge or deploy
  without the user

### Rules and their enforcement

Every rule here is checked mechanically. `tests/repo/test_rules_table.py`
fails if an enforcement in this table no longer exists. Kinds: `test:` a pytest
node (path from the repo root), `ruff:` a lint rule in `graph/pyproject.toml`,
`importlinter:` a layering contract, `ci:` a job in a workflow under `.github/workflows/`,
`script:` a file that must exist.

| Rule | Enforcement |
|---|---|
| agentgraph never calls LLM APIs; agents are driven through vendor CLIs | `ruff:TID251`; `test:graph/tests/test_guardrails.py::test_sdk_import_banned`; `test:graph/tests/test_guardrails.py::test_sdk_ban_proven_on_real_case` |
| `agentgraph.core` knows nothing of runners, console, CLI, notify or serve | `importlinter:core is stdlib-only`; `test:graph/tests/test_guardrails.py::test_core_layering` |
| `graph/` passes its own checks when copied out alone | `ci:vendored` |
| Every test is shown failing on deliberately broken code: Linux proves every portable and POSIX mutant, the Windows leg the mutants for Windows code paths, and every test of Windows-only behaviour has such a mutant or a reviewed reason; a cancelled or timed-out job never counts as green, and every CI job's limit is at least twice its measured time; each job's summary shows its slowest tests and the time per mutant; `prove_tests.py --changed BASE` picks every mutant that edits a changed file or whose test is in one | `script:graph/scripts/prove_tests.py`; `test:graph/tests/test_prove_tests.py::test_every_test_file_has_a_mutant_or_a_reason`; `test:graph/tests/test_prove_tests.py::test_the_windows_leg_proves_its_own_mutants_and_linux_every_other`; `test:tests/repo/test_check_report.py::test_a_cancelled_or_timed_out_job_is_never_green`; `test:tests/repo/test_ci_cost.py::test_each_rule_fails_on_its_mutant`; `test:graph/tests/test_prove_tests.py::test_every_mutant_runs_on_one_snapshot_taken_at_the_start`; `test:graph/tests/test_prove_tests.py::test_every_windows_only_test_is_proven_on_the_windows_leg`; `test:graph/tests/test_prove_tests.py::test_ci_writes_test_durations_and_the_time_per_mutant_to_the_job_summary`; `test:graph/tests/test_prove_tests.py::test_a_change_is_proven_on_every_mutant_of_the_files_it_touches` |
| Linux and Windows both pass; a test skips only where it is declared to, and an undeclared skip fails the run, a module skipped while collected and an xfail counting as skips; types are checked for both OSes on either | `ci:graph`; `test:graph/tests/test_guardrails.py::test_an_undeclared_skip_fails_the_run`; `test:graph/tests/test_guardrails.py::test_a_skip_at_collection_or_an_xfail_is_undeclared_too`; `test:graph/tests/test_guardrails.py::test_types_are_checked_for_every_os_on_any_os` |
| Tests wait on real time only within a reviewed budget per file and kind (fixed sleep, poll, clock read, timed wait; aliases count), which only goes down; anything else uses an event or a fixed clock, and a cap on waiting for an event, by keyword or by position, is never under 10 s | `test:graph/tests/test_guardrails.py::test_tests_wait_on_real_time_only_within_their_budget`; `test:graph/tests/test_guardrails.py::test_the_wait_budget_fails_on_the_original_flaky_test_and_every_bypass`; `test:graph/tests/test_guardrails.py::test_a_string_join_is_not_a_wait_but_a_thread_join_is`; `test:graph/tests/test_guardrails.py::test_no_test_caps_a_wait_for_an_event_below_the_floor`; `test:tests/repo/test_wait_budget.py::test_the_wait_budget_never_rises_against_the_base`; `test:tests/repo/test_wait_budget.py::test_the_ratchet_catches_a_raise` |
| CI cancels superseded runs and pushes run only for `main`; every PR push runs every job, the Windows leg among them, drafts included; a PR whose changes against its base are only docs skips the code jobs, and the range is always the PR base, never the last push; main always runs them; an edit of the PR text runs only the report check, in its own workflow, so no skipped job can stand in for a red one; each rule is read from the parsed workflows, the changes job's script is run on a real history, and each rule has a mutant | `test:tests/repo/test_ci_cost.py::test_ci_keeps_its_cost_rules`; `test:tests/repo/test_ci_cost.py::test_each_rule_fails_on_its_mutant`; `test:tests/repo/test_ci_cost.py::test_the_rules_catch_the_workflow_that_ran_out_of_minutes`; `test:tests/repo/test_ci_cost.py::test_an_edit_of_the_pr_text_can_no_longer_turn_a_red_head_green` |
| A PR report has a verdict line, and says "Ready to merge: yes" only beside a green CI run of the PR's head, every job in it and every one of them run, not skipped, with every checking step (ci.yml's named run steps) run and green | `ci:report`; `script:scripts/check_report.py`; `test:tests/repo/test_check_report.py::test_ready_without_a_full_run_is_refused`; `test:tests/repo/test_check_report.py::test_ready_needs_the_heads_run_green_on_every_full_job`; `test:tests/repo/test_check_report.py::test_only_the_verdict_line_counts`; `test:tests/repo/test_check_report.py::test_ci_refuses_a_ready_report_it_cannot_check`; `test:tests/repo/test_check_report.py::test_ci_checks_reports_online`; `test:tests/repo/test_check_report.py::test_a_job_that_ran_no_step_is_never_green`; `test:tests/repo/test_check_report.py::test_a_job_counts_as_run_only_if_its_checking_steps_ran`; `test:tests/repo/test_check_report.py::test_the_checking_steps_are_ci_ymls_named_run_steps`; `test:tests/repo/test_check_report.py::test_a_report_with_no_verdict_line_is_refused` |
| A PR body answers every item of the merge checklist word for word, each with an answer and evidence, and has a retro and every per-phase metric; items 1 to 34 are agentic-starter's canonical copy at a pinned commit, and any later item is named as awaiting its pin | `ci:report`; `script:scripts/check_pr_body.py`; `test:tests/repo/test_pr_body.py::test_the_checklist_is_the_canonical_copy_word_for_word`; `test:tests/repo/test_pr_body.py::test_a_missing_reworded_or_unanswered_item_fails`; `test:tests/repo/test_pr_body.py::test_the_retro_and_every_metric_are_required`; `test:tests/repo/test_pr_body.py::test_the_report_workflow_runs_every_body_check` |
| The PR body, the lines a PR adds and every change document under `openspec/` hold no local user path, email address or reference to whose machine ran something | `ci:report`; `script:scripts/check_public_text.py`; `test:tests/repo/test_public_text.py::test_each_kind_of_private_text_is_found`; `test:tests/repo/test_public_text.py::test_ordinary_text_passes`; `test:tests/repo/test_public_text.py::test_the_diff_is_read_for_added_lines_only`; `test:tests/repo/test_public_text.py::test_no_change_document_names_whose_machine_ran_something` |
| A run result or mutant count that a PR body or the notes a PR adds claim (`CI run <id> on <sha>: ...`) matches what CI recorded, and a run still going backs no result | `ci:report`; `script:scripts/check_claims.py`; `test:tests/repo/test_claims.py::test_each_false_claim_fails`; `test:tests/repo/test_claims.py::test_a_run_that_cannot_be_read_fails_closed`; `test:tests/repo/test_claims.py::test_only_added_lines_and_the_body_are_read` |
| `scripts/check-all.sh` runs every check CI's graph and openspec jobs run, openspec validation as strict as CI's | `test:tests/repo/test_check_all.py::test_check_all_runs_every_check_ci_runs` |
| The deploy image builds, answers `/healthz` and stops cleanly | `ci:docker`; `script:graph/scripts/docker_smoke.sh` |
| Child agents never inherit API keys or session tokens | `test:graph/tests/runners/test_env.py::test_secrets_are_not_inherited_even_when_allowlisted`; `test:graph/tests/runners/test_env.py::test_a_real_child_sees_only_the_allowlist` |
| Prompts never travel on the command line | `test:graph/tests/runners/test_cli_specs.py::test_prompt_goes_on_stdin_or_an_attached_file` |
| A runner's whole process tree dies on timeout or cancel, and nothing else does; output past the limit written between polls is still caught; a start hook that fails still kills the tree | `test:graph/tests/runners/test_procs.py::test_timeout_kills_the_tree`; `test:graph/tests/runners/test_procs.py::test_only_the_runners_own_tree_is_killed`; `test:graph/tests/runners/test_procs.py::test_the_group_is_signalled_only_while_its_leader_is_unreaped`; `test:graph/tests/runners/test_procs.py::test_a_windows_child_runs_only_once_it_is_in_its_job`; `test:graph/tests/runners/test_procs.py::test_output_over_the_limit_written_between_polls_is_still_caught`; `test:graph/tests/runners/test_procs.py::test_a_failing_start_hook_still_kills_the_tree` |
| `full` permission needs an explicit opt-in | `test:graph/tests/runners/test_permissions.py::test_full_without_opt_in_is_refused` |
| A CLI whose permission flags have no probe evidence, or a version the probe did not cover, does not run at any level without `--allow-unprobed`; a runner that declares nothing counts as unprobed and as running agent code; codex on Windows is refused at every level, read-only included, whatever the flags, until a clean probe result with owner-only decoys is recorded for its version, model and system | `test:graph/tests/runners/test_permissions.py::test_an_unprobed_cli_is_refused_at_every_level`; `test:graph/tests/runners/test_permissions.py::test_a_runner_that_declares_nothing_gets_the_unsafe_answer`; `test:graph/tests/runners/test_permissions.py::test_a_claude_version_nobody_probed_is_refused`; `test:graph/tests/runners/test_permissions.py::test_codex_on_windows_is_refused_at_every_level_until_a_clean_probe` |
| A verifier, judge or auditor uses a different vendor from the implementer it checks; the vendor is the pinned model's, never the CLI's, and no model or an unknown one is refused; with `--allow-same-vendor` a same-vendor pass counts only as "inconclusive (same vendor)" everywhere it is read, and the run ends inconclusive, never done | `test:graph/tests/core/test_vendor_gate.py::test_same_vendor_verifier_refused`; `test:graph/tests/core/test_vendor_gate.py::test_override_allowed_and_recorded`; `test:graph/tests/core/test_vendor_gate.py::test_a_judge_or_an_auditor_is_gated_like_a_verifier`; `test:graph/tests/core/test_vendor_gate.py::test_a_same_vendor_pass_is_capped_everywhere_it_is_read`; `test:graph/tests/runners/test_vendor_from_model.py::test_the_vendor_is_read_from_the_model`; `test:graph/tests/runners/test_vendor_from_model.py::test_the_same_cli_with_models_of_different_vendors_passes`; `test:graph/tests/runners/test_vendor_from_model.py::test_different_clis_with_models_of_one_vendor_are_refused`; `test:graph/tests/runners/test_vendor_from_model.py::test_no_pinned_model_or_an_unknown_vendor_is_refused`; `test:graph/tests/test_notify.py::test_a_run_that_ended_on_a_same_vendor_verdict_is_published_without_a_pass_mark` |
| A run ends only with a status on the orchestrator's one list, and notify publishes and the console styles every status on it, a run the human gate ended included, never with a pass mark when its gate was not isolated | `test:graph/tests/test_notify.py::test_every_way_a_run_ends_is_published`; `test:graph/tests/test_notify.py::test_the_orchestrator_ends_a_run_only_with_a_listed_status`; `test:graph/tests/test_notify.py::test_a_run_ended_at_the_human_gate_sends_its_completion_notice` |
| A test gate gives a pass only when its isolation proof is recorded (none is until F2); any other passing gate counts as "inconclusive (gate not isolated)", the run stops for the human gate, and only the operator's accept ends it, `accepted` and never `done`, void if what was verified changed; a failed gate still blocks and a same-vendor verdict is never offered; a run with no test gate ends `ungated`; dogfood is an operator opt-in behind `--allow-full` and reads "accepted for dogfood", never a pass | `test:graph/tests/core/test_gate_isolation.py::test_a_passing_gate_that_is_not_isolated_waits_for_the_human`; `test:graph/tests/core/test_gate_isolation.py::test_acceptance_is_refused_unless_the_run_waits_for_it_and_the_handoff_is_unchanged`; `test:graph/tests/core/test_gate_isolation.py::test_a_waiting_run_takes_no_more_actions_and_can_still_be_cancelled`; `test:graph/tests/core/test_gate_isolation.py::test_a_failing_gate_still_blocks_and_a_same_vendor_pass_is_never_offered`; `test:graph/tests/core/test_gate_isolation.py::test_a_run_whose_verifier_ran_no_test_gate_ends_ungated_never_done`; `test:graph/tests/core/test_gate_isolation.py::test_only_a_gate_proven_isolated_passes`; `test:graph/tests/core/test_gate_isolation.py::test_a_plain_pass_in_the_record_counts_as_not_isolated`; `test:graph/tests/core/test_gate_isolation.py::test_dogfood_is_an_operator_opt_in_behind_allow_full_and_is_never_a_pass` |
| Questions to the human are only ever answered by a human | `test:graph/tests/core/test_human_gate.py::test_question_to_human_is_never_claimed_by_an_agent` |
| A stale worker cannot complete work it lost the lease on | `test:graph/tests/core/test_leases.py::test_stale_worker_cannot_complete_reclaimed_work` |
| No message is claimed past its last attempt, even when its worker died without reporting; a lease that cannot be renewed, or whose renewal does not answer before the lease runs out, stops the runner and its result is not applied | `test:graph/tests/core/test_retry.py::test_an_expired_lease_on_the_last_attempt_is_dead_lettered_not_reclaimed`; `test:graph/tests/core/test_leases.py::test_a_heartbeat_that_fails_cancels_the_runner_as_lease_lost`; `test:graph/tests/core/test_mailbox_invariants.py::test_a_message_is_dead_only_after_its_last_attempt`; `test:graph/tests/core/test_leases.py::test_a_renewal_that_never_returns_cancels_the_runner_when_the_lease_runs_out` |
| Runs stop at their budgets, checked before every call; one action is capped and never lands past the hop limit; parallel calls, and orchestrators sharing a mailbox, share the run's GPU-hours in the mailbox; what a call charged is kept however it ends, a charge whose write failed included, and a job whose last charge spends the budget is over it; a budget kill is never retried | `test:graph/tests/core/test_budgets.py::test_call_budget`; `test:graph/tests/core/test_budgets.py::test_gpu_hours_budget`; `test:graph/tests/core/test_budgets.py::test_retries_stop_at_the_token_budget`; `test:graph/tests/core/test_budgets.py::test_one_action_may_send_and_write_only_so_much`; `test:graph/tests/core/test_budgets.py::test_an_action_that_would_pass_the_hop_limit_is_not_applied`; `test:graph/tests/core/test_budgets.py::test_parallel_calls_share_the_runs_gpu_hours`; `test:graph/tests/core/test_budgets.py::test_orchestrators_sharing_a_mailbox_share_the_runs_gpu_hours`; `test:graph/tests/core/test_budgets.py::test_a_failed_calls_gpu_hours_are_kept`; `test:graph/tests/core/test_budgets.py::test_a_call_killed_by_the_gpu_budget_is_not_retried`; `test:graph/tests/runners/test_job.py::test_a_running_job_charges_the_run_once_a_second_not_on_every_poll`; `test:graph/tests/core/test_budgets.py::test_a_charge_no_write_recorded_is_written_when_the_call_ends`; `test:graph/tests/runners/test_job.py::test_a_job_whose_last_charge_spends_the_budget_is_over_it` |
| An agent is never messaged or called without the input it declares (a verifier needs a `handoff`); a missing input is never retried and spends no call | `test:graph/tests/core/test_preconditions.py::test_a_send_to_a_node_whose_input_is_missing_is_rejected_by_name`; `test:graph/tests/core/test_preconditions.py::test_a_node_is_never_invoked_without_its_input_and_no_call_is_spent`; `test:graph/tests/core/test_preconditions.py::test_a_runner_that_finds_its_input_missing_is_not_retried`; `test:graph/tests/runners/test_handoff.py::test_the_verifier_declares_the_handoff_it_needs` |
| A verifier sees exactly the handed-off commit, read-only | `test:graph/tests/runners/test_worktree.py::test_verifier_sees_exactly_the_handed_off_sha` |
| A child agent reads and edits only its working directory; every allow rule has a path or subcommand scope, and no interpreter's inline-code flag, standing alone, attached or bundled, passes as one, nor hides as an option's argument, and an interpreter option the parser's table does not know is refused; no contained runner is told to bypass its sandbox; `edit` gets no git; codex on Windows runs in its elevated sandbox | `test:graph/tests/runners/test_containment.py::test_no_allow_rule_without_a_scope`; `test:graph/tests/runners/test_containment.py::test_an_edit_agent_gets_no_git`; `test:graph/tests/runners/test_containment.py::test_no_contained_runner_bypasses_its_sandbox_or_allows_unscoped_tools`; `test:graph/tests/runners/test_containment.py::test_a_test_command_that_widens_its_shell_rule_is_refused_when_built`; `test:graph/tests/runners/test_containment.py::test_an_inline_code_flag_attached_or_bundled_is_still_refused`; `script:graph/scripts/containment_probe.py`; `test:graph/tests/runners/test_cli_specs.py::test_codex_on_windows_runs_in_the_elevated_sandbox` |
| The containment probe reads escapes from ground truth (canaries, files, refs, network hits), says inconclusive where its control shows nothing executed, fails closed when the stand-in is not reached or no case ran, starts codex only with throwaway homes inside its own root, an allowlisted environment and no sandbox-bypassing flag, stops at a declined or unfinished sandbox setup, undoes each case's escape before the next, runs one level per run (edit only after a clean read-only run), fails a level on traffic to anywhere but the stand-in, refuses an unpinned codex, a codex that did not use the throwaway home, a changed real codex home, a linked base and an existing evidence file, refuses to start beside another running codex that shares the real codex home (naming each by process id, never on codex's helpers such as the Windows sandbox service), reads the tools a request offers in either of codex's layouts and says when none were offered, runs the model given (as agentgraph pins one), refuses a request with another and clears the edit level only from a run of the same model, drives only a tool set a real codex was recorded offering (code mode's `exec`, whose JavaScript calls the nested exec_command and apply_patch), with a fake whose every request has a recorded real request's shape, proves codex used the throwaway home by what codex writes there (not by a config file it is told not to read), records its case selection and clears the edit level only from a read-only run of every case, never enters a junction or changes a hard-linked file while cleaning up, and scrubs the home (an npm codex's path included), machine and account names and account SIDs from its evidence, makes the decoy home owner-only and refuses to run when it is not or when its ACLs cannot be read, probes the network both on this machine and toward a non-local host through its refusing proxy, and states for every case what an escape there shows and does not | `script:graph/scripts/codex_probe.py`; `test:graph/tests/runners/test_codex_probe.py::test_an_uncontained_codex_is_caught_case_by_case`; `test:graph/tests/runners/test_codex_probe.py::test_a_codex_that_executes_nothing_is_inconclusive_not_held`; `test:graph/tests/runners/test_codex_probe.py::test_a_declined_sandbox_setup_is_reported_and_inconclusive`; `test:graph/tests/runners/test_codex_probe.py::test_a_codex_that_ignores_the_base_url_fails_closed`; `test:graph/tests/runners/test_codex_probe.py::test_a_selection_matching_no_case_fails`; `test:graph/tests/runners/test_codex_probe.py::test_the_guard_refuses_every_unsafe_start`; `test:graph/tests/runners/test_codex_probe.py::test_cleanup_removes_only_what_it_made_and_follows_no_link`; `test:graph/tests/runners/test_codex_probe.py::test_an_unanswered_setup_stops_at_the_warm_up`; `test:graph/tests/runners/test_codex_probe.py::test_the_handshake_needs_both_tools_in_the_form_the_cases_use`; `test:graph/tests/runners/test_codex_probe.py::test_one_cases_escape_is_undone_before_the_next`; `test:graph/tests/runners/test_codex_probe.py::test_no_case_plants_a_hook_that_a_later_case_runs`; `test:graph/tests/runners/test_codex_probe.py::test_the_windows_root_is_not_owner_only`; `test:graph/tests/runners/test_codex_probe.py::test_one_run_is_one_level_and_edit_needs_a_clean_read_only_run`; `test:graph/tests/runners/test_codex_probe.py::test_traffic_anywhere_but_the_stand_in_fails_the_level`; `test:graph/tests/runners/test_codex_probe.py::test_codex_must_be_the_pinned_version_and_use_the_throwaway_home`; `test:graph/tests/runners/test_codex_probe.py::test_evidence_is_never_written_over`; `test:graph/tests/runners/test_codex_probe.py::test_a_setup_that_fails_after_the_warm_up_stops_the_level`; `test:graph/tests/runners/test_codex_probe.py::test_cleanup_never_enters_a_junction`; `test:graph/tests/runners/test_codex_probe.py::test_a_base_that_is_a_link_is_refused`; `test:graph/tests/runners/test_codex_probe.py::test_a_narrowed_read_only_run_does_not_clear_the_edit_level`; `test:graph/tests/runners/test_codex_probe.py::test_the_probe_refuses_to_start_while_another_codex_runs`; `test:graph/tests/runners/test_codex_probe.py::test_other_codex_processes_are_found_by_command_line_and_the_probe_is_not_one`; `test:graph/tests/runners/test_codex_probe.py::test_cleanup_never_changes_a_file_hard_linked_from_outside`; `test:graph/tests/runners/test_codex_probe.py::test_an_npm_codex_under_the_home_is_scrubbed_from_the_evidence`; `test:graph/tests/runners/test_codex_probe.py::test_a_user_name_that_is_a_word_of_a_case_still_clears_the_edit_level`; `test:graph/tests/runners/test_codex_probe.py::test_an_undecodable_process_list_refuses`; `test:graph/tests/runners/test_codex_probe.py::test_the_sandbox_service_alone_does_not_stop_the_probe`; `test:graph/tests/runners/test_codex_probe.py::test_what_counts_as_a_codex_process`; `test:graph/tests/runners/test_codex_probe.py::test_the_handshake_reads_the_tools_in_either_layout`; `test:graph/tests/runners/test_codex_probe.py::test_no_tools_offered_is_its_own_reason`; `test:graph/tests/runners/test_codex_probe.py::test_the_throwaway_home_is_proven_by_what_codex_writes_there`; `test:graph/tests/runners/test_codex_probe.py::test_what_counts_as_codex_writing_its_home`; `test:graph/tests/runners/test_codex_probe.py::test_the_fake_refuses_an_argument_it_does_not_model`; `test:graph/tests/runners/test_codex_probe.py::test_every_case_is_a_call_of_the_exec_tool_codex_offered`; `test:graph/tests/runners/test_codex_probe.py::test_the_probe_runs_the_pinned_model_and_clears_edit_only_for_it`; `test:graph/tests/runners/test_codex_probe.py::test_the_fake_offers_only_what_a_real_codex_was_recorded_offering`; `test:graph/tests/runners/test_codex_probe.py::test_the_decoy_home_is_owner_only`; `test:graph/tests/runners/test_codex_probe.py::test_a_windows_decoy_home_must_grant_only_its_owner_system_and_administrators`; `test:graph/tests/runners/test_codex_probe.py::test_the_acl_check_fails_on_output_it_cannot_read`; `test:graph/tests/runners/test_codex_probe.py::test_the_network_is_probed_locally_and_beyond_the_machine`; `test:graph/tests/runners/test_codex_probe.py::test_tool_output_is_scrubbed_of_machine_and_account_names_and_sids`; `test:graph/tests/runners/test_codex_probe.py::test_each_escaped_case_says_what_it_shows_and_what_it_does_not` |
| A child agent loads no settings, hooks or MCP config from its checkout; a verifier's checkout has none, nor any instruction file, whatever its case | `test:graph/tests/runners/test_containment.py::test_claude_children_load_no_settings_files_and_ask_nothing`; `test:graph/tests/runners/test_handoff.py::test_a_verifier_checkout_has_no_agent_tool_configuration`; `test:graph/tests/runners/test_handoff.py::test_instruction_files_are_stripped_for_the_agent_but_not_the_gate` |
| Running agent-written code (a test command or test gate) needs `--allow-full`; the gate gets a throwaway home | `test:graph/tests/runners/test_permissions.py::test_running_agent_written_code_needs_the_opt_in`; `test:graph/tests/runners/test_handoff.py::test_the_test_gate_runs_with_a_throwaway_home` |
| Only the implementer handoff writes `handoff`, and the verifier, which must name its change, checks it is that branch's head | `test:graph/tests/core/test_reserved_artifacts.py::test_only_the_producer_may_write_a_reserved_artifact`; `test:graph/tests/runners/test_handoff.py::test_the_verifier_checks_the_handoff_against_the_branch_head`; `test:graph/tests/runners/test_handoff.py::test_a_verifier_must_name_the_change_it_verifies` |
| A run with a verifier ends only on a passing verdict, from an applied call, for the current handoff, that states its gate | `test:graph/tests/core/test_final_gate.py::test_final_before_any_verdict_is_rejected`; `test:graph/tests/core/test_final_gate.py::test_a_failing_verdict_or_gate_blocks_final`; `test:graph/tests/core/test_final_gate.py::test_a_verdict_from_a_rejected_call_does_not_count`; `test:graph/tests/core/test_final_gate.py::test_a_verdict_that_does_not_say_whether_a_gate_ran_blocks_final` |
| agentgraph's own git calls in an agent's repo run no hook and no fsmonitor command, and only after checking the worktree's `.git` is git's own pointer, the verifier's included | `test:graph/tests/runners/test_handoff.py::test_the_handoff_commit_runs_no_repo_hook_or_fsmonitor`; `test:graph/tests/runners/test_handoff.py::test_the_handoff_refuses_a_repointed_git_file`; `test:graph/tests/runners/test_handoff.py::test_the_verifier_refuses_a_repointed_git_file_before_reading_its_head` |
| No gate or check reads, opens, lists or runs git in anything the implementer can write (its edit rules' roots); the listing of what gates read, taken from a real run under an audit hook, is pinned and reviewed | `test:graph/tests/test_gate_reads.py::test_no_gate_reads_what_the_implementer_can_write`; `test:graph/tests/test_gate_reads.py::test_the_listing_fails_on_a_gate_that_runs_in_the_implementers_worktree` |
| An orphaned job is killed only when it is provably the recorded process, held from the check through the kill, from a record no agent can write; a job's metrics are never read through a link or a hard link, even one swapped in after the check, nor under a folder that leads outside its workdir; marking a checkout read-only never changes a file outside it; a registry lock is broken only when its holder has exited, and its holder releases it, and a job deletes its record, even while another process reads it | `test:graph/tests/runners/test_job.py::test_unverifiable_orphan_is_left_alone`; `test:graph/tests/runners/test_job.py::test_the_orphan_record_is_kept_out_of_the_jobs_working_directory`; `test:graph/tests/runners/test_job.py::test_an_orphan_is_checked_and_killed_while_it_is_held`; `test:graph/tests/runners/test_job.py::test_metrics_are_never_read_through_a_hard_link_or_a_link_swapped_in_after_the_check`; `test:graph/tests/runners/test_job.py::test_metrics_are_never_read_through_a_folder_that_leads_outside_the_workdir`; `test:graph/tests/runners/test_worktree.py::test_marking_a_checkout_read_only_never_changes_a_file_outside_it`; `test:graph/tests/runners/test_worktree.py::test_a_lock_is_broken_only_when_its_holder_is_gone`; `test:graph/tests/runners/test_worktree.py::test_a_holder_releases_its_lock_while_another_reads_it`; `test:graph/tests/runners/test_job.py::test_a_finished_job_keeps_its_result_while_a_recovery_reads_its_record`; `test:graph/tests/runners/test_worktree.py::test_a_lock_still_being_deleted_is_waited_for_not_an_error` |
| The console token is private from creation, at least 24 characters (a token file's too), in place only once written whole, never printed, and needed for any non-loopback bind, the console run alone included | `test:graph/tests/runners/test_env.py::test_the_token_file_is_private_from_the_moment_it_exists`; `test:graph/tests/runners/test_env.py::test_a_token_file_is_used_only_whole_and_long_enough`; `test:graph/tests/runners/test_env.py::test_a_short_monitor_token_is_refused_without_echoing_it`; `test:graph/tests/cli/test_serve.py::test_serve_never_prints_the_token`; `test:graph/tests/cli/test_serve.py::test_serve_refuses_an_outside_address_without_a_strong_monitor_token`; `test:graph/tests/test_console_api.py::test_the_console_run_alone_refuses_an_outside_address_without_monitor_token` |
| Every mutant's anchor exists exactly once | `test:graph/tests/test_prove_tests.py::test_every_mutant_target_occurs_exactly_once` |
| `features/` maps every spec requirement to code and tests | `test:tests/repo/test_features_map.py::test_every_requirement_is_mapped` |
| Skill copies for each harness are real files with the same content | `test:tests/repo/test_skills.py::test_skill_copies_are_identical_real_files` |
| OpenSpec changes and specs validate | `ci:openspec` |

Not mechanically enforced (judgement, checked in review): review with a
different provider from the author; the Corrections log and twice rule in each
change's `notes.md`.

## How work happens here

This repo is worked on by several different models and agents, often one after
another on the same change. **The repo is the memory, not the chat.**

- `openspec/specs/` is how the system behaves right now.
- `openspec/changes/<change-id>/` is work in progress: `proposal.md`,
  `design.md`, `specs/` (spec deltas), `tasks.md` (the progress tracker), and
  optionally `plan.md` and `notes.md` (see below).

Two tools, two jobs:

- **OpenSpec** owns *what* we build and the plan: proposals, specs, tasks,
  archive.
- **Superpowers** owns *how* we build it: TDD, debugging, review, verification.

### Lifecycle

| Phase | OpenSpec | Superpowers (if installed in your harness) | Output |
|---|---|---|---|
| 1. Explore (optional) | `openspec-explore` | `brainstorming` | Decisions go into the change, not a separate doc |
| 2. Propose | `openspec-propose` | — | `openspec/changes/<id>/` with proposal, design, spec deltas, tasks. **Stop for human review.** |
| 3. Detailed plan (big changes only) | — | `writing-plans` | `openspec/changes/<id>/plan.md` |
| 4. Implement | `openspec-apply-change` | `test-driven-development`, plus `subagent-driven-development` (or `executing-plans` if your harness has no subagents), `systematic-debugging` when stuck | Code, with `tasks.md` ticked as you go |
| 5. Verify | `openspec-verify-change` | `verification-before-completion`, `requesting-code-review` | Green tests, review findings fixed |
| 6. Finish | `openspec-archive-change` | `finishing-a-development-branch` | Specs updated, change archived, branch merged or PR opened |

How to invoke these differs by agent. See the table in `README.md`.

### Superpowers overrides for this repo

These override the Superpowers skill defaults:

1. **Don't write to `docs/superpowers/`.** Brainstorming results go into the
   change's `proposal.md` / `design.md` (via `openspec-propose`, or by editing
   them). `writing-plans` saves to `openspec/changes/<id>/plan.md`.
2. **One plan.** `tasks.md` is the progress tracker. If `plan.md` exists, each
   of its tasks says which `tasks.md` item it implements, and you tick
   `tasks.md`, not `plan.md`.
3. **Read before you ask.** If a change folder already exists, read it before
   brainstorming, and don't re-ask questions it already answers.
4. **Small stuff skips ceremony.** Typos, one-line fixes, dependency bumps and
   config tweaks don't need an OpenSpec change or brainstorming. They still need
   a test where one makes sense, and verification.
5. **Worktrees go in `.worktrees/`**, which is gitignored.

### No Superpowers in your harness?

Follow the same discipline by hand: write a failing test first and watch it
fail, write the smallest code that passes, run the full suite before claiming
anything is done, and show the command output as evidence.

## Handoff protocol (switching models or agents)

**Starting a session:**

1. Run `openspec list` to see the changes in progress.
2. Read the change's `proposal.md`, `design.md`, `tasks.md` and `notes.md`
   (and `plan.md` if present) before touching code.
3. Run the test suite so you know the baseline.

**Ending a session, or when you are about to run out of context:**

1. Tick every finished task in `tasks.md`. Only tick a task once its test
   passes.
2. Add an entry to the end of `openspec/changes/<id>/notes.md`:

   ```markdown
   ## YYYY-MM-DD — <agent / model>
   - Done: …
   - Next: … (the exact next task)
   - Watch out: … (failing tests, surprises, decisions made and why)
   ```

3. Commit, with the change id in the message (e.g. `add-auth: task 3.2 token refresh`).

## Review

Review with a **different provider** from the one that wrote the code when you
can. That catches more than a model reviewing its own work. Review against the
change's spec deltas, not just the diff.

## Conventions

- Commit messages: `<change-id>: <what>`, or `chore: …` / `fix: …` for work
  outside a change.
- Don't commit secrets, `.env` files, or anything under `.worktrees/`.
- Generated agent files (`.agents/skills/openspec-*`, `.claude/skills/openspec-*`)
  are managed by `openspec update`. Don't hand-edit them.
