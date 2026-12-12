## Context

Gate isolation (PR 6) gives `VerifierHandoff(sandbox=..., kernel_probe=...)`, the rootless podman backend (`PodmanSandbox`), the dependency cache (`build_cache`), the identity check at gate time, and the kernel rule. On a release the entry's evidence does not cover, a gate counts only if a probe ran first in the same job and was clean. PR 7 records the first entry: the uncached rootless podman gate on kernel `7.0.0-1018-aws`. All of it is reachable only from Python. The CLI, the example graph and the template build the host sandbox and wire no probe. This change is the wiring, plus the reports that say why a gate is not isolated.

## Goals / Non-Goals

Goals:
- One choice, made once per process, decides the sandbox of every gate and every sandboxed job of a run, and whether the kernel probe is wired.
- A gate that cannot be isolated says the one reason, before the run (dry run, `gate-status`) and in its verdict.
- A vendoring project uses the same choice and the same helper, so its gates are judged by the code that judges ours.

Non-goals: new backends, new entries, any change to what the human gate decides.

## Decisions

### D1. The choice: `--gate-backend`, one `GateChoice`, handed to the graph

- Flags on `start` and `serve` (shared with `--allow-full`): `--gate-backend {host,podman}`, default `host`, also read from `AGENTGRAPH_GATE_BACKEND` with the flag winning; and `--gate-cache DIR`, accepted only with `podman`.
- `agentgraph.runners.sandbox.GateChoice(backend, cache)` builds the sandbox (`sandbox()`) and the probe (`probe()`, `None` for `host`). It is built once in `cli.validated`, and a bad combination is a `CliError` before anything runs: `--gate-cache` with `host`, a cache directory that does not exist, or a name outside the list.
- `load_graph` passes it to a graph callable whose signature has a `gate` parameter (`fn(gate=choice)`). With the default `host`, a callable without one is called as today.
- An explicit choice fails closed. If `podman` was chosen (by the flag or the environment) and the graph callable does not declare `gate`, `start` and `serve` refuse before anything runs: "--gate-backend podman was chosen, but graph <spec> does not take a `gate`, so its gates would run in the host sandbox". Running a host gate the user did not ask for, and saying so only in a dry run, is the wrong default. Choosing `podman` on a machine where it cannot be isolated still starts (open question below), and every gate reads inconclusive.
- Choosing `podman` needs `--allow-full`, as any gate does. It does not replace that opt-in: the sandbox contains agent code, but the operator still chooses to run it.
- `AGENTGRAPH_GATE_BACKEND` is read by the CLI only, once, when `start` or `serve` builds the choice. No other code reads it. `child_env` never carries it (it is not on the allowlist), and no node's action can set it: a node's environment is built from the allowlist, never from the orchestrator's own.
- Logged choice: no global or module-level default. A process can hold two graphs with different choices, and a test can build either without patching.

### D2. Where the kernel probe runs, and what each outcome reports

