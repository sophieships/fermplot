"""Mapping review and retained reprocessing agree on profiled gas-flow units."""

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementType, MetricMapping, Unit
from tests.channel_rules_fixtures import source_state, uploaded
from tests.layout_profile_fixtures import HOURS, TAG, document, value
from tests.unit_resolution_support import (
    adopt_default_units,
    choose_mapping_and_reprocess,
    curated_codes,
    keyed,
    mapping_for,
    normalized_rows,
    remap_command_counts,
    reprocess_ingestion,
    run_ingestion_worker,
    stored_unit_values,
)
from tests.upload_fixtures import _approved_revision, _previewed, _staged
from tests.upload_fixtures import previewing as previewing
from tests.upload_fixtures import profiling as profiling

pytestmark = pytest.mark.integration

_HOURLY_CHOICES = {
    "mol/h",
    "NL/h 0°C 1 atm",
    "SL/h 20°C 1 atm",
    "SL/h 21.1°C 1 atm",
    "SL/h 25°C 1 atm",
    "SL/h 20°C 100 kPa",
}


@pytest.fixture
def source_units():
    return "sL/h", ""


@pytest.fixture
def flow_column():
    return "Air Flow"


@pytest.fixture
def long_flow_file(client, profiling, source_units, flow_column):
    value_unit, unit_cell = source_units
    header = f"Reading [{value_unit}]" if value_unit else "Reading"
    content = f"Time (h),Tag,{header},Unit\n0,{flow_column},1.0,{unit_cell}\n0,pH,7.0,pH\n".encode()
    layout = document(
        ["Time (h)", "Tag", header, "Unit"],
        [HOURS, TAG, value(), {"role": "unit"}],
        shape="long",
        units="none",
    )
    adopt_default_units({"airflow_lpm": "mol/h"})
    with SessionLocal() as db:
        db.add(
            MeasurementType(
                code="custom_flow",
                name="Custom flow",
                default_unit_id=db.scalar(select(Unit.id).where(Unit.symbol == "mol/h")),
                is_reviewed=True,
            )
        )
        db.commit()
    headers = profiling.session()
    staged = _staged(client, headers, "flow.csv", content)
    return headers, staged, layout, content


@pytest.fixture
def long_flow(client, profiling, long_flow_file):
    headers, staged, layout, content = long_flow_file
    _, revision = _approved_revision(client, headers, staged, layout)
    job_id = uploaded(client, headers, revision, content)
    job = run_ingestion_worker()
    assert job is not None and job.status == "completed"
    state = source_state(job_id)
    return state["run_id"], state["source_id"], job.id, profiling.admin


@pytest.mark.parametrize("source_units", [("sL/h", "SL/min 20°C 1 atm")])
@pytest.mark.parametrize(
    ("flow_column", "metric_code"), [("Air Flow", "airflow_lpm"), ("Custom flow", "custom_flow")]
)
def test_fresh_profile_preview_withholds_a_conflicting_reference(
    client, long_flow_file, flow_column, metric_code
):
    headers, staged, layout, _ = long_flow_file
    preview = _previewed(client, headers, staged, layout, None)
    assert preview["refusal"] is None
    (flow,) = [series for series in preview["series"] if series["channel"] == flow_column]
    assert flow["binding"]["metric"]["code"] == metric_code
    assert (flow["binding"]["unit_resolution"], flow["binding"]["unit"], flow["withheld"]) == (
        "explicit_unresolved",
        None,
        "reported_unit_unresolved",
    )


@pytest.mark.parametrize("source_units", [("sL/h", "SL/min 20°C 1 atm")])
@pytest.mark.parametrize("flow_column", ["Air Flow", "Custom flow"])
def test_fresh_profile_ingestion_withholds_a_conflicting_reference(long_flow, flow_column):
    run_id, _, _, _ = long_flow
    mapping = mapping_for(run_id, flow_column)
    assert (mapping.unit_id, mapping.unit_resolution, mapping.unit_origin) == (
        None,
        "explicit_unresolved",
        None,
    )
    (row,) = normalized_rows(run_id, flow_column)
    assert (row.value_numeric, row.quality, row.unit_id) == (1.0, "suspect", None)
    assert curated_codes(run_id) == {"ph"}


