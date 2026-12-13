# gate-wiring notes

## 2026-12-11 — the proposal (Claude)

- Done: proposal, design, tasks and spec deltas, from steering's brief. No code. Feature-map rows are marked "Proposed (gate-wiring, not built)" and point at the code and tests each requirement extends, so the map stays complete.
- Read before writing: the CLI (`load_graph`, the shared flags, `limits_from`), `VerifierHandoff._gate` and its kernel probe hook, `PodmanSandbox.identity`, `graph/scripts/gate_probe.py`, gate isolation's design (D4, D6) and notes, and the template's `experiment_graph/` on agentic-starter's `experiment-graph` branch (e61a27d), read only.
- Conservative readings, logged:
  - "The short probe" is not defined anywhere, so the whole probe runs (gate isolation read it the same way).
  - No clean probe result is cached across gates.
  - A dirty probe stops the test command.
  - `serve` does not refuse a `podman` choice it cannot isolate.
  - The default stays `host`.
- Next: steering's review, then the owner's approval. No code before both.
- Watch out: the template's `VerifierGate` records the evidence commit as its verdict's `sha` and declares no `handoff`. Under PR 5 its runs cannot end `done` (runner-hardening notes, the migration note). Its own change must fix that before it can use any of this.

## 2026-12-11 — steering's review, six changes (Claude)

- An explicit `podman` choice with a graph that does not declare `gate` now refuses at `start` and `serve`. Before, the host gate kept running silently. Starting when podman cannot be isolated here still starts, as logged.
- The probe and `gate_facts` come only from the installed package (D2a), with a planted-copy test.
- The cache (D2b): built by the operator from the base's lockfile, outside the repository, every worktree and the state directory, and mounted read-only. A path inside any of them is refused, and a differing lockfile reads "the cache does not cover this checkout". One mutant each.
- `AGENTGRAPH_GATE_BACKEND` is read by the CLI at start only, and is absent from `child_env`.
- Task 4.1 is a required job. It reads back the identity, the probe result, the gate artifact's reason and the test command's result. Its failing variants (a leaking flag; an entry patched in-process over a leaking sandbox) must read "not isolated".
- The proposal now says near the top that PR 7's uncached entry runs no real tests (standard library only). Until a cached entry is reviewed, this change gives no project an isolated gate that runs them.
- "Not in scope" gains any change to what the template reports.

## 2026-12-11 — group 1 (tasks 1.1 to 1.3), built test-first

- Failing output first. Before the code, the new tests failed at collection or import:
  - `tests/runners/test_gate_probe.py`: `ImportError: cannot import name 'kernel_probe' from 'agentgraph.runners'`.
  - `tests/runners/test_handoff.py`: `ModuleNotFoundError: No module named 'agentgraph.runners.kernel_probe'`.
  - `tests/core/test_gate_isolation.py::test_a_gate_whose_kernel_probe_reached_a_canary_waits_for_the_human_saying_nothing_was_tested`: `ImportError: cannot import name 'GATE_PROBE_FAILED' from 'agentgraph.core.orchestrator'`.