- The probe is `gate_probe.probe` moved to `agentgraph.runners.kernel_probe`, and the gate calls `run(sandbox, root, cancelled) -> Verdict`. It runs the whole probe, every canary class, in a child process started from the package (`python -I -m agentgraph.runners.kernel_probe`), so the variables the probe sets (the canary, the proxy) never reach agents the orchestrator runs at the same time. The child runs as a managed process tree (`procs.run_tree`) given the run's cancellation, so a cancelled run, a lost lease or its timeout kills it and every descendant (codex review of b19356b, row 1). The child names the identity it probed; one that is not the gate's, or an answer that is not a verdict, is inconclusive. One rule for the answer (row 3): clean only when the child exits 0 and answers clean with nothing reached and no reason; every other answer is not clean. Its root is a fresh directory under the system temp area, never inside a checkout: short, as the engine canary is a unix socket (built in group 1 and 2, accepted by steering). The script keeps its CLI and its CI use by importing it.
- `GateChoice.probe()` returns it for `podman`. `VerifierHandoff._gate` already calls it only when the identity is an entry and the release is not one the entry lists. A covered release skips it, and a non-entry identity never runs it.
- It runs for every gate on an uncovered release. Logged choice: no cache of a clean result across gates. The kernel rule says "in the same job", and a cached clean result would let one gate's probe vouch for a later gate on a sandbox that may have changed. Cost: measured on the hosted runner first (task 1.3), and a cache across gates is its own proposal if the cost is too high.
- Outcomes, all recorded in the run record's `gate_kernel_probe` and the verdict's `gate` artifact:
  - `clean`: the gate is isolated if the identity matched.
  - `fail` (a canary was reached): the backend leaks on this kernel. The test command does not run, the gate reads "inconclusive (gate not isolated: kernel probe reached <canaries>)", and an event `gate_probe_failed` names them, so `notify` reports it. Not running agent code in a sandbox shown to leak is the conservative side. The human gate still decides the run, as for any non-isolated gate.
  - `inconclusive`, raised, or unknown: the test command runs as it does today, and the gate reads "inconclusive (gate not isolated: kernel probe inconclusive: <why>)".
  - `not run (no probe)`: as today, for a graph that wired none.
- No outcome is a pass by itself. Only `clean` together with an entry's identity makes one.

### D2a. Trusted code only

The probe (`agentgraph.runners.kernel_probe`) and `gate_facts` are imported by the orchestrator's process from its own installed package, before any checkout exists. Nothing on the gate path imports from, or adds to `sys.path`, the checkout under test, the implementer's worktree, or any path an implementer's edit rules reach. The probe's canary root is a fresh directory under the system temp area, never inside a checkout, and its child runs with `-I`, so neither its working directory nor `PYTHONPATH` can put a planted copy first. A test plants `agentgraph/runners/kernel_probe.py` (reporting `clean`) and `gate_facts` in the checkout and in the implementer's worktree, starts a fresh orchestrator process as the `graph` entry point starts (working directory in the worktree, a `PYTHONPATH` naming it in what its children inherit), and checks that it and the probe's child use the trusted ones (codex review of b19356b, row 4). A planted package first on the operator's own import path replaces agentgraph in any Python process; no code in the package can refuse that, and no agent can set it. `tests/test_gate_reads.py`'s listing covers the probe's reads too.

A gate command names the gate's own interpreter: `GateChoice.interpreter()` is the image's `python` (on the image's PATH, the cache's venv first) for podman and the host's for the host gate; the bundled graphs build their commands from it (codex review of b19356b, row 2). CI's gate-probe job runs the toy graph's own podman command in the image, on a passing and a failing test.

### D2b. The cache, from the approved base