@pytest.mark.parametrize(
    ("source_units", "accepted_units", "reported_unit"),
    [
        (("sL/h", ""), _HOURLY_CHOICES, "'sL/h'"),
        (("sL/h @ 20°C 1 barg", ""), {"mol/h"}, "'sL/h @ 20°C 1 barg'"),
    ],
    ids=["hourly", "gauge-pressure"],
)
@pytest.mark.parametrize("operation", ["patch", "remap"])
def test_profiled_value_header_refuses_a_minute_reference(
    client, long_flow, accepted_units, reported_unit, operation
):
    run_id, source_id, _, headers = long_flow
    mapping = mapping_for(run_id, "Air Flow")
    minute = "SL/min 20°C 1 atm"
    if operation == "patch":
        response = client.patch(
            f"/api/metric-mappings/{mapping.id}",
            json={"unit_symbol": minute},
            headers=keyed(headers),
        )
        assert response.status_code == 422, response.text
        refusal = response.json()["detail"]
        assert refusal["code"] == "gas_unit_contradicts_header"
        assert reported_unit in refusal["message"]
        assert set(refusal["accepted_units"]) == accepted_units
    else:
        before = remap_command_counts(source_id)
        response = client.post(
            f"/api/curation/data-sources/{source_id}/columns/remap-metric",
            json={
                "column_name": "Air Flow",
                "measurement_type_code": "airflow_lpm",
                "unit_symbol": minute,
                "reason": "Review the flow unit",
            },
            headers=keyed(headers),
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "gas_unit_contradicts_header"
        assert remap_command_counts(source_id) == before

    retained = mapping_for(run_id, "Air Flow")
    assert (retained.id, retained.measurement_type_id) == (mapping.id, mapping.measurement_type_id)
    assert (
        retained.unit_symbol_raw,
        retained.unit_id,
        retained.unit_resolution,
        retained.unit_origin,
        retained.is_confirmed,
    ) == (None, None, "explicit_unresolved", None, False)
    assert curated_codes(run_id) == {"ph"}


@pytest.mark.parametrize("response_type", ["list", "single"])
def test_profiled_mapping_review_offers_hourly_references(client, long_flow, response_type):
    run_id, source_id, _, headers = long_flow
    mapping = mapping_for(run_id, "Air Flow")
    assert mapping.unit_symbol_raw is None

    if response_type == "list":
        response = client.get(f"/api/data-sources/{source_id}/metric-mappings", headers=headers)
        assert response.status_code == 200, response.text
        (review,) = (
            row for row in response.json()["mappings"] if row["original_column"] == "Air Flow"
        )
    else:
        response = client.post(f"/api/metric-mappings/{mapping.id}/confirm", headers=keyed(headers))
        assert response.status_code == 200, response.text
        review = response.json()

    with SessionLocal() as db:
        symbols = {str(unit.id): unit.symbol for unit in db.scalars(select(Unit))}
    assert {symbols[unit_id] for unit_id in review["admissible_unit_ids"]} == _HOURLY_CHOICES


@pytest.fixture
def origin():
    return "mapping"


@pytest.fixture
def legacy_minute_reference(long_flow, flow_column, origin):
    run_id, _, _, _ = long_flow
    mapping = mapping_for(run_id, flow_column)
    if origin == "header":
        assert mapping.unit_symbol_raw == "SL/min 20°C 1 atm"
    with SessionLocal() as db:
        retained = db.get_one(MetricMapping, mapping.id)
        retained.unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "SL/min 20°C 1 atm"))
        retained.unit_resolution = "resolved"
        retained.unit_origin = origin
        retained.is_confirmed = True
        db.commit()
    return mapping.id