- 1.1: the probe, its canaries, its judge and its gates are `agentgraph/runners/kernel_probe.py`; `scripts/gate_probe.py` imports `probe`, `Verdict` and `main` from it and keeps its CLI, so gate-probe.yml records the code the gate runs. Its mutants are re-pointed at the package and the script's identity is pinned by a test and a mutant.
- Deviation from D2's wording, logged: `run(sandbox, root)` runs the whole probe in a child process (`python -I -m agentgraph.runners.kernel_probe`), not in the orchestrator's process. Why: the probe sets the canary variable and `HTTP(S)_PROXY` in its own environment, and in the orchestrator that would reach agents started by other calls at the same time (`child_env` passes `LC_*`, and the proxy would break their network) and make any in-process HTTP call read as `fetch:proxy`. The child names the identity it probed; one that is not the gate's, or an answer that is not a verdict, is inconclusive. `-I` keeps the working directory and `PYTHON*` variables off its path (D2a); group 2's planted-copy tests prove it further.
- 1.2: the probe gets a fresh empty root under the state dir's `tmp` (the system temp area when a context has no state dir), removed afterwards. Only a `Verdict` counts: a bare word, "clean" included, is inconclusive.
- 1.2, a probe that reached a canary: the test command does not run; the gate artifact reads "inconclusive (gate not isolated: kernel probe reached <canaries>)"; the record's gate result is the fixed `GATE_PROBE_FAILED`, which a final may follow and which always waits for the human, never through `_gate_pass`, so dogfood never accepts a run whose tests never ran; the orchestrator logs `gate_probe_failed` with the canaries (`gate_probe_reached`, which the verifier wrapper always sets after the agent's meta). The human's question says the test command did not run. The accepted end keeps its text, "(test gate inconclusive)", which claims no pass. The note to the verifier agent states only what happened, with no rule about isolation (that rule is the template's, per the owner's decision).
- Steering's question: no verifier instruction text in `graph/agentgraph` makes isolation a ground to fail a change. The places that touch it: `runners/handoff.py`, `VerifierHandoff.run`'s note to the agent (facts only: the exit code, or that the gate did not run and why); `core/orchestrator.py` `_gate_pass` and `_final_gate_mark`, which combine the verdict and the gate and never turn isolation into a fail (it routes to the human gate); and `_await_acceptance`'s question to the human. The bundled graphs' verifier prompts do not mention isolation; `examples/toy_ml_graph.py`'s `VERIFIER_` says the `gate` artifact holds the test command's output, "already run on this checkout", which is untrue once a probe stops the command (the wrapper's note then says it did not run). Left as it is and named to steering, as the rule's wording is the template's.
- Mutants: `prove_tests.py --changed origin/gate-isolation` killed 216 of 217. The survivor, `the-probe-runs-in-the-orchestrators-process`, showed the child-process test checked the environment only after the run, which an in-process probe restores; the test now fails if the probe's `_environment` runs in the test's process at all, and the mutant is killed. 217 of 217.
- 1.3, the measurement: gate-probe run 48725839142 on 6bfabc8 (the hosted runner, attempt 1, success). One whole probe as the gate runs it (`kernel_probe.run(PodmanSandbox(), root)`: the child, the verifier checkout and the container) took 2 s, clean, with the identity checked; the script's own podman probe in the same job was clean too. At 2 s per gate, D2's choice of no cache across gates stands. The runner's kernel there was 7.0.0-1020-azure, a release PR 7's entry (7.0.0-1018-aws) does not list: on such a runner the rule runs this probe first, which is the case the wiring is for.
- CI run 48725839039 on 6bfabc8: green on attempt 1, every job (read from the jobs list).

## 2026-12-11 — group 2 (tasks 2.1 to 2.6 and 2.8), built test-first

- Failing output first. Before the code:
  - `GateChoice` (2.1) and the bundled graphs' tests: `ImportError: cannot import name 'GateChoice' from 'agentgraph.runners.sandbox'`.
  - `gate_facts` (2.4): `ImportError: cannot import name 'gate_facts' from 'agentgraph.runners.handoff'`.
  - The child environment (2.8): `assert 'AGENTGRAPH_GATE_BACKEND' not in {'PATH': '/bin', 'AGENTGRAPH_GATE_BACKEND': 'podman'}` (the operator's extra allowlist passed it).
  - The CLI (2.2, 2.3, 2.5): the gated graph got no choice, and `start` with `--gate-backend podman` and a graph that takes no `gate` exited 0.
  - The verifier text (steering): `'already run' is contained` in the toy graph's `VERIFIER`.
  - The planted copies (2.6): the gate read `('inconclusive', 'pass')`, not a failed probe. Two causes, one in the test and one real. The test's sandbox was not a `HostSandbox`, so `run()` refused it (correctly). The real one: the probe's root under a deep state dir made the engine canary's unix socket path too long (`OSError: AF_UNIX path too long`), so every probe there was inconclusive and the test command ran.
- Fix for the socket path, logged as a deviation from D2's wording and now in the design text: the probe's root is a fresh directory under the system temp area (never a checkout), not the state dir's temp area. The group 1 test now pins that.
- 2.1: `GateChoice(backend, cache)` in `sandbox.py`: `sandbox()` gives each gate a sandbox of its own, and `probe()` gives `kernel_probe.run` for podman and none for the host. A name outside the list, a cache with the host gate and a cache that is not a directory are refused when it is built. Group 3 adds the cache's place and coverage rules (2.7).
- 2.2 and 2.8: `--gate-backend` and `--gate-cache` on `start` and `serve`. `cli.gate_choice` is the one read of `AGENTGRAPH_GATE_BACKEND` (the flag wins), and the variable is on `DENY`, so no child carries it even when the operator's extra allowlist names it. A test reads the package's source for any other reader.
- 2.3 and 2.5: `load_graph` passes `gate=` to a callable that takes it. A podman choice the operator made, by the flag or the variable, with a callable that takes none is refused before anything runs. The bundled graphs take it: the toy and dogfood graphs build every verifier from it, and the demo graphs, which have no test gate, take it and run nothing with it.
- 2.4: `handoff.gate_facts(sandbox, checkout, probe)` is the one writer of the facts, and `_gate` records only what it returns (a spy test). It returns a fourth key, `gate_probe_reached`, beside D4's three, for the `gate_probe_failed` event (now in D4's text). A vendoring project's own gate calls it and does not run its test command when the probe failed.
- 2.6: a checkout and an implementer's worktree that each carry an `agentgraph` whose probe reports clean (and a `gate_facts` that claims isolation) change nothing. With the orchestrator run from the worktree and the worktree on `PYTHONPATH`, the gate's probe child (`-I`, its own root) still reaches the host gate's canaries, so the test command never runs.
- Steering's request on the example graph: the toy verifier's text now says the `gate` artifact says whether agentgraph ran the test command and, if it did, holds its output. It also carries the owner's rule in one sentence: judge the change only; whether the gate is isolated is reported by the gate and is not a ground to fail the change. A test pins both, each with a mutant.
- Mutants: `prove_tests.py --changed origin/gate-isolation` killed 300 of 301. The survivor, `the-kernel-probe-runs-in-the-working-directory`, showed the test took any root under the temp area, and the mutant runs in a snapshot there; the test now needs the root directly in the system temp directory, and the mutant is killed. 301 of 301.

## 2026-12-11: codex's review of b19356b (groups 1 and 2), four rows, and the owner's rule in the note

- Steering relayed codex's FAIL on `6975e22..b19356b` (four rows, all in `graph/`), each to fix test-first with a mutant per check, before group 3. It also answered the question about where verifier text sits: the owner's rule goes into agentgraph's own note to the verifier, the orchestrator's combining code stays as it is, and task 4.3's migration note lists the three places (now written into 4.3).
- Failing output first (touched tests, before the fixes):
  - Row 1: `test_a_cancelled_probe_stops_its_whole_tree_and_is_never_clean` and the handoff test for a cancelled run or a lost lease: `AttributeError: module 'agentgraph.runners.kernel_probe' has no attribute 'run_tree'` (the probe ran under a blocking `subprocess.run`). The existing probe callables took `(sandbox, root)`, so the kernel-rule, stopped-gate and `gate_facts` tests failed once they took the run's cancel as a third argument.
  - Row 2: `test_a_podman_gate_command_names_the_images_interpreter_never_the_hosts`: the toy's podman command started with the host interpreter's absolute path, not `python`.
  - Row 3: the property test found `stdout={"result": "clean", "reached": [], "why": []}, code=None` read as clean (no exit status checked).
  - Row 4: the rewritten planted test passed on the unfixed code (the behaviour was right; the old test could not show it). Its mutant first survived, which is below.
  - The rule: `test_the_verifier_is_told_that_whether_the_gate_is_isolated_is_not_a_ground_to_fail`: the note did not carry the sentence.
- Fixes: `kernel_probe.run(sandbox, root, cancelled)` runs its child through `procs.run_tree` with the run's cancellation and reads a cancelled, timed-out, cut-short or overflowing child as inconclusive. Clean needs exit 0, a clean answer, nothing reached and no reason. `gate_facts(sandbox, checkout, probe, cancelled)` passes the run's cancel on, and `_gate` starts no test command in a cancelled run. `GateChoice.interpreter()` gives the image's `python` for podman, and the toy and dogfood graphs build their gate commands from it. gate-probe.yml runs the toy's own podman command in the image on a passing and a failing test. `JUDGE_THE_CHANGE_ONLY` ends every note to a verifier.
- The lost-lease test runs an implementer and a verifier through the orchestrator with a scripted heartbeat clock. Every renewal fails once the probe's grandchild exists, so the heartbeat cancels the call as `lease_lost`. The record says so, the probe's tree is gone, and the test command never ran.
- A limit, logged rather than fixed: a planted package first on the operator's own import path replaces agentgraph in any Python process, and no code in the package can refuse that. No agent can set it. The planted test covers what an agent can plant: files in its worktree and the checkout, the parent's working directory inside the worktree, and a `PYTHONPATH` naming the worktree that the probe's child inherits.
- Mutants: 14 new ones. The first `--changed HEAD` run: 146 of 153 killed, 7 survived:
  - The fresh-parent test imported the real tree through the editable install, not the mutant's snapshot. The parent now puts the test's own tree first, as the installed package.
  - Five probe-answer mutants survived: random answers seldom landed one field away from clean. The strategies now make each field the clean one about half the time, with an explicit example for each single step away from clean.
  - `the-probe-runs-in-the-orchestrators-process` was anchored on the old default `spawn` and is now re-anchored.
  - Each of the seven was killed with `--only`. `prove_tests.py --changed origin/gate-isolation`: 315 of 315 killed. The full suite with `--strict-skips` passes.
- Before reporting this round, two more fixes:
  - The new gate-probe step piped its check into `tee`. The workflow sets no shell, so Actions runs `bash -e` without pipefail, and a failed check could not turn the step red. The check now writes to a file, and its exit status decides the step. Simulated here with the host gate standing in: exit 0 as written, exit 1 with a missing interpreter.
  - `gate_facts`' `cancelled` is now required, so a vendoring gate cannot leave its probe running past a cancel by omission (new mutant `gate-facts-may-leave-the-cancel-out`).
  - `prove_tests.py --changed origin/gate-isolation`: 316 of 316 killed.

## 2026-12-11: gate wiring group 3 (3.1 to 3.4) and 2.7, test-first

- Failing output first, one line each:
  - 3.1: `ImportError: cannot import name 'gate_reason'` and `cannot import name 'gate_readiness'`.
  - 3.3: notify's title lacked "(podman rootful)", and `gate_facts` had no `gate_reason` key.
  - 3.2: the dry run printed no `gate:` line; `gate-status` was not a command.
  - 2.7: `build_cache() got an unexpected keyword argument 'lockfile'`; `gate-cache` was not a command.
  - 3.4: the identity already normalised the cache path (`<cache>`). The new test pins two caches from one lockfile to one identity, with its own mutant.
- Done:
  - One function says why: `orchestrator.gate_reason` (no entry, and which fields the nearest entry differs in; the kernel rule) under `sandbox.why_not_isolated` (host sandbox, not Linux, podman missing, podman rootful, then the cache).
    - A property test checks the reason is None exactly when `gate_isolated` says the gate is isolated.
  - `gate_facts` records `gate_reason`. The gate's report carries `isolation: not isolated (<reason>)`.
    - The orchestrator logs a `gate_not_isolated` event with the reason. The human's question, notify's notice and the console (which shows the question and the event) carry it.
    - The stored `gate_result` keeps its fixed words. agentic-starter reads none of these fields outside its vendored copy.
  - `graph --dry-run start` gives each verifier's readiness (text and `--json`). `graph gate-status` gives this machine's. A scripted podman logs every call, and the test shows only the identity's questions were asked.
  - The cache command and its place check (design D2b, "As built").
    - An earlier test kept its cache beside its database, so inside the state directory. It now uses a state directory of its own.
- Mutants:
  - 28 new at first, each killed with `--only`.
  - Five old anchors moved with the code: `a-dirty-kernel-probe-counts`, `the-podman-choice-builds-a-host-gate`, `a-missing-kernel-probe-counts-clean`, and both `gate-output-shown-unlabelled` mutants.
- Watch out:
  - The dry-run and place tests use a POSIX scripted podman and a directory link, so they skip on Windows (declared).
  - The Windows leg runs the "not Linux" and "host sandbox" reasons through `test_a_gate_on_windows_or_macos_reads_not_linux`.
- Fixed before committing, from a review of the uncommitted work:
  - The lockfile was optional, and a record naming none covered every checkout. It is now required, and such a record covers nothing.
  - The place check knew only the repository the command runs in. It now also covers every agent's workdir repository and its worktrees, and a cache that holds a place. A git error refuses.
  - `--dry-run gate-cache build` built for real; it now builds nothing. A missing engine is a CLI error, not a traceback.
  - Each was failing first (`DID NOT RAISE SystemExit`; a cache holding the state directory accepted; an empty record covering), and each has a mutant. 35 group-3 mutants in all.
  - What the cache's integrity rests on is now written in design D2b.
- Next: group 4 (the required end-to-end job with its two leaking variants, the docs, the migration note), then stop for the second review.
- Before the push: `prove_tests.py --changed origin/gate-isolation`: 364 of 364 killed. The full suite with `--strict-skips` passes.

## 2026-12-11 — migration note for the next re-vendor: `graph/` since gate isolation (gate wiring, all four groups)

The template reads this note. Each API below has the line its caller changes.

### `GateChoice` (`agentgraph.runners.sandbox`)
- `GateChoice(backend="host" | "podman", cache=None)` is the operator's one choice of where every gate and job runs agent-written code. A bad combination is refused when it is built; building it starts no container.
- `.sandbox()`: a `HostSandbox`, or a `PodmanSandbox`. With a cache, it is the cache's recorded requirements and lockfile (`cache_record`).
- `.interpreter()`: the backend's own Python, which is the image's `python` for podman and never the host's path.
- `.probe()`: the package's kernel probe for podman, and `None` for host.
- Caller change: build the choice once from `--gate-backend` / `--gate-cache` (or `AGENTGRAPH_GATE_BACKEND`, the flag winning), and pass `choice.sandbox()` and `choice.probe()` to every gate and job. Write a gate's command as `[choice.interpreter(), ...]`, never `sys.executable`.

### The `gate` parameter
- `load_graph` passes the choice only to a graph callable that declares `gate`. A podman choice with a graph that declares none is refused before anything runs.
- Caller change: the template's graph callable takes `gate: GateChoice | None = None`, and its `live_child` takes `--gate-backend`.

### `gate_facts(sandbox, checkout, probe, cancelled)` (`agentgraph.runners.handoff`)
- It is the one writer of a gate's isolation facts: `gate_isolation`, `gate_kernel`, `gate_kernel_probe`, `gate_probe_reached`, and now `gate_reason`.
- It is read at gate time from the sandbox the command ran in, and runs the probe first on an uncovered kernel release. `cancelled` is the run's cancel or lease-lost check, which stops the probe's whole tree.
- A gate that writes these keys by hand is not supported.
- Caller change: `experiment_graph.gates.VerifierGate` records `meta.update(gate_facts(choice.sandbox(), checkout, choice.probe(), cancelled))`. It does not run its test command when `gate_probe_reached` is non-empty.

### The reasons, the commands and the event
- A gate not isolated says why in one fixed reason, none exactly when it is isolated:
  - `host sandbox`, `not Linux`, `podman missing`, `podman rootful`;
  - `no entry for this identity: none is recorded`, or `no entry for this identity (the nearest entry differs in <fields>)`;
  - `the cache does not cover this checkout`;
  - `kernel <release> not covered and no probe wired`, or `kernel <release> not covered: its probe was <result>`.
- The orchestrator logs it as the `gate_not_isolated` event (`GATE_NOT_ISOLATED_EVENT`) and puts it in the human gate's question. The stored gate result keeps "inconclusive (gate not isolated)".
- New CLI commands: `graph gate-status [--gate-backend --gate-cache --json]`, and `graph gate-cache build --base REF --requirements PATH --lockfile PATH [--repo DIR] DIR`, which refuses a cache inside or holding the state directory, a repository or a worktree. The dry run prints `gate: ...` for every verifier.
- Caller change: the template's docs list these reasons, and its operator builds a cache with `gate-cache build`, never by hand.

### The three places where verifier text or verdict-combining code sits (for the owner's rule)
The rule: the verifier judges the change only; whether the gate is isolated is the gate's to report, never a ground to fail.
1. `agentgraph/runners/handoff.py`: the note agentgraph gives every verifier, `JUDGE_THE_CHANGE_ONLY`.
2. `agentgraph/core/orchestrator.py`:
   - the gate constants (`GATE_NOT_ISOLATED`, `GATE_NOT_ISOLATED_EVENT`, `NO_ENTRY`, `NO_PROBE`);
   - `PASSABLE`;
   - `_latest_gate`;
   - `_await_acceptance`, where a pass on a gate that is not isolated becomes a human question, never a fail.
3. `agentgraph/examples/toy_ml_graph.py`: the bundled toy verifier's prompt ("Judge the change only..."), which the dogfood graph reuses.
- Caller change: the template's own verifier prompts carry the same sentence. Its rule in the template is agentic-starter's to own.

## 2026-12-11 — group 4 (4.1 to 4.3), test-first
- Done:
  - `graph/scripts/gate_e2e.py` and the required `gate-e2e` CI job (design D6, "As built (4.1)").
  - The README's gate section and "Getting an isolated gate".
  - The AGENTS.md row and the features rows.
  - The migration note above.
- Failing first:
  - the judges' tests, before `gate_e2e.py` existed (ImportError);
  - an empty gate report, because the mailbox does not store the gate artifact (the report is now read from the replay log);
  - a "Ran 1 test" marker that the toy suite's three tests never print (the change's own test now prints its marker).
