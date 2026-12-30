"""Calibration advisories captured in saved time series evidence."""

from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_object, payload_digest
from app.models.domain import ArtifactMaterialization, MeasurementType
from tests.artifact_fixtures import (
    _create,
    _created_artifact,
    _detail,
    _timeseries_spec,
    build_study,
)
from tests.artifact_fixtures import series_study as series_study

pytestmark = pytest.mark.integration

BELOW_SPAN = {"code": "outside_calibrated_span", "lower_ph": "4.01", "upper_ph": "7.00"}


@pytest.fixture
def ph_study(series_study, tmp_path):
    """Build a study whose two runs read pH 1, 3, 5 and 2, 6, 10."""
    with Session(series_study.engine) as db:
        metric_id = db.scalars(select(MeasurementType.id).filter_by(code="ph")).one()
    return build_study(
        series_study.client,
        series_study.engine,
        series_study.actor,
        {**series_study.catalogue, "metric_id": metric_id},
        tmp_path,
    )


def _declare(study, run_id, buffers):
    response = study.client.put(
        f"/api/runs/{run_id}/ph-calibration",
        headers={"Idempotency-Key": str(uuid4())},
        json={"buffers": buffers},
    )
    assert response.status_code == 200, response.text


def _preview(study, spec):
    response = study.client.post("/api/artifacts/preview", json={"spec": spec})
    assert response.status_code == 200, response.text
    return response.json()["payload"]


def _compare_spec(study):
    """Pin the displayed comparison, which makes creation prepare its evidence inline."""
    compare = study.client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v2",
            "run_ids": list(map(str, study.run_ids)),
            "event_anchor_kind": "temperature_shift",
            "occurrence": "first",
        },
    )
    assert compare.status_code == 200, compare.text
    displayed = compare.json()
    return {
        **_timeseries_spec(study, event_anchor_kind="temperature_shift", occurrence="first"),
        "compare_capture": {
            key: displayed[key]
            for key in ("input_revisions", "catalog_fingerprint", "event_alignment")
        },
    }


def _record_shifts(study):
    for run_id in study.run_ids:
        response = study.client.post(
            f"/api/runs/{run_id}/events",
            headers={"Idempotency-Key": str(uuid4())},
            json={"event_type": "temperature_shift", "event_ts_utc": "2026-01-01T00:00:00Z"},
        )
        assert response.status_code == 201, response.text


@pytest.mark.parametrize(("inline", "status"), [(True, 201), (False, 202)])
def test_preview_and_saved_evidence_keep_calibration_advisories(ph_study, inline, status):
    _declare(ph_study, ph_study.run_ids[0], ["4.01", "7.00"])
    if inline:
        _record_shifts(ph_study)
    spec = _compare_spec(ph_study) if inline else _timeseries_spec(ph_study)

    preview = _preview(ph_study, spec)
    advised, undeclared = preview["series"]
    assert advised["values"] == [1.0, 3.0, 5.0]
    assert advised["reading_notes"] == {"0": [BELOW_SPAN], "1": [BELOW_SPAN]}
    assert "reading_notes" not in undeclared

    key = str(uuid4())
    artifact_id = _created_artifact(ph_study, spec, key=key)
    assert _create(ph_study, spec, key=key).status_code == status
    assert _detail(ph_study, artifact_id)["head_materialization"]["payload"] == preview


def test_evidence_without_advisories_keeps_its_stored_shape_and_hash(ph_study):
    spec = _timeseries_spec(ph_study)
    undeclared = _preview(ph_study, spec)
    for run_id in ph_study.run_ids:
        _declare(ph_study, run_id, ["1.00", "10.00"])
    artifact_id = _created_artifact(ph_study, spec)

    with Session(ph_study.engine) as db:
        saved = db.query(ArtifactMaterialization).filter_by(artifact_id=artifact_id).one()
        stored, payload_hash = saved.payload, saved.payload_hash
    assert all("reading_notes" not in series for series in stored["series"])
    before_declaration = {**undeclared, "input_revisions": stored["input_revisions"]}
    assert payload_digest(canonical_object(before_declaration, ARTIFACT_V1)) == payload_hash
    assert _detail(ph_study, artifact_id)["head_materialization"]["payload"] == stored