- Who builds it: the operator, with `build_cache` (exposed as `graph gate-cache build --base <ref> DIR`), from the lockfile read at the approved base ref through git (`base_file`), never from a working tree. Its build runs in a container of its own, as gate isolation's 2.4 has it.
- Where it lives: outside the repository, every worktree and the state directory. `--gate-cache` (and `gate-cache build`) refuse a path inside any of them, resolved through links first.
- How the gate sees it: mounted read-only at `/deps` (`type=bind,...,ro`). The gate's other mounts stay as they are.
- Coverage: a checkout whose lockfile differs from the cache's base lockfile reads "inconclusive (gate not isolated: the cache does not cover this checkout)". The test command still runs, as today.
- As built (group 3): `graph gate-cache build --base REF --requirements PATH --lockfile PATH [--repo DIR] DIR` (`--dry-run` builds nothing). agentgraph does not call `uv`, so the hash-pinned requirements are a file committed at the base (for a uv project, the output of `uv export --frozen`), read through git like the lockfile. The build records three files in the cache: `requirements.txt`, `lockfile` (the lockfile's path) and `base.lock` (its bytes at the base). `GateChoice.sandbox()` reads them back (`cache_record`); a directory with no record, or a record that names no lockfile, covers nothing.
- The place check: both commands, and `--gate-cache`, resolve the path through links. They refuse a cache that is inside, or holds, any of these: the state directory; the repository the command runs in; every agent's workdir and its repository; each of those repositories' worktrees (`git worktree list`). Any git failure other than "not a git repository" refuses instead of skipping the check. The resolved path is mounted read-only.
- What this rests on: on the CLI path the base's requirements are the cache's own record, so `covers` compares the cache with itself and checks only the checkout's lockfile against the recorded base lockfile. That the cache holds what the base names rests on the place check, the read-only mount, and the build reading the base ref. Passing the base's requirements in from outside the cache (as the Python API allows) is left to a vendoring project.

### D3. Saying why: dry run, `gate-status` and the verdict

- One function, `sandbox.gate_readiness(choice, checkout=None) -> Readiness(identity, entry, kernel, covered, probe_wired, reason)`, where `reason` is `None` only when the gate can be isolated here. The reasons are fixed strings, tested one by one:
  - `host sandbox` (the default, or a graph that ignores the choice);
  - `not Linux` (Windows and macOS);
  - `podman missing`;
  - `podman rootful`;
  - `no entry for this identity`, naming the field that differs from the nearest entry: version, image, flags or OS;
  - `the cache does not cover this checkout`;
  - `kernel <release> not covered and no probe wired`.
- `graph --dry-run start` prints it per verifier node, and in `--json`. `graph gate-status [--gate-backend ...] [--json]` prints it for this machine without a graph. Neither runs a container: the identity's own calls (`podman version`, `podman info`, `podman image exists`) are all they make.
- The verdict's `gate` artifact gains the same reason on a non-isolated gate. Today it reads only "inconclusive (gate not isolated)".

### D4. What a vendoring project (the template) does

- **To get an isolated gate:**
  - Linux with rootless podman at the entry's version.
  - The entry's image pulled by digest (`podman pull <IMAGE>`; the gate never pulls).
  - Its gates and jobs built from one `GateChoice`.
  - A kernel release the entry lists, or the probe wired through the choice (the default for `podman`).
  - Its test command runnable in the entry's image: the uncached entry has the standard library only, so `python -m unittest` works and `pytest` needs a cached entry.
- **Its own gates** (`experiment_graph.gates.VerifierGate` runs its checks itself, not through `VerifierHandoff`) record their facts with `gate_facts(sandbox, checkout, probe, cancelled) -> {"gate_isolation", "gate_kernel", "gate_kernel_probe", "gate_probe_reached", "gate_reason"}` (`gate_probe_reached` names the canaries a failed probe reached, for the `gate_probe_failed` event, and such a gate does not run its test command; `gate_reason`, added in group 3, is the one fixed reason the gate is not isolated, none when it is). That helper is the one `VerifierHandoff._gate` uses, read at gate time from the sandbox the command ran in. A gate that writes these keys by hand is not supported: a test in this repo pins that `_gate` and `gate_facts` agree, and the migration note says so.
- **Where it cannot** (Windows, macOS, no podman, a rootful engine, a different version, image or flags, a cache with no entry): every passing gate reads "inconclusive (gate not isolated: <reason>)", the run waits for the human gate, and an accept ends it `accepted`, never `done`. It is never a pass, and nothing in the template can make one: the identity is read from the sandbox, never from the agent's runner (gate isolation's rule).
- **The template's own change** (in agentic-starter, after the re-vendor): its `live_child` takes `--gate-backend`, its graph declares `gate`, and its `VerifierGate` and `ExperimentJob` take the choice's sandbox. This change only fixes the contract they rely on.

### D5. The cached identity

The cached gate's flags digest differs from the uncached one's (the `/deps` mount), so PR 7's entry does not cover it. This change does not add an entry. It makes the cached identity stable: the cache path is already normalised to `<cache>`, and this change adds a test that two caches built from one lockfile give one identity. The cached entry is then proposed like the first, in its own PR.

### D6. Tests and mutants (test-first)