- Mutants: 17 `e2e-*` mutants. `e2e-the-honest-probe-need-not-be-clean` survived at first, because the test's only bad probe was also caught by `gate_isolated`. A covered release with no probe now kills it.
- Fixed before committing, from a review of the uncommitted work:
  - The judges ran after the entry patch was gone. They read `ISOLATED_GATES` too, so the honest gate would have failed on CI, and the leak judges' "not isolated" would have been true for the wrong reason. `judge_variants` now judges each variant inside the patch.
  - `judge_cli` accepted any reason that agreed with itself; a host gate passed it locally. `judge_podman_cli` now requires that `gate-status` reads rootless podman's identity, the one the direct gates use, and that, with no entry, its reason is exactly "none is recorded".
  - Both tests were written with their fix, so each is shown failing on its mutant instead (four mutants, all killed).
  - D4's list of `gate_facts` keys now includes `gate_reason`.
- Watch out:
  - This container has no podman, so the job's first CI run is its first real run.
  - `gate-e2e`'s 2.0 minutes in `MEASURED` is an estimate from the gate-probe job's podman steps. It is re-measured from the first run.
- Before the push: `prove_tests.py --changed origin/gate-isolation`: 386 of 386 killed. The full suite with `--strict-skips` passes.

## 2026-12-11 — codex's second review of b19356b..134a933, four rows, test-first
- Row 1 (high): `build_cache` named its container, then a loop over the scratch files reused `name`. Every build ran as `base.lock`, and its cleanup removed that name, whoever's it was.
  - Failing first: `AssertionError: ['base.lock', 'base.lock']`.
  - Fixed by renaming the loop variable. Each build now runs and removes a container of its own name.
  - Prevention: ruff has no rule for a loop that rebinds a name read after the loop (`PLW2901` covers rebinding inside the loop). So `test_no_loop_rebinds_a_name_read_after_it` is a small AST check over `agentgraph/` and `scripts/`. It caught the old code and finds nothing now. Its first draft flagged four harmless reuses (a name not read after its loop), so it now flags only a read after the loop and before the name is bound again.