@pytest.mark.parametrize(
    ("origin", "source_units", "flow_column"),
    [
        ("mapping", ("sL/h", ""), "Air Flow"),
        ("header", ("sL/h", "SL/min 20°C 1 atm"), "Air Flow"),
        ("header", ("sL/h", "SL/min 20°C 1 atm"), "Custom flow"),
    ],
    ids=["operator-choice", "header-origin", "custom-flow"],
)
def test_reprocess_withholds_a_reference_that_conflicts_with_the_value_header(
    client, long_flow, legacy_minute_reference, origin, flow_column
):
    run_id, source_id, job_id, headers = long_flow
    mapping = mapping_for(run_id, flow_column)

    reprocess_ingestion(client, headers["Authorization"], source_id)

    retained = mapping_for(run_id, flow_column)
    assert (retained.id, retained.measurement_type_id) == (
        legacy_minute_reference,
        mapping.measurement_type_id,
    )
    assert (
        retained.unit_id,
        retained.unit_resolution,
        retained.unit_origin,
        retained.is_confirmed,
    ) == (None, "explicit_unresolved", None, True)
    (row,) = normalized_rows(run_id, flow_column)
    assert row.job_id != job_id
    assert (row.unit_id, row.unit_resolution) == (None, "explicit_unresolved")
    assert curated_codes(run_id) == {"ph"}

    if origin == "mapping":
        choose_mapping_and_reprocess(
            client,
            headers["Authorization"],
            run_id,
            "Air Flow",
            source_id,
            {"unit_symbol": "SL/h 20°C 1 atm"},
        )
        retained = mapping_for(run_id, "Air Flow")
        assert (retained.unit_resolution, retained.unit_origin, retained.is_confirmed) == (
            "resolved",
            "mapping",
            True,
        )
        assert stored_unit_values(run_id, "airflow_lpm") == (
            {"mol/h"},
            pytest.approx([144750000000 / 3481978166381], rel=1e-9, abs=0.0),
        )


@pytest.mark.parametrize(
    ("origin", "source_units"),
    [("mapping", ("sL/h", "")), ("header", ("sL/h", "SL/min 20°C 1 atm"))],
    ids=["operator-choice", "header-origin"],
)
def test_metric_only_remap_refuses_a_conflicting_retained_reference(
    client, long_flow, legacy_minute_reference, origin
):
    run_id, source_id, _, headers = long_flow
    before = remap_command_counts(source_id)
    response = client.post(
        f"/api/curation/data-sources/{source_id}/columns/remap-metric",
        json={
            "column_name": "Air Flow",
            "measurement_type_code": "custom_flow",
            "reason": "Correct metric identity",
        },
        headers=keyed(headers),
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "gas_unit_contradicts_header"
    assert remap_command_counts(source_id) == before
    with SessionLocal() as db:
        retained = db.get_one(MetricMapping, legacy_minute_reference)
        assert db.get_one(MeasurementType, retained.measurement_type_id).code == "airflow_lpm"
        assert db.get_one(Unit, retained.unit_id).symbol == "SL/min 20°C 1 atm"
        assert (retained.unit_resolution, retained.unit_origin) == ("resolved", origin)
    assert curated_codes(run_id) == {"ph"}


@pytest.mark.parametrize("source_units", [("", "")])
@pytest.mark.parametrize("flow_column", ["Custom flow"])
def test_reprocess_preserves_a_custom_flows_saved_default_provenance(client, long_flow):
    run_id, source_id, job_id, headers = long_flow
    mapping = mapping_for(run_id, "Custom flow")
    assert (mapping.unit_resolution, mapping.unit_origin) == ("absent_default", "metric_default")
    with SessionLocal() as db:
        db.get_one(MetricMapping, mapping.id).is_confirmed = True
        db.get_one(MeasurementType, mapping.measurement_type_id).default_unit_id = None
        db.commit()

    reprocess_ingestion(client, headers["Authorization"], source_id)

    retained = mapping_for(run_id, "Custom flow")
    assert (retained.unit_resolution, retained.unit_origin) == ("absent_default", "metric_default")
    with SessionLocal() as db:
        assert db.get_one(Unit, retained.unit_id).symbol == "mol/h"
    (row,) = normalized_rows(run_id, "Custom flow")
    assert row.job_id != job_id
    assert row.norm_metadata is not None
    evidence = row.norm_metadata["scientific_unit_evidence"]
    assert (
        evidence["unit_origin"],
        evidence["effective_unit_id"],
        evidence["canonical_unit_id"],
    ) == (
        None,
        None,
        None,
    )
