"""Effects withholds responses that depend on censored assay values."""

import pytest
from sqlalchemy.orm import Session

from app.core.assay_rows import Censoring
from app.models.domain import AssayResult, MeasurementType, Run, Unit
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_resolution import load_unit_resolver
from tests.analysis_plan_fixtures import study as study
from tests.response_fixtures import _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("study", ["screening"], indirect=True)
@pytest.mark.parametrize(
    ("method", "only_censored", "censoring"),
    [
        ("max:v1", False, "left"),
        ("max:v1", False, "right"),
        ("max:v1", True, "left"),
        ("last:v1", False, "left"),
        ("sample_mean:v1", False, "left"),
    ],
    ids=["peak-below-range", "peak-above-range", "peak-without-value", "final", "mean"],
)
def test_censored_assay_withholds_the_response_until_it_is_uncensored(
    study, scalar_fixture, method, only_censored, censoring
):
    definition = _versions(study.client, study.experiment_id)["Peak"]
    study.write(
        "PUT",
        "/responses",
        {
            "responses": [
                {
                    "id": definition["id"],
                    "spec": {
                        **definition["active_spec"]["spec"],
                        "calculation": {"method": method},
                        "input": {
                            "metric_id": str(scalar_fixture.spec.input.metric_id),
                            "source_kind": "assay_results",
                        },
                    },
                }
            ]
        },
    )
    censored_run = study.run_ids[0]
    censored_assay = None
    with Session(study.engine) as db:
        metric = db.get_one(MeasurementType, scalar_fixture.spec.input.metric_id)
        unit = db.get_one(Unit, metric.default_unit_id)
        resolver = load_unit_resolver(db)
        fingerprint = unit_evidence_fingerprints(db)[str(metric.id)]
        for index, run_id in enumerate(study.run_ids):
            run = db.get_one(Run, run_id)
            measurements: list[tuple[int, float, Censoring | None]] = []
            limit = 1.0 if censoring == "left" else 50.0
            if not only_censored or run_id != censored_run:
                measurements.append((0 if method == "last:v1" else 1, 3.0 + index, None))
            if run_id == censored_run:
                measurements.append((1 if method == "last:v1" else 0, limit, censoring))
            for time, value, cell_censoring in measurements:
                sample = create_sample(
                    db,
                    run_id=run_id,
                    run_origin=run.origin_ts_utc,
                    sample_code=f"Hour {time}",
                    sample_time_hours=time,
                )
                assay = create_assay_result(
                    db,
                    workspace_id=run.workspace_id,
                    sample=sample,
                    metric=metric,
                    unit=unit,
                    resolver=resolver,
                    catalogue_fingerprint=fingerprint,
                    value_numeric=value,
                    censoring=cell_censoring,
                )
                if cell_censoring is not None:
                    censored_assay = assay.id
        db.commit()
    study.refresh(study.run_ids)

    matrix = study.client.get(study.root + "/matrix").json()
    cell = next(row for row in matrix["rows"] if row["id"] == str(censored_run))["cells"][0]
    assert cell["freshness"] == "current"
    assert cell["evidence"]["resolver_exclusions"] == {"result_censored": 1}
    assert cell["scalar"]["value"] == (None if only_censored else 3.0)
    response = study.effects()
    assert (response["outcome"], response["withheld"], response["fit"]) == (
        "withheld",
        "censored_response",
        None,
    )
    assert response["exclusions"] == {"censored_response": 1}

    assert censored_assay is not None
    with Session(study.engine) as db:
        assay = db.get_one(AssayResult, censored_assay)
        assay.censoring = None
        run = db.get_one(Run, censored_run)
        bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[censored_run])
        db.commit()
    study.refresh([censored_run])

    fitted = study.effects()
    assert fitted["outcome"] == "fitted"
    assert fitted["exclusions"] == {}
    assert len(fitted["fit"]["units"]) == 4