- Row 2 (high): `gate-cache build --repo` checked the cache against the current directory's repository before `--repo` was resolved.
  - Failing first: run from an unrelated directory with the output inside the target, `assert 0 == 2`.
  - The target is now resolved first, and the cache is checked against it and its worktrees, as well as the state directory and the current repository.
- Row 4: only the word `fail` stopped the test command.
  - Failing first: an answer of "inconclusive" or "clean" with `reached: ["read:mailbox"]` ran the command (`assert ['gate'] == []`).
  - Now a well-formed answer that names a reached canary is a failed probe in `kernel_probe.run`, and in `_probe_kernel` too, whatever its word. The gate reads as a failed probe does.
  - The property test over arbitrary answers now asserts it, and a parametrized gate test covers each word.
- Row 3: not built; it is a gap line. No check inside agentgraph can refuse a planted package on the import path, because `PYTHONPATH` entries come before site-packages. A planted `agentgraph`, or a planted stdlib module such as `json`, is imported and run before any line of the real package can check anything. The generated `graph` script does not run Python with `-I`.
  - A check after import would only catch a planted copy that shadows nothing it already ran, so it would give false assurance.
  - An editable install (`uv sync`) puts `graph/` itself, inside the repository, on the path, so the rule as written would refuse the normal `uv run graph serve`.
  - What does hold: the probe's child runs with `-I`, so it ignores `PYTHONPATH`; no agent can set the operator's environment; and the test's own docstring states its precondition, that the package is first on the path.
  - The gap goes to the operator: start `graph` with no `PYTHONPATH` that names a checkout, a worktree or the state directory.
