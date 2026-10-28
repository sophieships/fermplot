"""Shared seed, client and execution accounting for contract lanes."""

import json

import pytest

from tests.artifact_fixtures import series_study  # noqa: F401
from tests.contract_conformance._harness import EXECUTED, authed_client as build_client, identifier_choices


@pytest.fixture
def authed_client(api_client):
    def build(study, principal=None):
        return build_client(api_client, study, principal)
    return build


@pytest.fixture
def ids():
    return identifier_choices


def pytest_terminal_summary(terminalreporter):
    terminalreporter.write_line(
        f"Conformance executed: {len(EXECUTED)} operations; {sum(EXECUTED.values())} requests"
    )
    terminalreporter.write_line(json.dumps(dict(sorted(EXECUTED.items()))))


def pytest_sessionfinish(session):
    if hasattr(session.config, "workeroutput"):
        session.config.workeroutput["conformance_counts"] = dict(EXECUTED)


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node):
    EXECUTED.update(node.workeroutput.get("conformance_counts", {}))
