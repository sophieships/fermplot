"""A preview counts an assay input against its row cap before it reads any result."""

from datetime import timedelta
from time import monotonic

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Run, Unit
from app.schemas.scientific_specs import ScientificSpecV1
from app.services import retained_execution as execution
from app.services import retained_snapshot
from app.services.retained_storage import RetainedStorageError
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_resolution import load_unit_resolver
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration


class _Guard:
    def register_backend(self, connection):
        """Accept the preview's snapshot connection."""

    def clear_backend(self):
        """Accept the preview's release of its connection."""

    def check_active(self):
        """Keep the preview active."""


def _assay_results(fixture, values):
    with Session(fixture.engine) as db:
        run = db.get_one(Run, fixture.run_id)
        metric = db.get_one(MeasurementType, fixture.spec.input.metric_id)
        unit = db.get_one(Unit, metric.default_unit_id)
        for hours, value in enumerate(values, start=1):
            sample = create_sample(
                db,
                run_id=run.id,
                run_origin=run.origin_ts_utc,
                sample_code=f"preview-limit-{hours}",
                sample_ts_utc=run.origin_ts_utc + timedelta(hours=hours),
            )
            create_assay_result(
                db,
                workspace_id=run.workspace_id,
                sample=sample,
                metric=metric,
                unit=unit,
                resolver=load_unit_resolver(db),
                catalogue_fingerprint=unit_evidence_fingerprints(db)[str(metric.id)],
                value_numeric=value,
            )
        bump_run_data_revisions(db, workspace_id=run.workspace_id, run_ids=[run.id])
        db.commit()


def _preview(fixture):
    return execution.prepare_scalar_preview(
        fixture.engine,
        fixture.actor,
        fixture.run_id,
        fixture.spec,
        _Guard(),
        catalogue_plan=fixture.plan,
        storage_root=fixture.root,
        deadline_monotonic=monotonic() + 60,
    )


def test_an_assay_input_above_the_preview_row_cap_refuses_before_any_result_is_read(
    scalar_fixture, monkeypatch
):
    fixture = scalar_fixture
    payload = fixture.spec.model_dump(mode="json")
    payload["input"] = {
        "metric_id": str(fixture.spec.input.metric_id),
        "source_kind": "assay_results",
    }
    fixture.spec = ScientificSpecV1.model_validate(payload)
    _assay_results(fixture, [7.0])

    monkeypatch.setattr(execution, "PREVIEW_ROW_LIMIT", 1)
    context, _ = _preview(fixture)
    assert context.result.value == 7.0

    monkeypatch.setattr(retained_snapshot, "MAX_RECORD_BYTES", 1)
    with pytest.raises(RetainedStorageError, match="retained_record_limit"):
        _preview(fixture)
    monkeypatch.setattr(execution, "PREVIEW_ROW_LIMIT", 0)
    with pytest.raises(RetainedStorageError, match="retained_observation_limit"):
        _preview(fixture)