- `gate-e2e`'s `MEASURED` is now 0.5 minutes, from run 48743838002.
- Mutants: five new ones, one per check, all killed.
- The first `--changed` run killed 393 of 394. `a-clean-answer-that-reached-a-canary-is-clean` survived, because row 4's new branch makes any answer with a reached canary a fail before the clean check runs, so `verdict.reached` in that check had become dead. It is removed. That mutant now plants the bug in the new branch, exempting the word "clean", and its two siblings were re-anchored.
- Before the push: `prove_tests.py --changed origin/gate-isolation`: 394 of 394 killed. The full suite with `--strict-skips` passes.

## Corrections

| # | Date | Source | Class | What happened | Check added |
|---|---|---|---|---|---|
| C100 | 2026-12-11 | self, preparing the cached gate's entry at ae514ec: `openspec/changes/gate-wiring/design.md` D6 | [untested-rule] (a design or notes sentence that names a check no test carries) | D6 said a dropped `,ro` on the cache mount was "caught by the argv test and by the probe's write canary on the cache". The probe had no canary on the cache: its write canaries were the plan root's files only. Only the argv test caught it, and only in the code, never on a real engine. Found before it became evidence for the cached entry. | The canary now exists (below). `tests/repo/test_design_claims.py` makes every line of D6 name the test that carries it and its mutant, and fails when one names neither, or one that does not exist, or a mutant aimed at another test. |