Each test is written and seen failing before its code, and each has a named mutant in `prove_tests.py`. Each line names the test that carries it and its mutants, and `tests/repo/test_design_claims.py` fails when one names no test or mutant, or one that does not exist:
- the flag's default, the environment fallback, the flag winning, and the refused combinations (mutants: `--gate-cache` accepted with `host`; the variable winning over the flag) (`test:graph/tests/runners/test_sandbox.py::test_a_gate_choice_builds_its_sandbox_and_probe_and_refuses_a_bad_combination`; `test:graph/tests/cli/test_commands.py::test_the_gate_backend_is_chosen_by_flag_or_environment_and_handed_to_a_graph_that_takes_it`; `mutant:a-cache-with-the-host-gate-is-taken`; `mutant:the-gate-variable-wins-over-the-flag`);
- `load_graph` passes the choice only to a callable that declares `gate` (mutants: always passed, so a graph without it breaks; never passed) (`test:graph/tests/cli/test_commands.py::test_the_gate_backend_is_chosen_by_flag_or_environment_and_handed_to_a_graph_that_takes_it`; `mutant:the-gate-choice-is-passed-to-a-graph-that-takes-none`; `mutant:the-graph-never-gets-the-gate-choice`);
- `podman` chosen, by the flag and by the environment, with a graph that does not declare `gate`: `start` and `serve` refuse (mutant: the host sandbox is kept silently) (`test:graph/tests/cli/test_commands.py::test_an_explicit_podman_choice_with_a_graph_that_takes_no_gate_is_refused`; `mutant:podman-runs-a-graph-that-takes-no-gate-on-the-host`);
- the probe and `gate_facts` come from the trusted package when the checkout and the implementer's worktree carry their own clean-reporting copies (mutant: the probe's child started without `-I`, so it imports a planted copy) (`test:graph/tests/runners/test_handoff.py::test_the_kernel_probe_comes_from_the_trusted_package_never_a_planted_copy`; `mutant:the-gate-runs-a-planted-probe`);
- `--gate-cache` inside the repository, a worktree or the state directory is refused, through a link too (mutants: the path check removed; the link not followed) (`test:graph/tests/cli/test_gate_cache.py::test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too`; `mutant:a-cache-anywhere-is-accepted`; `mutant:the-cache-check-follows-no-link`);
- the cache is mounted read-only (mutant: `,ro` dropped from the mount, caught by the argv test); on the hosted runner the probe's write canary on the cache catches a writable mount, its judge proven on a stand-in whose mount is writable (mutants: a change to the cache not judged; never attempted) (`test:graph/tests/runners/test_sandbox.py::test_a_gate_with_a_cache_mounts_it_read_only_and_finds_its_tools_first`; `test:graph/tests/runners/test_gate_probe.py::test_a_cache_the_gate_can_write_is_a_reached_canary`; `mutant:cache-is-writable-in-the-gate`; `mutant:the-cache-canary-is-not-judged`; `mutant:the-cache-canary-is-not-attempted`);
- a checkout whose lockfile differs from the cache's reads "the cache does not cover this checkout" (mutants: a differing lockfile covered; the reason not named) (`test:graph/tests/runners/test_sandbox.py::test_the_cache_records_the_base_lockfile_and_a_differing_checkout_is_not_covered`; `test:graph/tests/runners/test_sandbox.py::test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here`; `mutant:a-differing-lockfile-is-covered`; `mutant:a-cache-that-does-not-cover-is-not-named`);
- `AGENTGRAPH_GATE_BACKEND` is absent from `child_env`, even when set in the orchestrator's environment (mutant: the name added to the allowlist) (`test:graph/tests/runners/test_env.py::test_the_gate_backend_variable_never_reaches_a_child`; `mutant:the-gate-backend-reaches-a-child`);
- the bundled graph's verifiers use the choice's sandbox (mutant: the host sandbox kept) (`test:graph/tests/runners/test_toy_graph.py::test_the_bundled_graphs_take_the_gate_choice_for_every_verifier`; `mutant:the-toy-verifier-ignores-the-gate-choice`; `mutant:the-dogfood-graph-drops-the-gate-choice`);
- `GateChoice("podman").probe()` is wired and `GateChoice("host").probe()` is `None` (mutant: no probe for podman) (`test:graph/tests/runners/test_sandbox.py::test_a_gate_choice_builds_its_sandbox_and_probe_and_refuses_a_bad_combination`; `mutant:the-podman-choice-wires-no-probe`);
- a probe that reaches a canary stops the test command and reads "kernel probe reached …" (mutants: the command runs anyway; the result reads as a pass) (`test:graph/tests/runners/test_handoff.py::test_a_kernel_probe_that_reached_a_canary_stops_the_test_command`; `test:graph/tests/core/test_gate_isolation.py::test_a_gate_whose_kernel_probe_reached_a_canary_waits_for_the_human_saying_nothing_was_tested`; `mutant:a-failed-kernel-probe-still-runs-the-test-command`; `mutant:a-stopped-gate-is-not-passable`);
- an inconclusive or raising probe runs the command and never passes (mutants: a probe that raises counts as clean; any probe answer counts) (`test:graph/tests/runners/test_handoff.py::test_on_a_kernel_no_clean_probe_covered_the_probe_runs_first_in_the_same_job`; `test:graph/tests/core/test_gate_isolation.py::test_an_entry_covers_a_kernel_by_its_evidence_or_by_a_clean_probe_in_the_same_job`; `mutant:a-broken-kernel-probe-counts-clean`; `mutant:a-dirty-kernel-probe-counts`);
- each `Readiness` reason, on a scripted podman (`_call` stubbed), Windows and macOS included (mutant per reason: the check removed) (`test:graph/tests/runners/test_sandbox.py::test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here`; `test:graph/tests/runners/test_sandbox.py::test_a_gate_on_windows_or_macos_reads_not_linux`; `mutant:a-missing-podman-is-not-named`; `mutant:a-rootful-podman-is-not-named`; `mutant:a-cache-that-does-not-cover-is-not-named`; `mutant:a-gate-off-linux-is-not-named`; `mutant:a-host-gate-gives-no-reason`);
- `gate-status` and dry run start no container (mutant: a `podman run` in the readiness path, caught by the stub) (`test:graph/tests/runners/test_sandbox.py::test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here`; `test:graph/tests/cli/test_commands.py::test_the_dry_run_and_gate_status_say_why_each_gate_is_not_isolated_and_start_no_container`; `mutant:readiness-starts-a-container`; `mutant:gate-status-starts-a-container`);
- `gate_facts` and `_gate` record the same three keys for the same sandbox (mutant: `_gate` writes its own) (`test:graph/tests/runners/test_handoff.py::test_gate_facts_is_the_one_writer_of_a_gates_isolation_facts`; `mutant:the-verifier-writes-a-gate-fact-of-its-own`);
- the probe in the package finds every canary the script found (the script's mutants re-pointed at the package) (`test:graph/tests/runners/test_gate_probe.py::test_a_missing_control_or_attempt_is_inconclusive_never_clean`; `test:graph/tests/runners/test_gate_probe.py::test_the_script_runs_the_packages_probe`; `mutant:gate-probe-trusts-a-missing-attempt`);
- two caches from one lockfile give one identity (mutant: the cache's path kept in the identity) (`test:graph/tests/runners/test_sandbox.py::test_two_caches_built_from_one_lockfile_give_one_identity`; `mutant:two-caches-give-two-identities`).

On the hosted runner, a required job (not a measurement), because a path proven only against its stand-in is the failure class this project keeps meeting:
- It runs one gate through `graph start --gate-backend podman` with the scripted graph and a real test command. It reads back from the run record and the verdict:
  - the identity, which must equal the entry's key;
  - the probe result (`clean`, or skipped on a covered kernel);
  - the gate artifact's reason (none when isolated);
  - the test command's result, read back from the gate's output (exit code and a marker line it prints).
- Its failing variant runs the same gate with a deliberately leaking flag. A test-only `PodmanSandbox` subclass adds a host mount, which changes the identity, and must read "inconclusive (gate not isolated: no entry for this identity: flags)". A second variant keeps the probe honest: in the same job, a pytest on the runner patches an entry in for a leaking sandbox's identity, in-process only (no CLI flag or variable can add an entry), and its probe must read "reached" and its test command must not run. The job fails unless both variants read not isolated, so the end-to-end check can fail.
- As built (4.1): the `gate-e2e` job in `ci.yml` runs `graph/scripts/gate_e2e.py`, whose judges are proven by `tests/test_gate_e2e.py` and their mutants. It differs from the plan above in these ways:
  - A script stands in for "a pytest on the runner". It patches the entry in its own process only, never through a flag or a variable.
  - Phase 1 goes through the CLI (`graph start --gate-backend podman`, then `graph serve`) with the scripted toy graph. With no entry on this branch it must stop for the human. Its `gate_not_isolated` event must equal the reason `graph gate-status --json` gives, and the test command must have run. The run record keeps no identity, so the identity is read through `gate-status`. With no entry, the probe never runs on the CLI path.
  - The gate's report is read from the scripted verifier's replay log (what agentgraph showed it), because the mailbox does not store the gate artifact. The test command counts as run only from agentgraph's `exit 0` line and a marker line that the change's own test prints.
  - Phase 2 calls `VerifierHandoff` directly with an entry for the honest identity that covers no kernel release, so the package's kernel probe must run. Three gates are judged:
    - the honest gate must read isolated with a clean probe;
    - a leaking engine must be caught by the probe and run no test;
    - a leaking flag must read "no entry for this identity (the nearest entry differs in flags)".
  - The leak is made at the engine by a `podman` wrapper first on `PATH`, which turns `--network none` into the host's network. A `PodmanSandbox` subclass cannot do it, because the kernel probe's child builds a stock `PodmanSandbox`. The wrapper leaves the identity unchanged, and the job checks that it does.
- Gap (codex's second review, row 3): the operator's import path. A `PYTHONPATH` entry comes before site-packages, so a planted `agentgraph`, or a planted stdlib module, runs before any check in the package could refuse it. The generated `graph` script does not use `-I`. Only the operator's environment closes this: start `graph` with no `PYTHONPATH` that names a checkout, a worktree or the state directory. The probe's child does use `-I`, and no agent can set the operator's environment.
- Not tested: a real pytest in the gate (the uncached image has the standard library only, so the change's test is `unittest`); the cached gate end to end through the CLI (gate-probe's cached step builds a cache with `graph gate-cache build` and probes the cached gate, its write canary on the cache included, but runs no graph); a probe that leaks on the CLI path, since with no entry it does not run there.

## Risks / Trade-offs

- A probe per gate adds the probe's cost to every gate on an uncovered kernel. It is measured first. The alternative (trusting an earlier probe) weakens the kernel rule.
- Not running the test command after a dirty probe means the verifier sees no test output on that machine. The human gate decides with the probe's report instead. Running agent code in a sandbox shown to leak is the worse side.
- The reasons are fixed strings, so a new failure mode needs a new reason and a test. Until then it reads as the nearest existing reason or "no entry for this identity", which is still not a pass.
- The template's gates can only be as good as their use of `gate_facts`. The re-vendor note and the template's own change carry that. This repo cannot test the template's code.

## Open questions (conservative choice logged)

- A probe subset ("short probe") to cut the cost: not defined, so the whole probe runs. A subset needs evidence that it finds what the whole probe finds.
- Whether `serve` should refuse to start when `podman` is chosen but cannot be isolated here. Logged choice: no. It starts, prints the reason once, and every gate reads inconclusive. A refusal would stop runs that the human gate can still decide.
- Whether `--gate-backend podman` should become the default on Linux once an entry exists. Logged choice: no, not in this change. The default stays `host` until the owner decides.
