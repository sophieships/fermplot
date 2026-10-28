"""Artifact validation and citation refusals checked against the golden contract."""

from uuid import uuid4

import pytest

from tests.artifact_fixtures import (
    _created_artifact,
    _kpi_spec,
    _markdown_spec,
    _table_spec,
    artifact_study as artifact_study,
)
from tests.contract_conformance._harness import authorized_headers, check_case, schema

pytestmark = pytest.mark.integration


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: create KPI matrix condition returns object detail; issue TBD")
def test_pin_create_kpi_condition(artifact_study, authed_client):
    """A KPI definition with planned condition kind returns object validation detail."""
    spec = _kpi_spec(artifact_study)
    spec["query"]["condition_kind"] = "planned"
    case = schema["/api/artifacts"]["post"].Case(body={"spec": spec}, media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4())})
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance undeclared-status: markdown preview cites absent materialization; issue TBD")
def test_pin_preview_missing_citation(artifact_study, authed_client):
    """A markdown preview citing an absent materialization returns an undeclared 404."""
    spec = _markdown_spec(uuid4())
    spec["blocks"][0]["content"] = [spec["blocks"][1]["content"].pop()]
    case = schema["/api/artifacts/preview"]["post"].Case(body={"spec": spec}, media_type="application/json", headers=authorized_headers(artifact_study.actor))
    check_case(case, authed_client(artifact_study))


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: invalid refresh preparation returns object detail; issue TBD")
def test_pin_refresh_invalid_preparation(artifact_study, authed_client):
    """An unknown refresh preparation mode returns object validation detail."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    case = schema["/api/artifacts/{artifact_id}/refresh"]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body={"preparation": "__not_in_enum__"}, media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4()), "If-Match": artifact_study.etag(artifact_id)})
    check_case(case, authed_client(artifact_study), invalid_body=True)


@pytest.mark.xfail(strict=True, reason="contract-conformance body-schema: factor sort without condition returns object detail; issue TBD")
def test_pin_version_factor_sort_without_condition(artifact_study, authed_client):
    """A factor-sorted table version lacking condition kind returns object detail."""
    artifact_id = _created_artifact(artifact_study, _markdown_spec())
    spec = _table_spec(artifact_study)
    spec["query"]["sort"] = {"kind": "factor", "factor_version_id": str(uuid4()), "direction": "asc"}
    case = schema["/api/artifacts/{artifact_id}/versions"]["post"].Case(path_parameters={"artifact_id": str(artifact_id)}, body={"spec": spec}, media_type="application/json", headers={**authorized_headers(artifact_study.actor), "Idempotency-Key": str(uuid4()), "If-Match": artifact_study.etag(artifact_id)})
    check_case(case, authed_client(artifact_study))
