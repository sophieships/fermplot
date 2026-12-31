"""Pytest plugin: report how often each worker built and restored each starting state."""

from collections import Counter

_events = []


def pytest_runtest_logreport(report):
    if report.when == "teardown":
        _events.extend(value for name, value in report.user_properties if name == "starting_state")


def pytest_terminal_summary(terminalreporter):
    """List the counts, seconds and database size of a run that asks for ``--durations``."""
    if not _events or terminalreporter.config.option.durations is None:
        return
    terminalreporter.section("starting states")
    for key in sorted({(name, event) for name, event, *_ in _events}):
        workers, seconds, sizes = zip(
            *(row[2:] for row in _events if (row[0], row[1]) == key), strict=True
        )
        counts = ", ".join(
            f"{worker} {count}" for worker, count in sorted(Counter(workers).items())
        )
        measured = f" in {sum(seconds):.1f} s" if any(seconds) else ""
        stored = f", {max(sizes) / 1e6:.0f} MB each" if any(sizes) else ""
        terminalreporter.write_line(
            f"{key[0]}: {key[1]} {len(workers)}{measured}{stored} ({counts})"
        )
