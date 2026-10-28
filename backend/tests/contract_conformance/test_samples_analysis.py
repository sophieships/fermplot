"""Golden-contract coverage for sample, assay and persisted analysis operations."""

from uuid import uuid4

import pytest
from hypothesis import given

from tests.contract_conformance._harness import (
    authorized_headers,
    cases,
    check_case,
    operations,
    registered,
    settings,
)
from tests.test_analysis_lineage_reads import _seed_growth_run
from tests.test_sample_commands import _sample

pytestmark = pytest.mark.integration
OPERATIONS = operations(tag="samples") + operations(tag="analysis")


@pytest.mark.parametrize("operation", [registered(op) for op in OPERATIONS])
def test_samples_analysis(operation, series_study, authed_client, ids):
    """Exercise schema-valid, schema-invalid and missing-resource requests."""
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    if "analysis" in operation.definition.raw["tags"]:
        run_id, _biomass_id, _product_id = _seed_growth_run(
            series_study.engine.url.render_as_string(hide_password=False), dense_points=0,
        )
        analysis = client.post(
            "/api/analysis-runs", headers=headers, json={"run_id": str(run_id)},
        )
        assert analysis.status_code == 200, analysis.text
        identifiers = ids(series_study, run_id=run_id, analysis_run_id=analysis.json()["id"])
    else:
        sample_id = _sample(client, headers, str(series_study.run_ids[0]))
        identifiers = ids(series_study, sample_id=sample_id)

    def prepare(case, client):
        case.headers = {**(case.headers or {}), "Idempotency-Key": str(uuid4())}

    @settings
    @given(case=cases(operation, identifiers, headers=headers))
    def valid(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, missing=True, headers=headers))
    def missing(case):
        check_case(case, client, prepare=prepare)

    @settings
    @given(case=cases(operation, identifiers, invalid_body=True, headers=headers))
    def invalid(case):
        check_case(case, client, invalid_body=True, prepare=prepare)

    valid()
    if operation.path_parameters:
        missing()
    if any(body.is_negatable for body in operation.body):
        invalid()
