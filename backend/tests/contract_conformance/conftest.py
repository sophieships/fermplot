"""Shared seed, client and execution accounting for contract lanes."""

import json

import pytest

from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.contract_conformance._harness import EXECUTED, identifier_choices
from tests.contract_conformance._harness import authed_client as build_client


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
    # A crashed worker has no workeroutput; raising here would hide xdist's crash report.
    EXECUTED.update(getattr(node, "workeroutput", {}).get("conformance_counts", {}))
