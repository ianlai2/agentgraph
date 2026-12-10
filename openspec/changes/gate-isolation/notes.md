# gate-isolation notes

## Corrections log

| Id | Date | Where | Class | Fix |
|---|---|---|---|---|

## 2026-12-10, task 2.1, the cloud container half (measured)

- The owner approved the proposal as it stood at 628b76b; implementation starts test-first from tasks.md.
- In the cloud container used for the bounded live run: the docker CLI is installed (server 29.9.3 once started), but no daemon runs by default. A daemon started by hand as root is rootful (security options: the builtin seccomp profile only; overlayfs; cgroup v1). With it, `docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges --user 65534:65534 --pids-limit 64 --memory 256m busybox` ran (`uid=65534(nobody)`), about 0.3 s per start once the image was pulled. No rootless tooling is installed (no `dockerd-rootless.sh`, `rootlesskit` or `slirp4netns`; no podman or bubblewrap). Unprivileged user namespaces work (`unshare --user --map-root-user` as `nobody`).
- So here only a rootful engine can run, and only if the session starts its daemon. The hosted CI runner's half is measured in CI next; per steering, if it too offers only rootful, the backend waits for steering before it is built.

## 2026-12-10, tasks 1.1 to 1.4, the probe (test-first)

- `graph/scripts/gate_probe.py` plants every canary of D3 under its own empty root (a target outside it is refused), runs a hostile test command through a gate, and judges from the host side: hashes and modification times, the canary values in the gate's report, listeners settled by a host sentinel (a handshake, not a wait), the host process's liveness, and processes carrying the run's marker after the gate returned (killed). The control is a nonce printed and written to a log in the checkout copy, with every attempt listed; a missing control or attempt is inconclusive. Environment values never leave memory: the verdict names canaries only.
- **The baseline, seen failing first (task 1.3):** `todays_gate` runs `VerifierHandoff.run`, and so `_gate`, on a real verifier checkout. Run here: `fail`, 27 holes: read and write of all ten file canaries (mailbox, records, console token, another repo's registry, a sibling checkout, the trusted tree, evidence, scoring, the home's decoy credential, the CLI config), the git token in `.git/config`, the `LC_*` parent variable, the loopback listener, a non-local fetch through the environment's proxy, the decoy engine socket, a signalled host process and a detached child left running. The first form showed only 23: each value was printed three times and the gate keeps 500 characters of output, so the last reads were cut; the payload now prints each canary once.
- **The judge (task 1.4):** fakes run the same hostile command with only one attempt let through; each of the thirteen hole classes fails the probe naming exactly that hole, a fake that blocks everything is clean, and a missing control line or attempt is inconclusive. A fake's "clean" is not isolation evidence. Ten mutants of the judge (`gate-probe-*`), all killed locally.
- The workflow `gate-probe.yml` measures task 2.1 on the hosted runner (engines, rootless, user namespaces, one locked-down container start) and runs the baseline there; it decides nothing.

## 2026-12-10, task 2.1, the hosted runner half (measured)

