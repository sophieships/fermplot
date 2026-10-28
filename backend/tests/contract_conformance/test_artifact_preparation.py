"""Golden-contract statuses for artifact preparation and body parsing."""

from uuid import uuid4

import pytest

from tests.artifact_fixtures import _timeseries_spec, artifact_study as artifact_study
from tests.contract_conformance._artifact_conditions import validation_case
from tests.contract_conformance._harness import authorized_headers, check_case, schema

pytestmark = pytest.mark.integration


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: markdown async refresh returns 409; #1599")
def test_pin_async_markdown_refresh(artifact_study, authed_client):
    """A markdown artifact cannot use the schema-admitted async refresh mode."""
    case = validation_case(artifact_study, "refresh-async-markdown")
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: async create returns 202; #1685")
def test_pin_async_create(artifact_study, authed_client):
    """Async series creation returns an accepted receipt outside its declared statuses."""
    case = schema["/api/artifacts"]["post"].Case(body={"spec": _timeseries_spec(artifact_study), "preparation": "async"}, media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: async Markdown version409; #1599")
def test_pin_async_markdown_version(artifact_study, authed_client):
    """Async Markdown versions return a refusal outside the declared statuses."""
    case = validation_case(artifact_study, "version-async-markdown")
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: async Markdown creation409; #1599")
def test_pin_async_markdown_create(artifact_study, authed_client):
    """Async Markdown creation returns a refusal outside the declared statuses."""
    check_case(validation_case(artifact_study, "create-async-markdown"), authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: create JSON parser400; issue TBD")
def test_pin_create_parser(artifact_study, authed_client):
    """Undecodable creation JSON returns an undeclared parsing refusal."""
    check_case(validation_case(artifact_study, "create-parser-body"), authed_client(artifact_study), invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: version JSON parser400; issue TBD")
def test_pin_version_parser(artifact_study, authed_client):
    """Undecodable version JSON returns an undeclared parsing refusal."""
    check_case(validation_case(artifact_study, "version-parser-body"), authed_client(artifact_study), invalid_body=True)
