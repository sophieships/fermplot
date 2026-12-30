"""Preserve pytest node IDs and lost workers in JUnit and rerun the failures of one CI job."""

import json
from pathlib import Path

import pytest
from _pytest.junitxml import xml_key


def pytest_addoption(parser):
    parser.addoption("--ci-rerun-from", type=Path, help="Select failures from a CI job report")


def pytest_collection_modifyitems(config, items):
    report = config.getoption("--ci-rerun-from")
    if report is not None:
        failed = {entry["node_id"] for entry in json.loads(report.read_text(encoding="utf-8"))}
        deselected = [item for item in items if item.nodeid not in failed]
        items[:] = [item for item in items if item.nodeid in failed]
        config.hook.pytest_deselected(items=deselected)

    # Pytest's JUnit classname flattens file paths and nested class names.
    for item in items:
        item.user_properties.append(("ci_node_id", item.nodeid))


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error):
    """Record a lost xdist worker, which leaves no failure when it dies outside a test."""
    xml = node.config.stash.get(xml_key, None)
    if error and xml is not None:
        xml.add_global_property("ci_worker_lost", node.gateway.id)
