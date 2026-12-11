"""Demo harvest responses publish the eligible observation and missing reason."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.corpus.studies import StudyResponse
from app.models.domain import DataSource, MeasurementType, RunEvent, Unit
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_resolution import load_unit_resolver
from scripts.synth_data.studies.definitions import ECOLI_SCALE_UP, PICHIA_METHANOL, sidecar_study
from tests.response_fixtures import (
    _activate_plan,
    _experiment_with_runs,
    _put_responses,
    _recompute,
    _versions,
    claim_response,
    publish_claimed_response,
)
from tests.response_fixtures import responses as responses
from tests.retained_execution_fixtures import assay_source, attach_retained_source, retained_run

pytestmark = [pytest.mark.integration, pytest.mark.reference]


@pytest.mark.parametrize(
    ("study", "harvest_hour", "assays", "value", "reason"),
    [
        pytest.param(PICHIA_METHANOL, 0.75, [], 1, None, id="reading-before-harvest"),
        pytest.param(PICHIA_METHANOL, None, [], None, "event_missing", id="no-harvest"),
        pytest.param(
            ECOLI_SCALE_UP, 30, [(25, 3.1)], None, "no_candidate_within_tolerance", id="assay-5h"
        ),
        pytest.param(ECOLI_SCALE_UP, 30, [(27, 3.1), (31, 9)], 3.1, None, id="assay-3h"),
        pytest.param(
            PICHIA_METHANOL, 3, [], None, "no_candidate_within_tolerance", id="reading-2h"
        ),
    ],
)
def test_demo_harvest_response(
    responses, guarded_database, tmp_path, study, harvest_hour, assays, value, reason
):
    client, engine, _, _ = responses
    experiment_id, _, _ = _experiment_with_runs(client, engine, runs=0)
    response = next(row for row in sidecar_study(study).responses if row.is_primary)
    assert isinstance(response, StudyResponse)
    with Session(engine) as db, db.begin():
        metric = db.scalars(
            select(MeasurementType).where(MeasurementType.code == response.metric_code)
        ).one()
        unit = db.scalars(select(Unit).where(Unit.symbol == response.unit)).one()
        metric.default_unit_id = unit.id
        catalogue = {"metric_id": metric.id, "unit_id": unit.id}
        run = retained_run(db, metric, name=study.code, experiment_id=experiment_id)
        attach_retained_source(db, run, tmp_path, coordinate_frame="source_relative")
        reading_source = db.scalars(select(DataSource).where(DataSource.run_id == run.id)).one()
        reading_source_id = reading_source.id
        run_id = str(run.id)
        assert run.origin_ts_utc is not None
        if harvest_hour is not None:
            db.add(
                RunEvent(
                    run_id=run.id,
                    event_type="Harvest",
                    event_kind="final_harvest",
                    event_ts_utc=run.origin_ts_utc + timedelta(hours=harvest_hour),
                )
            )
        if assays:
            source, segment = assay_source(db, run, tmp_path)
            resolver = load_unit_resolver(db)
            fingerprint = unit_evidence_fingerprints(db)[str(metric.id)]
            for hour, concentration in assays:
                sample = create_sample(
                    db,
                    run_id=run.id,
                    run_origin=run.origin_ts_utc,
                    sample_code=f"Hour {hour}",
                    sample_time_hours=hour,
                )
                create_assay_result(
                    db,
                    workspace_id=run.workspace_id,
                    sample=sample,
                    metric=metric,
                    unit=unit,
                    resolver=resolver,
                    catalogue_fingerprint=fingerprint,
                    value_numeric=concentration,
                    data_source_id=source.id,
                    acquisition_source_segment=segment,
                )

    aligned = client.put(
        f"/api/data-sources/{reading_source_id}/clock-alignment",
        json={"kind": "run_zero"},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert aligned.status_code == 200, aligned.text
    _activate_plan(engine, catalogue, source_unit_ids=[catalogue["unit_id"]])
    authored = _put_responses(
        client,
        experiment_id,
        {"responses": [response.upsert(str(catalogue["metric_id"]), str(catalogue["unit_id"]))]},
    )
    assert authored.status_code == 200, authored.text
    definition = _versions(client, experiment_id)[response.label]
    admitted = _recompute(
        client,
        experiment_id,
        {"run_ids": [run_id], "spec_version_ids": [definition["active_spec"]["id"]]},
    )
    assert admitted.status_code == 202, admitted.text
    publish_claimed_response(
        engine,
        claim_response(engine),
        database_url=guarded_database.database_url,
        storage_root=tmp_path,
    )

    history = client.get("/api/analysis-runs", params={"run_id": run_id, "group_responses": True})
    assert history.status_code == 200, history.text
    [execution] = history.json()["analysis_runs"]
    [result] = execution["results"]
    scalar = result["scalar_outputs"]
    assert (scalar["outcome"], scalar["reason"], scalar["value"]) == (
        "missing" if reason else "value",
        reason,
        value,
    )
    tolerance = next(
        choice
        for choice in definition["active_spec"]["choices"]
        if choice["key"] == "event_value_tolerance"
    )
    assert tolerance["origin"]["rule_id"] == "event_value_tolerance_by_source"
    assert tolerance["value"] == (4 if assays else 1)