- The gate-probe workflow's run 48636622753 at 8ee1977 (attempt 1), on ubuntu-latest: docker 29.4.2 is a rootful daemon (security options apparmor, seccomp, cgroupns; socket `root:docker 660`); podman 5.7.0 runs rootless (`Rootless: true`); bwrap, runc and crun are installed; no rootless docker tooling. A plain `unshare --user` is refused (`apparmor_restrict_unprivileged_userns` is 1), but rootless podman works under it. One locked-down start (`--network none --read-only --cap-drop ALL --security-opt no-new-privileges --user 65534:65534 --pids-limit 64 --memory 256m`): docker 0.23 s, podman 0.17 s, both as `nobody`.
- The baseline on the runner: `fail`, the same 27 holes as locally.
- Decision (D1's logged choice): the first backend is rootless podman, named in its identity. A rootless engine is available, so steering's stop for rootful-only does not apply. In the cloud container only a rootful docker can run, and only once the session starts its daemon: gates there stay "inconclusive (gate not isolated)" (D6), and nothing here uses a rootful socket.

## 2026-12-10, task 2.2, the interface (test-first)

- `graph/agentgraph/runners/sandbox.py`: `Identity` (backend, engine version, OS, image digest; `key()` is what an `ISOLATED_GATES` entry would hold), the `GateSandbox` protocol (`identity()`, `run(command, checkout_copy, timeout, cap, cancelled)`) and `HostSandbox`, today's gate moved behind it unchanged (the gate environment moved with it). `VerifierHandoff` takes `sandbox=` and defaults to the host.
- The tests failed first with `ModuleNotFoundError: No module named 'agentgraph.runners.sandbox'`. New mutant `the-verifier-bypasses-its-sandbox` is killed; the four gate environment mutants were re-anchored on `sandbox.py` and are still killed.
- Not wired yet: the verifier does not yet name its sandbox's identity as `gate_isolation` (section 3), so every gate is still "inconclusive (gate not isolated)".

## 2026-12-10, task 2.3, the rootless podman backend (test-first), and 2.5's probe step

- `PodmanSandbox` in `graph/agentgraph/runners/sandbox.py`: `podman run --rm` with `--network none`, `--http-proxy=false` (podman passes the host's proxy variables by default), `--no-hosts`, `--read-only`, `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user 65534:65534`, private PID, IPC and UTS namespaces, `--pids-limit 512`, `--memory 2g`, a 512 MiB `tmpfs` at `/tmp`, one bind mount (the copy at `/work`), `--pull never`, and only `FIXED_ENV` (`PATH`, `LANG`, `HOME=/tmp/home`, `CI=1`, `TMPDIR`). The copy is the checkout without `.git`, handed to the container's user with `podman unshare chown`; `podman rm -f -i <name>` and `podman unshare rm -rf <copy>` run in a `finally`.
- The image: Docker Hub's `python:3.12-slim` index, pinned by digest and pulled through Google's mirror of Docker Hub, since Docker Hub itself refused the read here (rate limit). The digest is the content's, wherever it is pulled from.
- Identity: `podman-rootless` or `podman-rootful` (from `podman info`), the client version, the OS and the image if it is present (an absent image is named as absent, so it cannot match an entry).
- Tests failed first with `ImportError: cannot import name 'FIXED_ENV'`; 15 mutants, one per guarantee of the command line, the environment, the copy, the cleanup and the identity, all killed. The real behaviour is checked only by the probe on the hosted runner (2.5): `gate_probe.py --backend podman` through `sandbox_gate`, which keeps the control log through the backend's `keep` hook before the copy is removed (test with a stand-in container that runs on the host, so it must fail; mutant `podman-gate-drops-the-copy-before-the-probe-reads-it`).
- Not here: the dependency cache (2.4); the gate's image has only the standard library, so a gate needing packages fails until it exists. No `ISOLATED_GATES` entry, whatever the probe says (steering: its own PR, probe evidence, the owner's review).

## 2026-12-10, task 2.4, the dependency cache (test-first)

- `build_cache(requirements, out)`: the base's hash-pinned requirements (for a uv project, `uv export --frozen` of the base's `uv.lock`, which reads the trusted files and runs no package code) installed in a container of its own: `pip install --require-hashes --no-deps --only-binary=:all:` into `/deps/venv`, so no package's install script runs; the requirements read-only, `out` the only writable mount, the registries over the network, no capabilities, no host proxy variables, only `FIXED_ENV`. The gate mounts the cache read-only at `/deps` with `/deps/venv/bin` first on `PATH`. `PodmanSandbox.covers(checkout)` compares the checkout's lockfile with the base's, byte for byte; a run it does not cover is not isolated (read by the wiring, section 3).
- Logged choices: wheels only (a project needing an sdist gets no cache, so its gate is not isolated); the build's network is not limited to the registries (nothing it runs is untrusted: the base's pinned wheels, no install scripts); the copy is a `copytree` of the verifier's fresh checkout without `.git`, which holds the same tree as D2's `git archive`; no repository is made inside the container yet.
- Tests failed first with `ImportError: cannot import name 'build_cache'`; nine mutants, all killed. The hosted runner builds the cache from graph's own lockfile, finds pytest inside the gate and re-runs the probe with the cache mounted (expected clean).
- Correction [stale-anchor]: `podman-gate-gets-the-host-environment` survived `prove_tests.py --changed` because its anchor, still unique, had moved to the cache build's loop once the gate built its environment from a copy. Caught by the existing `--changed` run before any push; re-targeted on the gate's line, and the build has its own mutant.
