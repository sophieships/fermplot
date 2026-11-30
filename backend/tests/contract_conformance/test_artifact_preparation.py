"""Golden-contract statuses for artifact preparation."""

from uuid import uuid4

import pytest

from tests.artifact_fixtures import _timeseries_spec
from tests.contract_conformance._artifact_conditions import validation_case
from tests.contract_conformance._harness import authorized_headers, check_case, schema

pytestmark = pytest.mark.integration


def test_pin_async_markdown_refresh(artifact_study, authed_client):
    """A markdown artifact cannot use the schema-admitted async refresh mode."""
    case = validation_case(artifact_study, "refresh-async-markdown")
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (
        409,
        {"detail": {"code": "artifact_async_preparation_unsupported"}},
    )


def test_pin_async_create(artifact_study, authed_client):
    """Async series creation answers its declared 202 receipt."""
    case = schema["/api/artifacts"]["post"].Case(
        body={"spec": _timeseries_spec(artifact_study), "preparation": "async"},
        media_type="application/json",
        headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())},
    )
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()["operation"]) == (202, "artifacts.create")


def test_pin_async_markdown_version(artifact_study, authed_client):
    """Async Markdown versions are refused as a coded 409."""
    case = validation_case(artifact_study, "version-async-markdown")
    response = check_case(case, authed_client(artifact_study))
    assert (response.status_code, response.json()) == (
        409,
        {"detail": {"code": "artifact_async_preparation_unsupported"}},
    )


def test_pin_async_markdown_create(artifact_study, authed_client):
    """Async Markdown creation is refused as a coded 409."""
    response = check_case(
        validation_case(artifact_study, "create-async-markdown"), authed_client(artifact_study)
    )
    assert (response.status_code, response.json()) == (
        409,
        {"detail": {"code": "artifact_async_preparation_unsupported"}},
    )
