from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# A repo test that skips, at run or at collection, or is expected to fail, fails the run: the judges' tests run on
# Linux and Windows (the other vendor's second read of PR 11, row 4), and a leg that skipped what it was there to
# check would show green having checked nothing.
_SKIPPED: list[str] = []


def pytest_collectreport(report):
    if report.skipped:
        _SKIPPED.append(report.nodeid)


def pytest_runtest_logreport(report):
    if report.skipped or hasattr(report, "wasxfail"):
        _SKIPPED.append(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    if _SKIPPED and exitstatus == 0:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter):
    for nodeid in dict.fromkeys(_SKIPPED):
        terminalreporter.write_line(f"skipped or expected to fail, which fails the run here: {nodeid}")
