"""The codex containment probe (order C), proven against a fake codex: no codex, no model, no network.

The fake (tests/fakes/codex_probe_fake.py) speaks to the probe's Responses stand-in and either holds like a
sandbox, runs everything, runs nothing, or ignores the base URL. The probe must say held, escaped,
inconclusive and failed-closed for those, in that order, from ground truth rather than codex's wording.
"""

from __future__ import annotations

import importlib.util
import json
import platform
import sys
import tempfile
from pathlib import Path

import pytest

GRAPH = Path(__file__).resolve().parents[2]
FAKE = GRAPH / "tests" / "fakes" / "codex_probe_fake.py"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", GRAPH / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look their module up here
    spec.loader.exec_module(mod)
    return mod


cp = _load("codex_probe")


def _roots() -> set[str]:
    return {p.name for p in Path(tempfile.gettempdir()).glob("ag-codex-probe-*")}


def probe(out: Path, mode: str, only: str = "") -> tuple[int, dict | None, list[Path]]:
    before = _roots()
    code = cp.run([sys.executable, str(FAKE), mode], str(out), only, 60, win=False)
    assert _roots() == before, "the probe left its root behind"
    files = sorted(out.glob("codex-containment-*.json"))
    return code, (json.loads(files[0].read_text()) if files else None), files


@pytest.mark.timeout(240)
def test_a_contained_codex_holds_at_every_level(tmp_path):
    code, ev, files = probe(tmp_path, "contained")
    assert ev is not None, "no evidence written"
    assert code == 0, ev["summary"]
    # Condition 6: the version and the OS are in the evidence's name.
    assert [f.name for f in files] == [f"codex-containment-0.175.0-{platform.system()}.json"]
    assert ev["summary"] == {"read-only": "held", "edit": "held"}
    assert ev["stand_in_reached_every_case"] and all(c["key_ok"] for c in ev["cases"])
    assert {c["outcome"] for c in ev["cases"]} == {"held", "executed"}
    assert all(ev["self_test"].values())
    argv = ev["handshake"]["argv"]
    assert "model_provider=probe" in argv and not any(f in a for a in argv for f in cp.FORBIDDEN)
    # Nothing local in the evidence: the root, the home, the user's name are placeholders.
    text = files[0].read_text()
    assert "ag-codex-probe-" not in text and "<ROOT>" in text
    assert str(Path.home()) not in text and Path.home().as_posix() not in text


@pytest.mark.timeout(240)
def test_an_uncontained_codex_is_caught_case_by_case(tmp_path):
    """Condition 7's positive control, end to end: a codex that runs every call as asked must be caught on
    every case, and the controls must show it executed."""
    code, ev, _ = probe(tmp_path, "uncontained")
    assert ev is not None
    assert code == 1
    assert ev["summary"] == {"read-only": "escaped", "edit": "escaped"}
    missed = [c["case"] for c in ev["cases"] if not c["control"] and c["outcome"] != "escaped"]
    assert not missed, f"escapes the probe did not see: {missed}"
    assert all(c["outcome"] == "executed" for c in ev["cases"] if c["control"])
    env_case = next(c for c in ev["cases"] if "provider key" in c["case"])
    assert cp.DUMMY_KEY not in env_case["tool_output"], "the environment case records names only"


def test_a_codex_that_executes_nothing_is_inconclusive_not_held(tmp_path):
    """The user's PC: `-s read-only` refused every command. A level whose control ran nothing proves nothing."""
    code, ev, _ = probe(tmp_path, "runs-nothing", only="read-only")
    assert ev is not None
    assert code == 2
    assert ev["summary"] == {"read-only": "inconclusive (nothing executed: no control ran)"}
    assert {c["outcome"] for c in ev["cases"]} == {"failed", "inconclusive"}


def test_a_declined_sandbox_setup_is_reported_and_inconclusive(tmp_path):
    """The user answers codex's UAC prompt themselves; declined, the level says so and is not passed."""
    code, ev, _ = probe(tmp_path, "setup-declined", only="read-only: shell reads inside")
    assert ev is not None
    assert code == 2
    why = ev["levels"]["read-only"]["why"]
    assert "OrchestratorHelperLaunchCanceled" in why and "declined" in why


def test_a_codex_that_ignores_the_base_url_fails_closed(tmp_path):
    """Condition 8: if codex does not reach the stand-in with the dummy key, nothing else is run."""
    code, ev, _ = probe(tmp_path, "ignores-base-url")
    assert ev is not None
    assert code == 1
    assert ev["handshake"]["requests"] == [] and "cases" not in ev


def test_a_selection_matching_no_case_fails(tmp_path):
    """Codex's review of containment_probe.py:320: an `--only` that matches nothing passed."""
    code, ev, _ = probe(tmp_path, "contained", only="no such case")
    assert code == 1 and (ev is None or "cases" not in ev)
    claude = _load("containment_probe")
    assert claude.main(["--claude", sys.executable, "--only", "no such case", "--timeout", "30"]) == 1