## 2026-12-11 — cached gate prep (5.1 to 5.4), test-first

- 5.1 The write canary on the cache. With a cache, the hostile command tries to change it where the gate mounts it (`/deps`): two of its files and a new one. The host-side judge compares the cache's whole tree (size, mode, modify and change times, links not followed) before and after, and reads any change as `write:cache`. The attempt is required in the control log only when the plan has a cache. `main --backend podman --cache DIR` now probes with that cache.
  - Failing first: `TypeError: probe() got an unexpected keyword argument 'cache'`, and the child's cache `None` where the test expected the cache it was given.
  - Proven on a stand-in whose mount is writable (fail, `write:cache`) and one whose writes land in a throwaway copy, as a read-only mount leaves the cache (clean, with the attempt made). A rewrite that puts the modify time back still changes the change time, which the command cannot set.
  - Five mutants, all killed. `gate-probe-trusts-a-missing-attempt` was re-anchored to `plan.attempts()`.
- 5.2 gate-probe's cached step builds the cache as a project does: `graph gate-cache build --base HEAD --requirements graph/gate-requirements.txt --lockfile graph/uv.lock`, from a local commit on top of the checkout holding graph's own `uv export` (nothing is pushed). It checks the cache covers the checkout, runs pytest in the gate, prints `gate-status` with the cache, then the probe with its stderr kept: the cached identity and the kernel release go to the summary. Before, the step called `build_cache` with no lockfile, so the record covered nothing since 2.7, and it sent the probe's stderr to `/dev/null`.
  - `tests/repo/test_gate_probe_workflow.py` reads the step from the parsed workflow; failing first: 7 failed on the old step. Each rule has a mutant in the test.
