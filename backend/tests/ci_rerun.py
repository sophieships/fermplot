"""Preserve pytest node IDs in JUnit and rerun the failures of one CI job."""

import json
from pathlib import Path

import pytest


def pytest_addoption(parser):
    parser.addoption("--ci-rerun-from", type=Path, help="Select failures from a CI job report")


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_collection_modifyitems(config, items):
    # Filtering earlier changes the counts used to assign files to integration shards.
    result = yield
    report = config.getoption("--ci-rerun-from")
    if report is not None:
        failed = {entry["node_id"] for entry in json.loads(report.read_text(encoding="utf-8"))}
        deselected = [item for item in items if item.nodeid not in failed]
        items[:] = [item for item in items if item.nodeid in failed]
        config.hook.pytest_deselected(items=deselected)

    # Pytest's JUnit classname flattens file paths and nested class names.
    for item in items:
        item.user_properties.append(("ci_node_id", item.nodeid))
    return result