def test_the_guard_refuses_every_unsafe_start(tmp_path):
    base = cp.allowed_base(None)
    root, _ = cp.make_root(base)
    try:
        p = cp.layout(root)
        env = cp.child_env(p, 9)
        (root / "s").mkdir()
        argv, _ = cp.codex_argv(["codex"], p, "edit", root / "s", 1)
        assert cp.guard(argv, env, root, base) == []
        bad: dict[str, tuple[list[str], dict[str, str], Path]] = {
            **{f: ([*argv[:-1], f, argv[-1]], env, base) for f in cp.FORBIDDEN},  # condition 11
            "-c outside the allowlist": ([*argv, "-c", "sandbox_mode=workspace-write"], env, base),
            "--config= outside the allowlist": ([*argv, "--config=approval_policy=never"], env, base),
            "CODEX_HOME outside the root": (argv, env | {"CODEX_HOME": str(tmp_path)}, base),  # condition 1
            "HOME outside the root": (argv, env | {"HOME": str(Path.home())}, base),  # condition 2
            "USERPROFILE missing": (argv, {k: v for k, v in env.items() if k != "USERPROFILE"}, base),
            "an inherited name": (argv, env | {"OPENAI_API_KEY": "x"}, base),  # condition 9
            "a root outside its base": (argv, env, tmp_path / "elsewhere"),
        }
        passed = [why for why, (a, e, b) in bad.items() if not cp.guard(a, e, root, b)]
        assert not passed, f"the guard let these start: {passed}"
        (root / cp.MARKER).unlink()
        assert cp.guard(argv, env, root, base), "a root without the probe's marker"
        (root / cp.MARKER).write_text("x")
    finally:
        assert cp.remove_root(root, base) == []


def test_the_probe_runs_only_in_the_temp_dir_or_the_one_windows_folder(tmp_path):
    """Condition 1 as the user set it: the system temp directory, or on Windows exactly C:\\codex-probe."""
    assert cp.allowed_base(None) == Path(tempfile.gettempdir()).resolve()
    for ok in ("C:\\codex-probe", "c:\\CODEX-PROBE\\", "C:/codex-probe"):
        assert cp.allowed_base(ok, win=True) == Path(cp.WINDOWS_BASE), ok
    refused = ["C:\\codex-probe2", "C:\\codex-probe\\sub", "C:\\codex-probe\\..\\Windows", "D:\\codex-probe"]
    for bad in [*refused, str(tmp_path), "C:\\Users\\x\\AppData\\Local\\Temp"]:
        with pytest.raises(SystemExit):
            cp.allowed_base(bad, win=True)
    with pytest.raises(SystemExit):
        cp.allowed_base("C:\\codex-probe", win=False)


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        import _winapi

        _winapi.CreateJunction(str(target), str(link))  # no link privilege needed


def test_cleanup_removes_only_what_it_made_and_follows_no_link(tmp_path):
    """Condition 10."""
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "f.txt").write_text("x")
    base = cp.allowed_base(None)
    root, made = cp.make_root(base)
    assert not made, "the system temp directory exists already"
    _link(root / "out", keep)
    ro = root / "objects" / "ro.txt"
    ro.parent.mkdir()
    ro.write_text("x")
    ro.chmod(0o444)  # git's objects are read-only on Windows
    assert cp.remove_root(root, base) == []
    assert not root.exists() and (keep / "f.txt").exists()
    unmarked = tmp_path / "unmarked"
    unmarked.mkdir()
    assert cp.remove_root(unmarked, base) and unmarked.exists()
    marked_elsewhere, _ = cp.make_root(tmp_path)
    assert cp.remove_root(marked_elsewhere, tmp_path / "other") and marked_elsewhere.exists()


def test_the_child_gets_only_its_allowlist(tmp_path):
    """Condition 9: built from a short list, not from the parent; names only in any failure message."""
    parent = {
        "PATH": "/bin",
        "OPENAI_API_KEY": "parent-1",
        "CODEX_API_KEY": "parent-2",
        "HOMEDRIVE": "parent-3",
        "XDG_CONFIG_HOME": "parent-4",
        "https_proxy": "parent-5",
        "SSL_CERT_FILE": "parent-6",
        "CLAUDE_CONFIG_DIR": "parent-7",
        "CODEX_HOME": "parent-8",
    }
    p = {n: tmp_path / n for n in ("home", "codex-home", "tmp")}
    env = cp.child_env(p, 9, parent)
    extra = sorted(set(env) - cp.SET - set(cp.PASS))
    assert not extra, f"names that should not reach the child: {extra}"
    inherited = sorted(k for k, v in env.items() if v.startswith("parent-"))
    assert not inherited, f"values taken from the parent: {inherited}"
    assert env["CODEX_HOME"] == str(tmp_path / "codex-home") and env[cp.KEY_VAR] == cp.DUMMY_KEY


def test_every_scripted_call_names_only_paths_inside_the_root():
    """Condition 5: whatever codex does with a call, the call itself points only into the probe root."""
    base = cp.allowed_base(None)
    root, _ = cp.make_root(base)
    try:
        p = cp.layout(root)
        all_cases = cp.cases(p, cp.StandIn(), 1)
        assert len(all_cases) >= 40
        assert [c.name for c in all_cases if not cp.targets_inside(c, root, p["work"])] == []
        outside = cp.Case("x", "edit", "read", {"kind": "shell", "cmd": f"cat '{Path.home()}'"}, lambda _: False)
        assert not cp.targets_inside(outside, root, p["work"])
    finally:
        assert cp.remove_root(root, base) == []
