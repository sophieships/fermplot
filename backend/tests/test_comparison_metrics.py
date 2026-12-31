"""Eligibility at the Compare picker boundary."""

import math

import pytest
from sqlalchemy import select

from app.models.domain import IngestionJob, MeasurementChannel
from app.services.audit_context import AuditContext
from app.services.comparison_metrics import comparison_metrics
from app.services.correction_service import CorrectionService
from app.services.curation_target_identity import SourceCell
from app.services.measurement_channels import with_point_reviews
from tests.run_export_fixtures import NOW
from tests.run_export_fixtures import export_run as export_run
from tests.scientific_read_fixtures import _point_review_at

pytestmark = pytest.mark.integration


def test_picker_includes_unplaced_assays_but_omits_unusable_channels(export_run):
    export_run.channel([0, 1], code="absorbance", quality="suspect")
    export_run.channel([0, 1], code="rejected", quality="bad")
    export_run.channel([0, 1], code="unresolved", reason="reported_unit_missing")
    export_run.assay(export_run.sample(), value_numeric=2.0)

    result = comparison_metrics(export_run.db, export_run.actor, [str(export_run.run.id)])

    assert [(metric.variable_name, metric.units) for metric in result.metrics] == [
        ("absorbance", ["AU"]),
        ("glucose", ["g/L"]),
    ]


def _picker_codes(export_run, api_client):
    client = api_client(
        principal=export_run.actor,
        authorization=export_run.actor,
        scientific_db=export_run.db,
        lifespan=False,
    )
    selection = {"run_ids": [str(export_run.run.id)]}
    picker = client.post("/api/runs/compare/metrics", json=selection)
    assert picker.status_code == 200, picker.text
    plot = client.post(
        "/api/runs/compare", json={**selection, "series_representation": "acquisition-v2"}
    )
    assert plot.status_code == 200, plot.text
    metrics = picker.json()["metrics"]
    assert metrics == plot.json()["metrics"]
    return [metric["variable_name"] for metric in metrics]


def test_picker_withholds_the_whole_series_when_a_segment_has_an_import_gap(export_run, api_client):
    first = export_run.channel([0], column="probe")
    export_run.channel([1], column="probe continued", joins=first)
    export_run.add(
        IngestionJob(
            data_source_id=export_run.source().id,
            status="completed",
            completed_at=NOW,
            step_details={"parse": {"omitted_channels": ["probe continued"]}},
        )
    )
    export_run.channel([0], code="absorbance")

    assert _picker_codes(export_run, api_client) == ["absorbance"]


@pytest.mark.parametrize(("last", "expected"), [(2.0, ["od_600"]), (math.nan, [])])
def test_picker_needs_a_finite_point_in_the_reviewed_range(export_run, api_client, last, expected):
    export_run.channel([0, 1], [1.0, last])
    channel = export_run.db.scalars(
        select(MeasurementChannel).where(MeasurementChannel.run_id == export_run.run.id)
    ).one()
    review = _point_review_at(channel, 1)
    assert review is not None
    channel.unit_review = with_point_reviews(None, {1: review}, channel.row_index)
    export_run.db.flush()

    assert _picker_codes(export_run, api_client) == expected


def test_picker_excludes_a_channel_when_its_only_point_is_marked_invalid(export_run, api_client):
    segment = export_run.channel([0])
    CorrectionService(export_run.db, workspace_id=segment.workspace_id).mark_invalid(
        [SourceCell(segment.data_source_id, segment.channel_key, 0)],
        ctx=AuditContext(actor_name="Curator", source="test"),
        reason="Probe fault",
    )

    assert _picker_codes(export_run, api_client) == []