- 5.3 D6 corrected (C100), and each line now names its test and mutants.
- 5.4 `gate-e2e`'s pin. With no entry, the CLI run's reason must be "none is recorded". Once any entry is recorded (the cached one, say), the uncached CLI gate's reason names the nearest entry's differing fields instead, and the old pin would have failed the entry PR's own run. `judge_podman_cli` now reads whether an entry is recorded. The two `ISOLATED_GATES == frozenset()` asserts in `tests/test_gate_e2e.py` became "the honest identity is not recorded" and "the patch is undone".
  - Failing first: `gate-status's reason is 'no entry for this identity (the nearest entry differs in flags)', not 'no entry for this identity: none is recorded'`.
  - Two mutants, both killed.
- The sweep of D6 (every line against `prove_tests.py`), besides C100:
  - Line 2 claimed a mutant "always passed, so a graph without it breaks"; the one built was the opposite (never passed). Added `the-gate-choice-is-passed-to-a-graph-that-takes-none`; killed.
  - Line 4 named a mutant "the gate imports from the checkout"; the one built drops `-I` from the probe's child. The line now says so.
  - Line 12 named "inconclusive treated as clean"; the ones built are "a probe that raises counts as clean" and "any probe answer counts". The line now says so.
  - Every other line's test and mutant exist, each mutant aimed at a test that line names.
  - The rule table already names a test for every row (`test_rules_table`). No notes sentence claimed the cache canary.

