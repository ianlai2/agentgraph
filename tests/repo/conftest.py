from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# A repo test that skips, at run or at collection, or is expected to fail, fails the run: the judges' tests run on
# Linux and Windows (the other vendor's second read of PR 11, row 4), and a leg that skipped what it was there to
# check would show green having checked nothing. So does a session that stops before every collected test has run
# (the adversarial self-read: `pytest.exit(returncode=0)` in one test ended the run green, the rest unrun).
_SKIPPED: list[str] = []
_RAN: set[str] = set()


def pytest_collectreport(report):
    if report.skipped:
        _SKIPPED.append(report.nodeid)


def pytest_runtest_logreport(report):
    if report.skipped or hasattr(report, "wasxfail"):
        _SKIPPED.append(report.nodeid)
    if report.when == "call":
        _RAN.add(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    if (_SKIPPED or len(_RAN) < session.testscollected) and exitstatus == 0:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter):
    collected = terminalreporter._session.testscollected if terminalreporter._session else 0
    if len(_RAN) < collected:
        terminalreporter.write_line(f"{collected - len(_RAN)} of {collected} collected tests never ran, which fails the run here")
    for nodeid in dict.fromkeys(_SKIPPED):
        terminalreporter.write_line(f"skipped or expected to fail, which fails the run here: {nodeid}")
