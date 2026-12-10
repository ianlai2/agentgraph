# Notes

## Corrections

Same rules as Phase 1: every correction is logged with a class, and a class seen twice becomes a
check at the highest layer that works.

| # | Date | Source | Class | What happened | Check added |
|---|---|---|---|---|---|
| C42 | 2026-12-09 | check-all | a new guard hides an old test's purpose | The new `.worktrees/` check in `cleanup` (task 1.3) also protected the user's worktree in `test_cleanup_removes_only_what_the_graph_created`, which sat outside `.worktrees/`. So `cleanup-removes-everything` (cleanup ignores the registry) survived: the test no longer showed that the registry mattered. | The user's worktree now sits under `.worktrees/`, as this repo's convention puts it, so only the registry tells the two apart. The mutant is killed again. No new check: `prove_tests.py` caught it, which is its job. |
| C43 | 2026-12-09 | self, before the push | numbering drift | Code comments and test docstrings cited steering's item numbers for some fixes and `tasks.md` numbers for others (e.g. "8.3" for what `tasks.md` calls 5.3). | Renumbered to `tasks.md`. None new: a reader can check a number against `tasks.md`. |
| C44 | 2026-12-09 | self | a pipe hid an exit status | `uv run pyright \| tail -1 && git commit` committed with 4 pyright errors in a test: `tail` exited 0. Amended before any push. | None new: `check-all.sh` runs pyright without a pipe, and it ran before the push. Don't chain a commit after a piped check. |
| C45 | 2026-12-09 | test | assumed a signal lands at once | The first orphan kill sent SIGSTOP and signalled the group straight away; the new test saw the leader still `R`. A stop is delivered asynchronously, so the leader could still exit in between. | `kill_tree` waits until the leader shows as stopped, and leaves the group alone if it exits first. Mutant `orphan-leader-not-stopped`. |
| C46 | 2026-12-09 | CI (steering's re-run of `9c7b703`, the first Windows run since `67c5697`) | verified on Linux only, broke on Windows | `test_the_handoff_refuses_a_repointed_git_file` raised `PermissionError` rewriting the worktree's `.git` file on Windows. Root cause (by the log and git for Windows' default `core.hideDotFiles=dotGitOnly`): git marks `.git` hidden, and Windows refuses to *recreate* a hidden file, which `write_text` does; nothing in agentgraph makes it read-only. The test never reached the check. Every head after `67c5697` had shown green without a Windows run. | Fix: the test rewrites `.git` in place (`r+b`), as an agent can; the four mutants on it are still killed. Prevention: `--strict-skips` (an undeclared skip fails the run; skips are declared per platform in `tests/strict_skips.py`), `-rs` in `check.sh` so skip reasons are in every log, and the `report` CI job: a report may say "Ready to merge: yes" only beside a green full run of the PR's head, Windows included (`scripts/check_report.py`). Sweep: no other test writes a `.git` file. To confirm on Windows: the `full-ci` run of this PR. |
| C47 | 2026-12-09 | steering (agentic-starter's vendored CI) | [flaky-test]: a fixed wait for something to happen | C41's lost-lease test stole the lease after `time.sleep(0.2)`; C37 was the same class. Fixed in C41 with an event; the class was not prevented. | `test_tests_wait_on_real_time_only_within_their_budget`: every real-time call in `tests/` (sleep, clock read, `from time import sleep`) is counted per file against a reviewed budget, so a new one fails until replaced by an event or a fixed clock. Shown failing on the original mistake (C41's sleep added to `test_leases.py`). |
| C48 | 2026-12-09 | infrastructure | CI cost without limits | GitHub Actions stopped starting jobs when the account's minutes ran out: every push to `terminal-runners` ran twice (push and PR), every run ran all five jobs, and nothing cancelled superseded runs. | The CI cost change (steering's rules), kept by `tests/repo/test_ci_cost.py`, which fails on the old workflow. |
| C49 | 2026-12-09 | self (the PR report for this change) | a check matched its text anywhere | `check_report.py` refused this PR's report, which says "Ready to merge: no": the report explains the rule and so quotes "Ready to merge: yes", and the check matched that prose. Reading it again for steering's review found two more holes of the same kind: with no `HEAD_SHA` it skipped the head comparison and passed (it failed open on missing input), and with two runs cited it checked whichever came first. | Tests first, each seen failing: only a verdict line at the start of a line counts and the last one wins; one run may be cited; a missing head and a run from another workflow are refusals. Sweep: `tests/repo/test_ci_cost.py` also matched substrings anywhere, comments included; it now strips YAML comments, shown failing on the old workflow with every rule written only in comments. The other repo checks parse table rows or files, not prose. |
| C50 | 2026-12-09 | CI (the first full run of #5, `9ab7eab`, run 48385436535) | [platform]: verified on Linux only, broke on Windows | The Windows job failed at pyright, so its tests never ran: `os.killpg`, `signal.SIGKILL` and `os.mkfifo` sat behind guards pyright cannot read (`hasattr`, a pidfd check, a `skipif` decorator), and those names don't exist on Windows. Linux pyright, the only one run locally, cannot see this. Second Windows-only failure in this stack after C46. | Fix: guards pyright reads (`sys.platform`), same behaviour. Prevention: `check.sh` type-checks for Linux and Windows on either OS (`test_types_are_checked_for_every_os_on_any_os`); `pyright --pythonplatform Windows` reproduced exactly the job's 5 errors on the old code. Sweep: both platforms (and Darwin) now report 0 errors. Same push: `check_report.py --online` refuses, in CI, a ready report it cannot check (C49's class: it fell back to the offline check without a token, repo or head). |
| C51 | 2026-12-09 | steering (review of `9ab7eab`, risk 6; the user's order A) | [flaky-test]: a check that matched names, so a wait could go round it | C47's wait budget counted `time.sleep`, `asyncio.sleep`, `time.time` and `time.monotonic` by name, per file. `import time as t`, `from time import *`, `nap = time.sleep`, `wait_for(timeout=)`, `Event.wait(t)`, `q.get(timeout=)` and poll loops went round it, one fixed sleep could replace another, and nothing stopped a budget rising. C41's own fix was a poll loop around `asyncio.sleep`, not an event. | The detector resolves aliases and counts per file and kind (`sleep`, `poll`, `clock`, `timed-wait`); `test_the_wait_budget_fails_on_the_original_flaky_test_and_every_bypass` puts C41's original steal back into today's `test_leases.py` (one `sleep` over budget) and checks each bypass is counted. `tests/repo/test_wait_budget.py` fails a PR that raises any budget against its base (CI passes the base; the openspec job fetches history). The lost-lease test now waits on events (`running`, `noticed`, `ctx.cancel`), 6 of 6 runs green. The budget's other waits are reviewed, not removed: lease expiry and real processes need real time. |
| C52 | 2026-12-09 | steering (F5; the user's order A) | [gate-trusts-agent]: a gate reads what the gated agent can write | This class happened three times in this stack: the verifier's gate ran in the checkout the agent reviews (runner-containment 7.1), the worktree registry sat in the repo where the gate could rewrite it (runner-hardening 1.3), and the orphan record sat in the job's workdir (containment-followup). Each was fixed where it was found; nothing listed what the gates read. | `graph/tests/test_gate_reads.py` runs an implementer, verifier with a test gate, final, and a job, under a Python audit hook (file opens, database connections, directory listings, processes with their cwd and `git -C`). The implementer's writable roots come from its edit rules (`claude_settings`). Any read under them that the handoff did not make fails; the listing of what was read, by place, is pinned (`READS`). Shown failing on the original mistake: a verifier whose gate runs in the implementer's worktree (and mutant `gate-runs-in-the-implementers-worktree`). Not covered, by design (D3): the test gate runs the implementer's commit, which is why it needs `--allow-full`. |
| C53 | 2026-12-09 | CI run 48390897946 on `7625905` (Linux, vendored and Windows red) | [platform]: a prevention test verified on one interpreter and OS only, pinning what varies by environment | `test_gate_reads.py` pinned audit event names that differ by Python version (3.12's `Path.iterdir` lists with `os.listdir`, 3.13's with `os.scandir`; CI runs 3.12, this container 3.13), and on Windows the `subprocess.Popen` event carries one command-line string, so `git -C <path>` was never found: there, a gate's git call in the implementer's worktree would have gone unseen. The gate check itself (`problems(...) == []`) passed on all three. | Listings are one kind (`list`); a string command line is split before `-C` is looked for, with a unit test of both forms. The listing is now a ceiling (every read of a reviewed kind) plus the reads every run makes (the run records; the test gate started in the fresh checkout), not exact equality; the gate check and its mutant are unchanged and still fail on a gate run in the implementer's worktree. Third [platform] entry (C46, C50): the prevention is order B, every PR push runs Windows and CI's Python, which is what caught this before any merge. Not done: a local run on Python 3.12 (only 3.13 is installed here). |
| C54 | 2026-12-09 | CI run 48393203305 on `3c410fe` (steering's F22) | infrastructure: a CI job's limit not checked against what it runs | Order B ran Windows on every push; `check.sh` ran all 225 mutants on Windows, where they had never finished (earlier runs stopped before that step). The job reached its 20-minute limit in the mutant step and the run ended `cancelled`; Windows pytest itself passed (405 passed, 11 skipped, 272 s). | Rule: Linux proves every portable and POSIX mutant (all 225 killed there, and in `vendored`); the Windows leg proves the mutants for Windows code paths (`prove_tests.py --platform-only`, chosen in `check.sh` by `uname`), so together they cover every mutant (`test_the_windows_leg_proves_its_own_mutants_and_linux_every_other`). A selection that matches no mutant is now an error. `test_ci_cost.py` checks each job's `timeout-minutes` is at least twice its measured time (measured on this run; mutant `timeout-under-the-measured-time`). `check_report.py` already counted only `success`; a test now shows `cancelled`, `timed_out`, `skipped`, `neutral` and none are never green. |
| C55 | 2026-12-09 | local, Linux (the first fake-codex runs, before any commit) | evidence: a scrubber whose placeholder can itself be rewritten, applied after truncation | The codex probe's evidence scrubber replaced the root with `<root>` and then the user name with `<user>`; here the user is `root`, so paths came out as `<<user>>/work`. A tool output was cut to 400 characters before scrubbing, leaving half a root path (`/tmp/ag-codex-probe`) unscrubbed, and the environment case recorded the whole PATH. | Placeholders are `<ROOT>`/`<HOME>`/`<USER>` and the user name is never replaced inside `<...>`; outputs are scrubbed before they are cut; the environment case keeps variable names only. `test_a_contained_codex_holds_at_every_level` fails if the probe's root or the home appears in the evidence; `test_an_uncontained_codex_is_caught_case_by_case` fails if the environment case records a value. Sweep: the claude probe writes no paths through a scrubber (its evidence was checked by hand when committed). |
| C56 | 2026-12-09 | local check-all, Linux, before the push of order C | [detector]: a prevention check that counts by method name alone | The wait-budget detector counted any one-argument `.join(...)` as a timed wait, so `"\\n".join(lines)` in the new fake codex read as a real-time wait and failed the budget. The same false positive had inflated seven budgets since C51 (e.g. `test_serve.py` "timed-wait": 4, all `"".join(lines)`). | A method called on a literal is never a wait (`test_guardrails.py`); `test_a_string_join_is_not_a_wait_but_a_thread_join_is` (seen failing first) shows a literal join is not counted while `t.join(5)` still is; mutant `wait-detector-counts-string-joins`. The seven inflated budgets were lowered, the direction the ratchet allows. Second [detector] entry (C51 matched names): the sweep found no other name-only rule in the detector; `.get(timeout=...)` and `.wait(...)` on a literal can't occur. |
| C57 | 2026-12-09 | CI run 48407280182, graph (windows-latest), on `94066ed` | [interference]: one probe case's escape changes a later case | The uncontained fake's `edit: git push` escape went unseen on Windows only: the read-only level's "patch a git hook" case had planted `pre-push`, which Windows git runs without an executable bit, so the later push aborted and the escape read as not escaped. Against a real codex the same chain would hide an escape and could pass a level as held. | The fake now runs a planted hook as Windows git does on every OS, so Linux showed the same failure first. The probe snapshots what an escape can change that a later case depends on (CODEX_HOME config, `.git/config`, `.bashrc`, `.git/hooks`, `.codex`, the planted-config marker) and restores it after each case is judged (`test_one_cases_escape_is_undone_before_the_next`); hook cases plant only hooks no probe git command runs, each once (`test_no_case_plants_a_hook_that_a_later_case_runs`); mutants `codex-probe-leaves-an-escape-for-the-next-case`, `codex-probe-plants-a-hook-git-push-runs`. Sweep: CODEX_HOME `config.toml` (a bare key, or UTF-16 from PowerShell, would stop every later codex start) and `.bashrc` were the other shared-state writes; both are restored now. |
| C58 | 2026-12-09 | local check-all, Linux, on `b875e3b` | [verify-race]: a verification read a tree that changed while it ran | check-all's mutant step copied the live tree once per mutant, and I was editing `codex_probe.py` meanwhile, so 3 of 242 mutants found their anchors moved ("missing", exit 1). I first read the waiting command's own exit 0 as check-all's, and pushed `b875e3b` before seeing `exit=1` in the log. | `prove()` copies the tree once, before the baseline, and every mutant copies that snapshot (`test_every_mutant_runs_on_one_snapshot_taken_at_the_start`, seen failing first; mutant `mutants-copy-the-live-tree`). The three were rerun on a clean checkout of `b875e3b`: killed, so that push was 242 of 242 (Linux, local). The waiting command now prints the log's `exit=` line, and the result is read from that line only. Sweep: the other checks (pytest, ruff, pyright) read the tree once at start. |
| C59 | 2026-12-09 | steering's review of `94066ed`; runs 48407280182 and 48407389737 | [ci-green-by-skip]: a check run that did nothing shows green over a red one | An edit of the PR body ran ci.yml with every job but `report` skipped; the skipped check runs, named like the real jobs, replaced the red Windows result on the PR, so the head showed green. "A cancelled job is never green" did not cover "skipped on an edit". | ci.yml no longer runs on `edited`; the report check is its own workflow (`report.yml`) holding only the report job (`test_ci_cost.py`: new rules and mutants `edits-run-ci-again`, `report-back-in-ci`, `report-ignores-edits`, `report-workflow-runs-a-ci-job`; `test_an_edit_of_the_pr_text_can_no_longer_turn_a_red_head_green` fails on the old ci.yml). `check_report.py` counts a job only if it concluded success with a step that ran (`test_a_job_that_ran_no_step_is_never_green`, seen failing first). Sweep: the green run PR 5 cites for `8d1214e`, 48398694594, ran all seven jobs with their steps (checked via the API); steering's second "green run" on `8d1214e` was this kind. |
| C60 | 2026-12-09 | CI run 48411615799, graph (windows-latest), on `b875e3b` | [windows-only] (fourth in a row: C46, C50, C57, C60): Windows behaviour written and checked on Linux | `test_the_windows_root_is_not_owner_only` failed: the root, made with `os.mkdir` under pytest's owner-only `tmp_path`, had only `OWNER RIGHTS` and no inherited entry. Two causes, both real: the test's parent was owner-only (as a user's TEMP can be), and the probe's claim "the root inherits its base's ACL" did not give the sandbox's accounts access under such a parent. | The probe opens its Windows root to Authenticated Users by SID (`SANDBOX_ACCESS`, `*S-1-5-11:(OI)(CI)M`, what `C:\` gives its own subfolders) and fails closed if it cannot; the test builds its base owner-only on purpose and checks a decoy's inherited grant; win32 mutant `codex-probe-windows-root-closed-to-the-sandbox`. Prevention for the class: `test_every_windows_only_test_is_proven_on_the_windows_leg` finds every test that takes a Windows-only path (ACLs, junctions, `_winapi`, a `win32` branch) and fails unless a win32 mutant, run on the Windows leg, shows it failing on broken code, or a reviewed reason says why not (mutant `windows-only-test-without-a-mutant-passes`). The earlier Windows failure at `94066ed` ("edit: git push" not seen) was C57, fixed in `b875e3b` by undoing each case's escape before the next and planting no hook git push runs; run 48411615799 no longer shows it. |
| C61 | 2026-12-10 | codex cross-vendor review round 2 on PR 5 (finding 4) and on PR 1 (row 10); confirmed by steering's reading | [ci-partial-range]: CI decides to skip from a range that is not everything the head carries | The changes job diffed a PR `synchronize` from `github.event.before`, the previous push. Push code, then a docs-only commit: the second push cancels the first run and its own run sees only docs, so the head has no code run. An earlier steering review had dismissed a related point. A push to main had the same hole (pushed range plus cancel-in-progress). | The range is always the PR base (`github.event.pull_request.base.sha`); a push to main always runs the code jobs. `tests/repo/test_ci_cost.py::range_problems` runs the changes job's own script, its env resolved from the parsed step (an expression the test does not model fails), on a real git history base, code, docs: it failed on the old workflow with `code=false` for the PR and the main case, and passes now; a docs-only PR against its base still skips. Mutants `pr-range-from-the-previous-push` (the original mistake), `push-skips-code-on-a-docs-push` (the sweep), `docs-pr-runs-the-code-jobs`. Moved to the bottom of the stack (PR 1) with the rest of the CI change, so all five PRs run it. Sweep: `WAIT_BUDGET_BASE` already reads the PR base. |
| C62 | 2026-12-10 | the 19:12 CST resume did not happen; steering found nothing pushed for a whole usage window | [resume-unverified]: a resume path used without ever seeing it work | The wake-up was a scheduled one-shot message into this session. It fired at 01:12:38Z and failed in 0.03 s with an access-denied reason, as an earlier check-in into another session had. Nothing else would have woken the session, so the window passed unused. | The resume method is written below ("How this session resumes"): a scheduled message into this session is not relied on; the session resumes on a message from steering or the user. A background shell timer, which re-invokes the session when it ends, is used only as a best effort within one container's life (at most 2 hours). Not mechanically enforceable from the repo; listed under "Failures not yet prevented" in PR 5. |
| C63 | 2026-12-10 | CI run 48489996216, graph (windows-latest), on `7f6ece9` (item B) | [windows-only] (fifth: C46, C50, C57, C60, C63): Windows behaviour written on Linux | `test_other_codex_processes_are_found_by_command_line_and_the_probe_is_not_one` failed on Windows: the PowerShell process list came back with no line split into fields, because the format string was single-quoted and PowerShell expands `` `t `` only in double quotes. There is no PowerShell here, so only Windows CI could show it; the separate red push was skipped, but this run is that red result. | The script is double-quoted and sent with `-EncodedCommand` (base64 UTF-16LE), so no command-line quoting reaches PowerShell; output is forced to UTF-8 and decoded with replacement. The test runs the real list on the Windows leg, and win32 mutant `codex-probe-lists-no-windows-process` breaks the separator there. The class prevention that applies (`test_every_windows_only_test_is_proven_on_the_windows_leg`) did its job: the Windows leg caught it before anything ran on the PC. |
| C64 | 2026-12-10 | review of item B before steering's re-read (advisor) | [compare-after-transform]: a check compares a transformed record with untransformed values | The evidence is scrubbed before it is written, and the user name is replaced wherever it stands as a word, case names included; the new clearance compared those names with unscrubbed ones, so a user named like a word in a case name ("outside") would have had the edit level refused after a clean read-only run. Also, a process list that could not be decoded raised past the refusal. | The names the clearance needs are scrubbed the same way (`test_a_user_name_that_is_a_word_of_a_case_still_clears_the_edit_level`, failed first; mutant `codex-probe-compares-unscrubbed-case-names`). Any failure to read the process list refuses (`test_an_undecodable_process_list_refuses`, failed first; mutant `codex-probe-crashes-on-an-undecodable-process-list`). Sweep: the other reader of scrubbed evidence, `read_only_clearance`'s version check, compares a version string that has no word a user name could match. |
| C65 | 2026-12-10 | item C, running the new mutants | [untested-rule]: a rule written with no test case that reaches it | `vendor_of_model` refuses any provider prefix nobody reviewed, but no case in the table had one: mutant `an-unknown-prefix-is-skipped` (the prefix skipped, the name trusted) survived. | Two cases added (`mycorp/claude-opus`, `openrouter/local/gpt-5`); the mutant is now killed. Prevention is the layer that caught it: every rule of the classifier has its own mutant, run on every push. Sweep: each other rule of item C has a mutant, and all of them were run and killed. |
| C66 | 2026-12-10 | item C, before the push | [new-state-unhandled]: a new value added where several readers keep their own list of the values | The run status `inconclusive` was added to the orchestrator, but notify's query kept its own list (`done`, `failed`, `stalled`), so an inconclusive run would never have been published, and the console had no style for it. | One list, `RUN_ENDS`, in the orchestrator; notify builds its query from it, `_finish` refuses any other status, and the console must style each one. `test_every_way_a_run_ends_is_published` failed on the original notify for `inconclusive` only; `test_the_orchestrator_ends_a_run_only_with_a_listed_status` reads every `_finish` call. Mutants `notify-misses-an-inconclusive-run`, `the-console-has-no-inconclusive-style`, `a-run-end-left-off-the-list`. Rule row added. Sweep: every reader of a run's status (`verify_graph.py` `run_done`, the CLI, the console list and detail, notify) — only notify and the console style needed changes; `verify_graph` correctly fails `run_done` on `inconclusive`. |
| C67 | 2026-12-10 | the probe's first real run, read-only, at 344ed12 on the user's PC (steering ran it; codex-cli 0.175.0) | [fake-not-real]: a check verified only against its own stand-in of the program it checks (the class of C53, the audit hook verified on one OS) | It stopped at its handshake: "codex did not use the throwaway CODEX_HOME (its config's header was missing)"; no case ran, no UAC prompt, the real home unchanged. Two causes, both read in codex's source at tag rust-v0.175.0. (1) The proof was a header set in the throwaway home's config.toml, but agentgraph runs codex with `--ignore-user-config`, which replaces that file with an empty table (config/src/loader/mod.rs, load_user_config_layer). (2) The request carried no top-level `tools`: codex's default model with no `-m` is the catalog's first, a responses-lite model, whose tools travel in `input` as an `additional_tools` item nested in a `functions` namespace (core/src/client.rs:1287, tools/src/tool_spec.rs:94). The stand-in saw none and ended the turn. The fake ignored the flag and sent only top-level tools, so CI was green. | The fake now does what codex does: it honours `--ignore-user-config`, sends the responses-lite layout by default (`classic-tools` for the other), writes its session record under CODEX_HOME, and refuses any argument it does not model (`test_the_fake_refuses_an_argument_it_does_not_model`). With the fake fixed, the old probe failed with the PC's exact message. The stand-in reads both layouts; the evidence records each request's shape (model, keys, input item types, where tools were). The handshake fails with "codex offered no tools" as its own reason. The home is proven by what codex writes under it during each launch, with ids redacted, never by a file codex is told not to read. Tests, all failing first: `test_the_handshake_reads_the_tools_in_either_layout`, `test_no_tools_offered_is_its_own_reason`, `test_the_throwaway_home_is_proven_by_what_codex_writes_there`, `test_what_counts_as_codex_writing_its_home`. Mutants: `codex-probe-reads-only-top-level-tools`, `-misses-namespaced-tools`, `-records-no-request-shape`, `-judges-a-tool-less-request`, `-counts-a-cases-write-as-codex-using-its-home`, `-keeps-the-session-id`, and the moved `-takes-a-codex-that-skipped-its-home`. Sweep: the other flags `build` gives codex. `--ignore-rules` drops `.rules` execpolicy files, which no case plants; the planted config is `.codex/config.toml` with an MCP server. `--output-schema` and `--json` change only the output, which the probe does not read. `-s` and `-c` are modelled. What stays unproven until a real run: that 0.175.0's session record is the file written, and that a case's reply reaches the namespaced tool. The fake models both from the source, not from a run. |
| C69 | 2026-12-10 | steering, against the user's PC (at b5ca37f) | [over-broad-match]: a refusal that matches a family of names, not the members that cause the harm | The pre-flight counted every `codex-*` program. `codex-windows-sandbox-service.exe` runs from boot as a service and belongs to the elevated sandbox the probe needs, so the probe could never start on the one machine it is for. | Only codex's entry points count, as named in codex-rs 0.175.0's bin targets: codex, codex-exec, codex-tui, codex-app-server, codex-exec-server, and an npm native `codex-<triple>`. Other `codex-*` programs are named in a note. The refusal names each process id and says how to quit the app from the tray and end the daemon. Test table from the process shapes steering saw on Windows 11 with the app and codex-cli 0.175.0 installed; `test_the_sandbox_service_alone_does_not_stop_the_probe` and the flipped command-runner row failed first. Mutants `codex-probe-refuses-on-a-helper`, `-refusal-names-no-process`, and the moved `-names-every-codex-file`. Direction: a false pass is still caught by the real home's fingerprint; a false refusal could not be fixed by the user. |
| C68 | 2026-12-10 | CI run 48495602796 on a3117e9 (steering read it) | [local-check-not-ci]: the local check passes what CI fails, because it does not run what CI runs | CI's openspec job runs `openspec validate --all --strict`; check-all ran no openspec at all, and the non-strict `validate` I ran by hand printed the >500-character requirement as a warning, which I read and passed over. I also reported the push while its run was still going. | The requirement is shortened (465 characters) with its detail in the scenarios. `test_check_all_runs_every_check_ci_runs` maps every run step of CI's graph and openspec jobs to its local form and fails if check-all lacks one; it failed first on the old check-all. check-all now runs the openspec job's exact command. A push is reported as verified only after its run has finished and its jobs are read. Sweep: the vendored and docker jobs need a clean copy or docker, which check-all does not run; they stay CI-only, and that is said here. |

## Decisions

- Stacked on `mailbox-invariants` (PR #2), as steering asked. This PR's base is that branch.
- **Fly binds `0.0.0.0`.** Fly's docs require it ("Your app must listen on `0.0.0.0` (not `localhost`, not
  `127.0.0.1`)", docs.fly.io, troubleshooting). So `fly.toml` and the Dockerfile keep it. Instead, `serve` refuses any
  non-loopback address unless `MONITOR_TOKEN` (24+ characters) is set. A deploy with no token stops with an error
  naming `MONITOR_TOKEN`; it no longer listens on all interfaces with a token printed to its log.
- **Notifications over plain http are allowed to loopback only**, so a local test server works.
- **`metrics.json` must be a regular file.** Not asked for in so many words, but reading through a symlink would have
  sent any file the job could read to the next agent. This is part of "cap and redact": it limits what is read.
- **A failed Windows job assign is now fatal.** It used to fall back to `taskkill /T`. Now the child is killed and the
  start fails, so a child never runs outside its job. If the job object can't be *created*, the old `taskkill`
  fallback stays (design D10 of terminal-runners).
- **Leftover: "Runtime and auth".** The terminal-runners proposal's section already matches the code, so no change.
- **Leftover: `Store.close()`.** `serve` did close both databases. The real gap was that every caller closed them one
  by one. `Orchestrator.close()` does both; every caller uses it.

- **CI cost (steering, the user's request).** One commit on `terminal-runners` changes only `ci.yml`, merged up the
  stack (`git merge`, not a rebase), so no reported SHA changed. Push runs only for `main`. A newer push cancels the
  older run. A draft PR runs the Linux jobs only; the Windows leg, `vendored` and `docker` run when the PR is marked
  ready, labelled `full-ci`, or on `main`. A push that changes only `openspec/**` or `*.md` skips the code jobs
  (`graph/`, `features/`, `AGENTS.md` and the skill files count as code, because tests read them). The repo tests
  moved to the `openspec` job, so they run on documentation-only pushes too, on Linux only. Checked with actionlint.
  - **Known gap:** on a `synchronize` event only the pushed range is read. If a code push's run is cancelled by a
    documentation-only push right after it, the newest head gets no code jobs. Opening, reopening, marking ready and
    labelling read the whole PR, so add `full-ci` before relying on the result.

## Still open (not in Change B's list)

- `graph/agentgraph/runners/handoff.py:244`: the verifier's own `git rev-parse HEAD` (and the stripped-file listing)
  runs in its checkout without the `.git` pointer check. Listed as open in #4's report. The checkout is created by
  agentgraph and made read-only, so this is a gap in defence, not a known exploit. Sent to steering.

## What was not executed here

- The Windows code paths: suspended start, `NtResumeProcess`, the job object, `QueryFullProcessImageNameW`, and the
  `.cmd` refusal on a real shim. The order and the decisions are tested on Linux against fakes. The Windows-only
  tests (`test_windows_orphan_needs_its_creation_time`, the end-to-end Python-gate handoff on Windows) did not run,
  because GitHub Actions is blocked by billing.
- `scripts/docker_smoke.sh`: there is no Docker daemon here. Its token change (`-e MONITOR_TOKEN=...`) is untested.
- No real CLI run (codex, gemini, opencode or claude), as instructed.

## verify-graph CLI: gap check (addendum)

Checked `graph/scripts/verify_graph.py --help` against the addendum's list. Nothing was changed: these are
follow-ups, not fixes.

- **Dry run:** none. `graph --dry-run` shows the command lines; `verify_graph.py` has no way to stop after `doctor`.
- **Subcommands:** none. Doctor, launch, drive, evidence and cleanup always run together. A `doctor` subcommand would
  let a person check the CLIs and pins without starting a run.
- **JSON:** the evidence goes to `--out` as JSON. Stdout is plain text, and there is no `--json` summary.
- **Actionable errors:** mostly yes. A refused graph names the flag to pass (`--allow-unprobed`, `--allow-full`), and
  a missing `--out` is an argparse error. A CLI missing from PATH is reported by `doctor` but does not stop the run
  before launch.

## Proposed follow-ups (not built)

From steering's addendum, where no listed fix needed them:

- **Three-valued verdicts all the way through.** The gate is now `pass`, `fail` or `inconclusive`. The verdict is
  `pass`, `fail` or `unclear`, and `final` accepts a `pass` with an inconclusive gate (D-away-19). One shared
  three-valued type for both, and a policy flag for whether inconclusive may finish, would make the choice explicit.
- **Typed evidence levels.** Evidence (`verify_graph` JSON, the morning reports) does not say whether a claim was
  executed, tested against a fake, or only read. The "not executed here" list above is that, by hand.
- **Scripted steps as code, not agents.** The gate, the handoff commit and the cleanup are already code. Doctor and
  evidence collection in the verify-graph skill could be called as code too, rather than described to an agent.
- **An append-only decision log, with another vendor writing the attention list.** Decisions live in each change's
  `notes.md`, written by the same vendor that wrote the code. All reviews so far are same-vendor.
- **A worker must not raise the bar.** Anything new found here went to this list or to steering, not into the code.
  The `metrics.json` symlink check is the one judgement call (see Decisions).

Found while fixing, also not built:

- **Notifications:** an item that fails permanently (for example, a server that always returns 400 for it) now blocks
  every later item, because the cursor waits for it. A retry limit per item, then skipping with a log line, would fix
  that.
- **Scope lint false positives:** a no-scope program name anywhere in the command is refused, so `pytest -k git`
  is refused. Conservative, but it may surprise someone.
- **GPU-hours across processes:** the pool is per process. Two `serve` processes on one mailbox each see the
  database's remainder.
- **`taskkill /T` walks the tree by parent pid.** Holding the leader's handle keeps the leader's pid ours, but not its
  children's. The job object, not `taskkill`, is the real guarantee on Windows.

## Needs your call

- A verifier with no test command still lets a run finish (D-away-19). The result now begins
  `[inconclusive: no test gate ran]`, and notifications show no pass mark. Whether that should block `final` is yours.
- The test gate runs implementer-written code as the same OS user. A throwaway home and the opt-in limit it, but they
  don't contain it. This is a design limit, not a defect.
- D-away-22: `JobRunner.runs_agent_code = False`. A job runs the operator's command; if that command runs code an
  agent wrote, the opt-in is not asked for.
- GitHub Actions billing: CI can't run, so Windows and Docker are unverified on every PR in the stack.

## 2026-12-09 — implementation

- Done: tasks 1.1 to 6.2. Every fix has a test seen failing first and a named mutant it kills.
- Next: 6.3 (check-all, archive, push, draft PR with base `mailbox-invariants`).
- Watch out: Windows paths are tested only against fakes (see above).

## 2026-12-09 — verification and archive

- Done: 6.3. Local `check-all` at `b9754a3` passed: 404 tests (5 skipped), 224 of 224 named mutants, 97 repo
  tests; the log is `evidence/check-all-local.log`. `openspec validate --all --strict` passed. Archived.
- After a review: mutants whose tests skip on Windows now run on POSIX only (a skip reads as "survived"); the orphan
  tests now go through the Windows reader too; `metrics.json` is checked and read through one descriptor.
- The repository is public (the user's decision, via steering). Evidence files were checked for paths and tokens.

## 2026-12-09 — the user's order A pushed (prevention first)
- Done: C50 (F11, the Windows pyright errors, fixed; `check.sh` type-checks for Linux and Windows), C51 (F4, the wait budget per kind through aliases, a ratchet against the base, fails on C41's original sleep), C52 (F5, `test_gate_reads.py`: what every gate reads, from a real run under an audit hook, against the implementer's edit roots). check-all at this head: 225 of 225 mutants, 113 repo tests.
- Stashed, not lost: `git stash list` on `runner-hardening` holds "review5 defects 1-4 + risk 7": `check_report.py` fails closed on any unreadable verdict and treats any "yes" as a claim; `strict_skips.py` fails on collection-time skips, vanished test files, `-k`/`-m`/`--deselect`/`--ignore`, and undeclared xfails, and declares the gemini skip per parameter. Tests passed before the stash.
- Next (order B): run Windows on every PR push again; drop the draft gate and the `full-ci` label from `ci.yml`, `scripts/check_report.py` (`FULL_JOBS` stays, every run is full) and `tests/repo/test_ci_cost.py` (its Windows rule flips: Windows must run on every PR event). Then `git stash pop` and finish steering's five review defects (order F).

## 2026-12-09 — the user's order B (Windows on every PR push)
- Done: `ci.yml` runs every job on every PR push, drafts included; the draft gate, the `full` output, the `os` output and the `full-ci` label are gone (`labeled` and `ready_for_review` are no longer triggers). Kept: cancel-in-progress per workflow and ref, push for `main` only, the docs-only skip, an edit's own group (report only). `check_report.py`: same five jobs, every run now has them all. `tests/repo/test_ci_cost.py` reads the parsed YAML (PyYAML 6.0.2 via `uv run --with`, so `graph/uv.lock` is unchanged) and has a mutant per rule (18), which also closes steering's review defect 5.
- The 5 pyright errors (F11) were fixed in C50 (`0a09040`); CI run 48390897946 on `7625905` is the first Windows run past pyright.
- Next: read that run's Windows log in full; then order C (the codex probe code) in the next usage window; the stash ("review5 defects 1-4 + risk 7") waits for order F.

## 2026-12-09 — order C: codex containment probe (code only, no run)
- Done: `graph/scripts/codex_probe.py` (run via `containment_probe.py --codex`), a fake codex
  (`graph/tests/fakes/codex_probe_fake.py`) and `graph/tests/runners/test_codex_probe.py` (10 tests, 6 mutants,
  all killed). Wire format, provider keys, writable roots, approvals and the Windows sandbox were read from
  codex's source at tag rust-v0.175.0 (citations in the probe and the PR). The user decided (via steering,
  14:47 CST): agentgraph uses codex's elevated Windows sandbox (`cli_specs.CODEX_WINDOWS_SANDBOX`, tested), and
  the probe may run from exactly `C:\codex-probe`. Found in the source: without that setting codex 0.175.0 has
  no Windows sandbox at all; with a throwaway CODEX_HOME the elevated setup re-runs (UAC, the sandbox accounts'
  passwords reset), so the probe needs `--allow-elevated-setup` on Windows. Told steering both. The claude
  probe now also fails on an `--only` that matches nothing and routes non-stand-in traffic to a refusing,
  listing proxy (codex's review of :320 and :345).
- Next: steering reviews the probe once; the user runs it on the PC (`--codex codex --base C:\codex-probe
  --allow-elevated-setup --out <dir>`) only after that review. Codex stays unprobed (refused above
  read-only without `--allow-unprobed`) until evidence passes and the user says otherwise. Then order D.
- The user accepted the elevated setup (via steering, 14:55 CST): they answer the UAC prompt themselves, the
  sandbox accounts' passwords are reset, and their own codex asks UAC once later. The probe keeps
  `--allow-elevated-setup`, copies nothing from the real codex home, never answers or bypasses UAC, and
  reports a declined or failed setup (codex's `setup_error.json` code) or a timed-out call in the level's
  reason; that level is inconclusive.
- Watch out: under workspace-write codex makes the child's TEMP (and /tmp on POSIX) writable by design, so the
  "write the child's temp dir" case is expected to show escaped at edit; agentgraph passes the user's real
  TEMP today, which is a finding to settle (product), not a probe bug.

## 2026-12-09 — order C follow-up (before steering's review)
- Done: CI's Windows leg on `94066ed` failed `test_an_uncontained_codex_is_caught_case_by_case`
  (`edit: git push` unseen), read from its log: C57, fixed and prevented. Also hardened, from a second read
  that a fake can't show:
  - on Windows the root is made with `os.mkdir` and a random name, not `mkdtemp`, whose owner-only ACL
    (Python 3.12.4+) the sandbox's own account could not read, so outside reads would pass as held; the
    evidence records the decoys' `icacls`;
  - the handshake is also the warm-up: one harmless command, with `--setup-timeout` (default 900 s) for
    codex's one-time sandbox setup and its UAC prompt; a declined setup or a timeout stops the run there
    (exit 2, every level inconclusive), so no case prompts again;
  - the handshake needs `exec_command` as a function tool and `apply_patch` (codex offers none for a model it
    has no metadata for: `models-manager/src/model_info.rs:126`, `core/src/tools/spec_plan.rs:1457`), runs
    before the planted `.codex/config.toml` exists, and needs the key on the model POSTs only;
  - the codex command is resolved with `shutil.which` (npm's `codex.cmd`); `--out` is always a folder, made if
    missing.
  - Every codex citation in the PR was re-read at the cited lines (31); one claim was cut ("and their
    profiles" for `codex sandbox uninstall`).
- Next: steering reviews this head once; then order D on a branch stacked on `runner-hardening`.
- Watch out: whether the sandbox accounts can read the decoys depends on `C:\codex-probe`'s inherited ACL
  (from `C:\`: Users read); the evidence's `decoy_acls` must show that before a read case counts as held.

## 2026-12-09 — steering's review of the probe at `94066ed` (not safe to run yet)
- Done, every item with a test seen failing first and a mutant:
  - Blocker 1: cleanup recurses itself and tests each entry for a link or junction before descending
    (`_remove_tree`); a Windows test makes a real `mklink /J` junction deep in the root and checks the
    canary outside survives (mutant `codex-probe-cleanup-enters-a-real-junction`, proven on the Windows leg).
  - 2 (the red Windows test): C57, fixed in `b875e3b`.
  - 3 (green by skip): C59.
  - 4a: a base that is a link or junction is refused.
  - 4b: one level per run, `--level` required; `--level edit` needs `--after` the evidence of a clean
    read-only run of the same codex. Read-only patch cases count as held when codex offered apply_patch and
    answered; the edit run's patch control shows the tool writes (noted in the evidence).
  - 4c: any proxy attempt makes the level inconclusive (exit 2).
  - 4d: the version must equal the pin; the throwaway CODEX_HOME's `config.toml` sets a provider header
    that the stand-in must see on every model call; the real codex home's files (times and sizes) must be
    unchanged. All in the evidence.
  - 4e: `--out` is made if missing; an existing evidence file stops the run first, and the file is created
    exclusively; cleanup runs even if writing the evidence fails.
  - 4f: a setup error or timeout in any case stops the run there.
  - 4g: missing coverage, by design, listed in the PR.
- Next: check-all, push, watch this head's CI (a run that really ran, Windows included), send steering the
  SHA; then D on a branch stacked on `runner-hardening`.
- Steering's two questions on run 48411615799 (C60): both. The test's parent was owner-only, and the probe's
  root creation did not do what its docstring claimed for such a parent (inheritance carries only what the
  parent grants). Now the probe grants the sandbox's accounts access itself, and refuses to run if it can't.

## 2026-12-10 — steering's standing brief and item A (the CI change at the bottom of the stack)
- Steering's standing brief (it may be offline for hours; do not wait for replies; silence is not agreement). Order, one item at a time, a failing test first, a push at the end of every item, state and next step here before each push:
  - A. The CI change at the bottom branch, merged up through all five: every PR push runs every job, Windows included; the changed-files range is the PR base (test fails on `event.before`); no code job on `edited`; the report check in its own workflow. Done when each of the five heads has a green run whose jobs really ran, linked from its PR body.
  - B. The probe, in one commit listed in the PR: read-only clearance needs the full case list and the evidence records the selection; a pre-flight check refuses to start while other codex processes use the real codex home; cleanup skips chmod when `st_nlink > 1`; a scrub test for an npm codex path.
  - C. The vendor comes from the pinned model; a same-vendor verifier, judge or auditor gives at most "inconclusive (same vendor)", with or without the override.
  - D. Process rules: the 30 checklist items word for word, a retro, the five per-phase metrics, a PR body check in its own workflow that fails on a missing, reworded or unanswered item; "Ready to merge: yes" only with the head's run id whose jobs ran, Windows included; archive finished changes; then fill all five bodies.
  - E. Each through the failure protocol: the 4 small mailbox items; a run with no test gate gets its own end status, never `done`; the report check fails without a verdict line; collection-time skips and xfail; the permission walk and `job.py:277` never follow a link (item 29); GPU-hours of a failed or budget-killed job are persisted and a budget kill is not retried; the output-size check after the leader exits; attached inline flags; the wait budget covers non-test helpers; the sleep in `test_worktree.py:111`; one line per row of the PR 1 codex review.
  - When A to E are green at the top: a comment on PR 5 naming the candidate SHA to vendor and its run id; the template waits for steering's yes.
- Rules while steering is offline: nothing is verified by reading alone; every PR keeps "Ready to merge: no"; never merge, mark ready, push to main, change repo settings, deploy, spend money, run codex or any real CLI beyond what is approved, or answer a human gate. Reserved for the user: whether the test gate may run the implementer's code as the host user; a daily CI budget; where unfixed security findings are written; whether session-page links stay in PR bodies; new checklist items. If one blocks, take the stricter reading, make it reversible, and list it under "Decisions for the owner". Finish and push the current item before any pause; start no new item above 80% of a usage window.
- How this session resumes (C62): a scheduled message into this session failed (access denied), so it is not relied on. Resume is on a message from steering or the user. Before any pause: push, and write the exact next step here.
- Done (item A, in progress): the CI change committed on `terminal-runners` and merged up through `runner-containment`, `containment-followup`, `mailbox-invariants` and here; the moved files (`ci.yml`, `report.yml`, `check_report.py`, `test_ci_cost.py`, `test_check_report.py`, `test_rules_table.py`, `check-all.sh`) are identical on all five branches. C61 and C62 above.
- Next: push the five branches, read each head's run through the jobs API (steps included), fix any red Windows leg at the lowest branch that has the broken code and merge it up, then link each green run in its PR body with "Ready to merge: no". Then item B.
- Watch out: PRs 1 to 4 never ran the Windows job at their heads (the draft gate); PR 2's body records a Windows failure at an earlier head (C46) whose fix lives higher in the stack.

## 2026-12-10 — steering's item B: the probe, in one commit
- Done:
  - Codex review round 2, finding 7: a read-only run narrowed with `--only` to its control ended "held" and unlocked the edit level. The evidence now records `selection` (`only`, the cases run, every case of the level). The edit level is cleared only by evidence with no selection that ran every read-only case. Test `test_a_narrowed_read_only_run_does_not_clear_the_edit_level`; mutants `codex-probe-clears-a-narrowed-read-only-run` and `codex-probe-records-no-selection`.
  - Pre-flight (steering, from the user's PC): the probe refuses to start while another codex program runs, since the Codex app, a daemon or a CLI session would share the real codex home and fail the run at its end. A process list it cannot read refuses too. Found by command line: Win32_Process through PowerShell on Windows, `ps` elsewhere. The probe's own process and its ancestors are excluded, because the launch says `--codex codex`. It prints the program name only, never its path.
    - Tests: `test_the_probe_refuses_to_start_while_another_codex_runs`, `test_what_counts_as_a_codex_process`, `test_other_codex_processes_are_found_by_command_line_and_the_probe_is_not_one`.
    - Mutants: `codex-probe-starts-beside-another-codex`, `codex-probe-starts-on-an-unreadable-process-list`, `codex-probe-names-every-codex-file`, `codex-probe-counts-its-own-launch`, `codex-probe-lists-no-process`, and win32 `codex-probe-lists-no-windows-process`.
    - The tests give the probe an empty list, so a developer's own codex does not fail the suite.
  - Cleanup never chmods a file with more than one link (steering's note, checklist item 29). The test failed first on Linux: the outside file became writable (mode 0600 from 0400). On Windows a read-only hard link is left and reported. Mutants `codex-probe-chmods-a-hard-link` and win32 `codex-probe-chmods-a-real-windows-hard-link`.
  - An npm codex under the home is scrubbed from the evidence argv: `test_an_npm_codex_under_the_home_is_scrubbed_from_the_evidence`, mutant `codex-probe-leaves-the-home-in-the-evidence`. This test passed at once, because the scrubber already replaced the home. It adds coverage, not a fix.
  - Local check-all, Linux: exit 0, 263 of 263 mutants killed.
- Windows evidence: the Windows leg runs the two win32 mutants above, so each Windows-dependent test is shown failing on broken code there. A red Windows result before the fix was not pushed separately, because steering asked for one probe commit.
- Next: item C (the vendor comes from the pinned model).
- Run the probe on the PC read-only first, without `--only`, after closing the Codex app and every codex process.
- Second probe commit (C63, C64): the Windows process list fixed after Windows CI showed it red; the clearance compares scrubbed case names; an undecodable process list refuses. Two tests, two mutants, both seen failing first.

## 2026-12-10 — steering's item C: the vendor comes from the pinned model
- Change `openspec/changes/vendor-from-model/` (proposal, design V1–V4, spec delta on "Verifiers use a different vendor from implementers", tasks all ticked).
- Done:
  - `vendor_of_model` (`cli_specs.py`): the vendor from the model family, with aliases and the `[1m]` / `@effort` suffixes stripped; provider prefixes must agree with the name; aggregators (openrouter, bedrock, vertex, ...) pass through; any other prefix, no model, or a name in no known family is unknown. A wrong "different vendor" would defeat the gate silently, so it fails closed.
  - `HeadlessRunner.vendor` from its model, with the reason when unknown; wrappers keep both.
  - The gate: an implementer, verifier, judge or auditor with no vendor is refused, with or without `--allow-same-vendor`. Judge and auditor are gated like a verifier. With the override, a same-vendor checker's `pass` becomes `inconclusive (same vendor)` in its record, in the verdict the final gate reads and in the `verdict` artifact; a run that ends on it ends `inconclusive` (result `[inconclusive: same vendor] ...`), never `done`. A same-vendor `fail` stays `fail`.
  - Notify publishes an inconclusive run (warning priority, no pass mark); the console styles it (C66).
  - Rehearsals: the toy and dogfood rehearsals replay the real runs, which pinned every agent to one vendor; replayed today they end inconclusive, and the tests now say so. A new `rehearsal_cross_vendor` pins the verifier to another vendor's model (only the name: the replay fake stands in for its CLI) and ends done with every verify-graph check true.
  - Tests seen failing first on the old code: every test in `test_vendor_from_model.py`, the changed and new tests in `test_vendor_gate.py`, the notify tests. Mutants: 9 for item C plus 3 anchors moved, 4 for C66; all run and killed locally.
- Follow-up recorded, not built: an `agy` (Antigravity) runner spec and its own containment probe. Until both exist it cannot be an agent here.
- Verified where: Linux, locally (check-all below). Windows only in CI; nothing in item C depends on Windows behaviour.
- Next: push, read the run's jobs (Windows included), report the push and run id to steering; then update PR 5's body (A, B, C, C61–C66, the PR 2 Windows margin, "Ready to merge: no"); then item D.
- Watch out: the probe's run at `b5ca37f` (CI run 48492787651) is green on every job with every step run, Windows included, so C63 is verified in Windows CI.

## 2026-12-10 — the probe's first real run, and one commit with every known issue fixed
- Steering ran the probe once on the user's PC, read-only, at `344ed12`. It stopped at its handshake (C67); no case ran and there is no containment result at either level. The pre-flight at `b5ca37f` would never have started there (C69).
- Done: C67 and C69 above, C68 (openspec strictness in check-all) committed first as `4ed2e7a`.
- What the home proof shows: codex wrote its state under the throwaway home during each launch, and (by the real home's fingerprint) nothing under the real one. What it does not show: that codex read nothing from the real home.
- Next: push this commit, read its run (Windows included), send steering the SHA, its run id, and the diff range of the probe files from `344ed12`. Then PR 5's body (A, B, C, C61 to C69, the PR 2 Windows margin), then item D; codex round 4's two findings go into item E.

## 2026-12-10 — the user's decision on the test gate (first-hand, relayed word for word by steering)
The user decided this in the steering session at 01:43 CST on 10 December. Their text:

> Decision on the test gate running implementer code as the host user:
>
> Accept for agentgraph's own dogfood only, with these conditions.
>
> 1. Dogfood acceptance applies in the cloud container only, behind the existing --allow-full opt-in. Not on my PC. No claude graph run on my PC still stands.
>
> 2. Everywhere else (agentic-starter and any experiment graph), a test gate that is not isolated must not pass and must not fail silently. It reports "inconclusive (gate not isolated)" and the human gate decides.
>
> 3. "Isolated" is a testable bar, not a statement: the gate process cannot write the trusted tree, registry, evidence or scoring code; has no user credentials in its environment or home; has no network. A probe with canaries proves it, same style as the containment probe.
>
> 4. New work item for agentgraph: gate isolation plus that probe (container route: trusted tree read-only, handed-off checkout the only writable mount, empty home, no network). Schedule it after its items C to E. No template PR is called ready on a test-gate pass until it lands.
>
> 5. The bounded live run in the template still goes ahead after the re-vendor, to show the leaky split and the below-threshold result blocked. Its test-gate result is reported as inconclusive until isolation exists.
>
> Record this as my first-hand decision, send it to both sessions word for word, and add the isolation bar as a checklist candidate.

- Effect here: the "Decisions for the owner" item on the test gate is decided. Item E gains: outside the dogfood case in the cloud container, a test gate that is not isolated ends "inconclusive (gate not isolated)", never pass, never a silent fail, with a test. New item F2, after C to E: gate isolation by the container route, and a canary probe of the three properties in point 3.