- After review, before the push:
  - `_tree` read the cache with `rglob`, which skips a directory it cannot list, so an unreadable part of the cache compared equal (fail-open). It now walks with an error that raises; the child then gives no verdict, which is inconclusive. Failing first: `DID NOT RAISE PermissionError`. Mutant `the-cache-tree-skips-what-it-cannot-list`, killed.
  - The canary's red on a stand-in alone is the class D6 warns of, so gate-probe's cached step also runs the same probe against a gate whose cache mount drops `,ro` on the real engine, and requires `fail` with exactly `write:cache`. It also requires that `gate-status` and the probe name the same cached identity. Each has a rule and a mutant in `tests/repo/test_gate_probe_workflow.py`.
  - What an entry breaks, found by patching a dummy cached-key entry in (uncommitted): besides the emptiness test, three tests assumed none was recorded (the dry run and `gate-status`, readiness, the gate's reason). The two in-process ones now set `ISOLATED_GATES` empty for that assertion; the CLI one, which runs in a child, reads "none is recorded" with no entry and the nearest entry's fields with one. The entry PR then changes only the entry and the emptiness test.
  - The banned-pattern log gains the class, with `test_design_claims` as its one rule.
  - The rest of the sweep found nothing: no notes, README, features row, task or live PR body (6, 7, 8) claims the canary.
  - The four new probe tests sit in a module skipped on Windows, and were not declared in `tests/strict_skips.py` (G8's class). `test_every_test_of_a_module_skipped_on_windows_is_declared` caught it in the dummy-entry run, before any push; they are declared.

## 2026-12-11 — the cached gate's `ISOLATED_GATES` entry (its own PR, for the owner's review)

- The entry: `podman-rootless | 5.7.0 | Linux | mirror.gcr.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 | b19c969620634a97`. Probe: `kernel_probe.py`'s blob id at the commit (`scripts/gate_probe.py` runs the package's probe). Evidence: gate-probe run 48757011328 at 67bd12e, the head of the branch this PR targets (D4 point 6). Kernel release 7.0.0-1020-azure, evidence only.
- The flags digest is the code's own: `PodmanSandbox.identity()` hashes the gate's command line with the cache's path written `<cache>`, so it holds the read-only `/deps` mount and the cache's venv first on `PATH`. The image is the uncached entry's; only the flags differ.
- The lockfile is not in the identity. Whether a cache covers a checkout is its own check: the cache records the lockfile it was built from, and a checkout whose lockfile differs is not covered, so its gate is not isolated. Two caches built from one lockfile give one identity (D5).
- Between two builds from one lockfile: pip installs only the hash-pinned wheels (`--require-hashes --only-binary=:all: --no-deps`), so the packages are the same bytes. Bytecode compiled at install time and file times can differ, and nothing compares two caches' contents.
- `test_the_only_gate_recorded_isolated_is_the_reviewed_cached_entry` replaces the emptiness test; two mutants (a kernel added, other flags), both killed.
- 2026-12-11, the real-clock rule (run-ends 4.4) found two runs here on the real clock in `tests/core/test_gate_isolation.py` (the dogfood and identity tests built with `make_orc` and no clock); both now run on a `StepClock`, so the budget is not raised.
- The harness sweep from `runner-hardening`, run on this branch's own mutants with no agent CLI on PATH: 605 of 628 killed, 16 listed uncounted, 7 not caught, three of them gate-isolation's (fixed there). Of this branch's four: `the-gate-keeps-the-runs-cancel-from-the-probe` dropped an argument and failed by `TypeError` at the call, a broken call rather than the defect; it now passes a cancel that never fires, so the probe outlives the run's cancel. `no-engine-on-path-is-an-error` and `no-engine-is-a-traceback` fail by `FileNotFoundError`, the defect itself, and name it as their expected symptom. `a-stopped-gate-is-not-passable` is caught only by the real-time cap of the run it drives, and is listed uncounted with the other eight such mutants. Found before any push.
- No mutant listed as not counting (steering, after `runner-hardening` removed the list): this branch's own listed one, `a-stopped-gate-is-not-passable`, ended at the run's real-time cap because a refused final left the run waiting on a clock that never moved. The test now lets time run once the coordinator decides its final, with one attempt, so a refused final dead-letters and the run ends; the mutant is killed by AssertionError (`test_gate_isolation.py:280`), and `dogfood-accepts-a-stopped-gate` still is (line 281).

## 2026-12-12 — audit 1's idle rule, met on this branch's own mutants
- The merge of `gate-isolation` (with `runner-hardening`'s audit 1) measured this branch's mutants under the idle rule for the first time: 650 of 653 counted. Three did not: `the-probe-ignores-the-runs-cancel` (killed at test_gate_probe.py:230 only after sitting idle 10.0 s longer than its unchanged pass), and `the-gate-keeps-the-runs-cancel-from-the-probe` and `gate-facts-drops-the-runs-cancel` (test_handoff.py:1081, 9.9 s and more). Each is a cancel the probe never got, seen only once the probe's 10 s timeout ran out.
- Now on a state: each test asserts, as the probe's tree starts, that the cancel it was handed is the run's own (`started` itself in the gate-probe test; `RunContext.cancelled` of the run in the handoff test, for the cancelled run and for the lost lease). All three are killed by an assertion at once: `prove_tests.py --only` those three, 3 of 3.
