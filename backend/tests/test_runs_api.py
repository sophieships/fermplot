"""Tests for run-centric API endpoints and authentication."""

from datetime import datetime, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.quality import DEFAULT_QUALITY_FILTER
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Experiment, Run, RunEvent
from app.schemas.data_revision import parse_data_revision_wire
from app.schemas.run_series import RunComparisonSeries, RunDataVariable
from app.schemas.runs import (
    RunComparisonAlignment,
    RunComparisonRequest,
    RunDataResponse,
    RunSummary,
    RunUpdate,
)
from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView


def _test_acquisition(run_id):
    return AcquisitionRead(
        id=uuid5(NAMESPACE_URL, str(run_id)),
        run_id=uuid5(NAMESPACE_URL, "run:" + str(run_id)),
        source_kind="timeseries",
        identity_status="recorded",
        native_origin={"schema_version": 1, "kind": "absolute_utc"},
    )


def _test_descriptor(run_id="run-1", variable="OD600", frame="run_relative", unit="AU"):
    return SeriesDescriptor(
        acquisition=_test_acquisition(run_id),
        metric_id=uuid5(NAMESPACE_URL, variable),
        metric_version=1,
        unit_id=None,
        unit_symbol=unit,
        method=None,
        basis=None,
        catalog_fingerprint="a" * 64,
        view=SeriesView(frame=frame),
    )


RUN_A_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
RUN_B_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
RUN_MISSING_ID = "cccccccc-cccc-cccc-cccc-cccccccccccc"


def _run_data_variable(**fields) -> RunDataVariable:
    times = fields.get("times", [])
    return RunDataVariable(
        descriptor=_test_descriptor(
            variable=fields.get("variable_name", "OD600"), unit=fields.get("unit")
        ),
        observation_origins=[
            {"kind": "manual_entry", "entry_id": uuid5(NAMESPACE_URL, str(index))}
            for index in range(len(times))
        ],
        median_interval_hours=None,
        breaks=[],
        qualities=fields.pop("qualities", ["good"] * len(times)),
        **fields,
    )


def _run_data_response(**fields) -> RunDataResponse:
    return RunDataResponse(
        series_representation="acquisition-v2",
        catalog_fingerprint="a" * 64,
        metric_definitions=[],
        samples=[],
        assay_results=[],
        events=[],
        phases=[],
        sample_total=0,
        assay_result_total=0,
        quality_filter=fields.pop("quality_filter", list(DEFAULT_QUALITY_FILTER)),
        **fields,
    )


def _run_comparison_series(**fields) -> RunComparisonSeries:
    times = fields.pop("times", [])
    return RunComparisonSeries(
        descriptor=_test_descriptor(
            run_id=fields.get("run_id", "run-1"),
            variable=fields.get("variable_name", "OD600"),
            frame=fields.get("frame", "run_relative"),
            unit=fields.get("unit"),
        ),
        observation_origins=[
            {"kind": "manual_entry", "entry_id": uuid5(NAMESPACE_URL, str(index))}
            for index in range(len(times))
        ],
        times=times,
        source_time_hours=times,
        timestamps=[None] * len(times),
        values=fields.pop("values", [0.5] * len(times)),
        qualities=["good"] * len(times),
        summary=None,
        median_interval_hours=None,
        gap_after=[False] * len(times),
        frame=fields.pop("frame", "run_relative"),
        **fields,
    )


class TestRunSchemas:
    """Tests for run-related Pydantic schemas."""

    def test_run_update_trims_name_and_keeps_unset_fields_unset(self):
        update = RunUpdate(name="  Renamed Run  ", change_reason="correction")

        assert update.name == "Renamed Run"
        assert update.model_fields_set == {"name", "change_reason"}

    def test_run_update_accepts_an_explicit_null_description(self):
        update = RunUpdate.model_validate({"description": None, "change_reason": "correction"})

        assert update.description is None
        assert update.model_fields_set == {"description", "change_reason"}

    def test_run_update_rejects_an_empty_body(self):
        with pytest.raises(ValidationError, match="at least one run field"):
            RunUpdate.model_validate({"change_reason": "correction"})

    @pytest.mark.parametrize("name", ["", "   ", None])
    def test_run_update_rejects_a_blank_or_null_name(self, name):
        with pytest.raises(ValidationError):
            RunUpdate.model_validate({"name": name, "change_reason": "correction"})

    def test_run_update_accepts_a_name_at_the_column_width(self):
        assert RunUpdate(name="x" * 255, change_reason="correction").name == "x" * 255

    @pytest.mark.parametrize(
        "extra",
        [{"statuss": "completed"}, {"workspace_id": str(uuid4())}],
        ids=["unknown_field", "body_supplied_owner"],
    )
    def test_run_update_rejects_a_field_outside_the_schema(self, extra):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            RunUpdate.model_validate({"name": "Renamed", "change_reason": "correction", **extra})

    def test_run_update_rejects_a_name_over_the_column_width(self):
        with pytest.raises(ValidationError):
            RunUpdate.model_validate({"name": "x" * 256, "change_reason": "correction"})

    @pytest.mark.parametrize("status", ["not-a-status", None])
    def test_run_update_rejects_an_unknown_or_null_status(self, status):
        with pytest.raises(ValidationError):
            RunUpdate.model_validate({"status": status, "change_reason": "correction"})

    def test_run_update_rejects_archiving_through_patch(self):
        with pytest.raises(ValidationError):
            RunUpdate.model_validate({"status": "archived", "change_reason": "correction"})

    def test_run_data_variable_rejects_untruthful_downsample_flag(self):
        with pytest.raises(ValidationError, match="downsampled must reflect"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1, 0.5],
                original_point_count=2,
                downsampled=True,
            )

    def test_run_data_variable_rejects_original_count_below_returned(self):
        with pytest.raises(ValidationError, match="original_point_count cannot be smaller"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1, 0.5],
                original_point_count=1,
            )

    def test_run_data_response_requires_method_with_downsampled_flag(self):
        with pytest.raises(ValidationError, match="downsample_method is set"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[0.0, 2.0],
                variables=[
                    _run_data_variable(
                        variable_name="OD600",
                        variable_display_name="OD600",
                        times=[0.0, 2.0],
                        values=[0.1, 1.2],
                        original_point_count=5000,
                        downsampled=True,
                    )
                ],
                downsampled=True,
            )

    def test_run_data_variable_rejects_mismatched_series_lengths(self):
        with pytest.raises(ValidationError, match="times and values"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1],
                original_point_count=2,
            )

    def test_run_data_variable_rejects_unsorted_times(self):
        with pytest.raises(ValidationError, match="times must be sorted"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[1.0, 0.0],
                values=[0.5, 0.1],
                original_point_count=2,
            )

    @pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
    def test_run_data_variable_rejects_non_finite_values(self, bad):
        """Starlette's `allow_nan=False` turns an infinity at the encoder into a bare 500 (#649)."""
        with pytest.raises(ValidationError, match="finite"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1, bad],
                original_point_count=2,
            )

    @pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
    def test_run_data_variable_rejects_non_finite_times(self, bad):
        with pytest.raises(ValidationError, match="finite"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, bad],
                values=[0.1, 0.5],
                original_point_count=2,
            )

    def test_run_data_response_rejects_non_finite_unified_time(self):
        with pytest.raises(ValidationError, match="finite"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[0.0, float("inf")],
                variables=[],
            )

    def test_run_data_response_rejects_variable_times_outside_unified_time(self):
        with pytest.raises(ValidationError, match="OD600 times"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[0.0, 1.0],
                variables=[
                    _run_data_variable(
                        variable_name="OD600",
                        variable_display_name="OD600",
                        times=[0.0, 2.0],
                        values=[0.1, 0.8],
                        original_point_count=2,
                    )
                ],
            )

    def test_run_data_response_rejects_unsorted_or_duplicate_unified_time(self):
        for unified_time in ([1.0, 0.0], [0.0, 0.0]):
            with pytest.raises(ValidationError, match="unified_time"):
                _run_data_response(
                    run_id=str(uuid4()),
                    run_name="Test Run",
                    data_revision=0,
                    unified_time=unified_time,
                    variables=[],
                )

    def test_run_comparison_request_normalizes_ids_metrics_and_quality(self):
        request = RunComparisonRequest(
            series_representation="acquisition-v2",
            run_ids=[f" {RUN_A_ID.upper()} ", RUN_B_ID],
            metrics=["OD600", " pH ", "OD600"],
            quality=["good", "suspect", "good"],
            event_anchor_kind="inoculation",
            phase_filter=" Production ",
            requested_unit=" g/L ",
        )

        assert request.run_ids == [RUN_A_ID, RUN_B_ID]
        assert request.metrics == ["OD600", "pH"]
        assert request.quality == ["good", "suspect"]
        assert request.event_anchor_kind == "inoculation"
        assert request.phase_filter == "production"
        assert request.requested_unit == "g/L"

    def test_run_comparison_request_rejects_an_empty_quality_list(self):
        with pytest.raises(ValidationError, match="quality must include at least one value"):
            RunComparisonRequest(
                series_representation="acquisition-v2", run_ids=[RUN_A_ID], quality=[]
            )

    def test_run_data_variable_rejects_qualities_not_paired_with_times(self):
        with pytest.raises(ValidationError, match="times and qualities"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1, 0.5],
                qualities=["good"],
                original_point_count=2,
            )

    def test_run_data_response_rejects_an_empty_quality_filter(self):
        with pytest.raises(ValidationError, match="quality_filter must name at least one"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[],
                variables=[],
                quality_filter=[],
            )

    def test_run_data_response_rejects_a_quality_the_filter_excludes(self):
        with pytest.raises(ValidationError, match="OD600 carries qualities outside"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[0.0],
                variables=[
                    _run_data_variable(
                        variable_name="OD600",
                        variable_display_name="OD600",
                        times=[0.0],
                        values=[0.1],
                        qualities=["bad"],
                        original_point_count=1,
                    )
                ],
            )

    def test_run_comparison_request_rejects_duplicate_ids(self):
        with pytest.raises(ValueError, match="must not contain duplicates"):
            RunComparisonRequest(
                series_representation="acquisition-v2", run_ids=[RUN_A_ID, RUN_A_ID]
            )

    def test_run_comparison_request_rejects_invalid_run_id(self):
        with pytest.raises(ValidationError, match="invalid UUID"):
            RunComparisonRequest(series_representation="acquisition-v2", run_ids=["run-a"])

    @pytest.mark.acceptance
    def test_run_comparison_request_rejects_thirteenth_run(self):
        run_ids = [f"00000000-0000-4000-8000-{index:012d}" for index in range(13)]

        with pytest.raises(ValidationError, match="at most 12"):
            RunComparisonRequest(series_representation="acquisition-v2", run_ids=run_ids)

    @pytest.mark.parametrize("seed", [-(2**63) - 1, 2**63])
    def test_run_summary_rejects_seed_outside_signed_bigint(self, seed):
        with pytest.raises(ValidationError, match="seed"):
            RunSummary(
                id=RUN_A_ID,
                name="Run A",
                status="completed",
                data_revision=0,
                created_at=datetime.now(timezone.utc),
                seed=seed,
            )

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("program", ""),
            ("scale_l", float("inf")),
            ("scale_l", float("nan")),
            ("tags", [""]),
        ],
    )
    def test_run_summary_rejects_invalid_discovery_values(self, field, value):
        with pytest.raises(ValidationError, match=field):
            RunSummary(
                id=RUN_A_ID,
                name="Run A",
                status="completed",
                data_revision=0,
                created_at=datetime.now(timezone.utc),
                **{field: value},
            )

    def test_run_comparison_request_rejects_empty_context_fields(self):
        with pytest.raises(ValidationError, match="comparison context fields"):
            RunComparisonRequest(
                series_representation="acquisition-v2", run_ids=[RUN_A_ID], phase_filter=" "
            )

    def test_run_comparison_alignment_rejects_inconsistent_x_field(self):
        with pytest.raises(ValidationError, match="x_field"):
            RunComparisonAlignment(mode="relative", x_field="timestamps")

    def test_run_comparison_series_validates_column_lengths_and_sorting(self):
        with pytest.raises(ValidationError, match="times and values must have the same length"):
            _run_comparison_series(
                run_id=RUN_A_ID,
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0],
                values=[0.5, 0.6],
                original_point_count=1,
            )

        with pytest.raises(ValidationError, match="sorted"):
            _run_comparison_series(
                run_id=RUN_A_ID,
                variable_name="OD600",
                variable_display_name="OD600",
                times=[1.0, 0.0],
                original_point_count=2,
            )

    def test_run_comparison_series_reports_pre_decimation_count(self):
        series = _run_comparison_series(
            run_id=RUN_A_ID,
            variable_name="OD600",
            variable_display_name="OD600",
            times=[0.0],
            original_point_count=900,
            downsampled=True,
        )

        assert series.original_point_count == 900

        with pytest.raises(ValidationError, match="original_point_count cannot be smaller"):
            _run_comparison_series(
                run_id=RUN_A_ID,
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0],
                original_point_count=0,
            )


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("", "canonical"),
        ("+1", "canonical"),
        ("-1", "canonical"),
        ("01", "canonical"),
        ("1.0", "canonical"),
        ("1e2", "canonical"),
        ("9223372036854775808", "BIGINT"),
    ],
)
def test_revision_wire_parser_rejects_noncanonical_or_out_of_range_values(value, reason):
    with pytest.raises(ValueError, match=reason):
        parse_data_revision_wire(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0", 0), ("7", 7), ("9223372036854775807", 9223372036854775807)],
)
def test_revision_wire_parser_accepts_canonical_values(value, expected):
    assert parse_data_revision_wire(value) == expected


@pytest.mark.parametrize(
    "query", ["sort=metadata", "sort=workspace_id", "sort=", "order=sideways", "order=DESC"]
)
def test_list_runs_rejects_sort_outside_the_allowlist(validation_client, query):
    assert validation_client.get(f"/api/runs?{query}").status_code == 422


@pytest.mark.parametrize("component", [None, "acquisition-v0", "acquisition-v1"])
def test_scientific_reads_require_the_series_representation(validation_client, component):
    params = {} if component is None else {"series_representation": component}
    for response in (
        validation_client.get(f"/api/runs/{RUN_A_ID}/data", params=params),
        validation_client.post("/api/runs/compare", json={"run_ids": [RUN_A_ID], **params}),
    ):
        assert response.status_code == 422
        assert any(e["loc"][-1] == "series_representation" for e in response.json()["detail"])


@pytest.mark.parametrize(
    ("field", "value"),
    [("catalog", "B" * 64), ("catalog", "b" * 63), ("max_points", 9), ("max_points", 10001)],
)
def test_run_data_refuses_invalid_query_parameters(validation_client, field, value):
    response = validation_client.get(
        f"/api/runs/{RUN_A_ID}/data",
        params={"series_representation": "acquisition-v2", field: value},
    )
    assert response.status_code == 422
    assert [e["loc"] for e in response.json()["detail"]] == [["query", field]]


def test_compare_runs_rejects_low_max_points(validation_client):
    response = validation_client.post(
        "/api/runs/compare",
        json={
            "run_ids": [RUN_A_ID],
            "series_representation": "acquisition-v2",
            "max_points_per_series": 9,
        },
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("metrics", "message"),
    [
        (["glucose", ""], "metrics entries must not be blank"),
        ([" "], "metrics entries must not be blank"),
        ([], "metrics must include at least one metric when provided"),
    ],
)
def test_compare_runs_refuses_a_blank_or_empty_metric_filter(validation_client, metrics, message):
    response = validation_client.post(
        "/api/runs/compare",
        json={
            "run_ids": [RUN_A_ID],
            "series_representation": "acquisition-v2",
            "metrics": metrics,
        },
    )
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": {"code": "invalid_metric_filter", "message": message}}


@pytest.mark.integration
@pytest.mark.core
def test_run_detail_can_revalidate_while_a_writer_holds_the_row(development_db, api_client):
    db = development_db
    run_id = uuid4()
    db.add(
        Run(
            id=run_id,
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            name="Before",
            run_metadata={"source": "test"},
        )
    )
    db.commit()
    db.get_one(Run, run_id, with_for_update=True).name = "Pending"
    db.flush()

    with Session(db.get_bind()) as reader:
        reader.execute(text("SET LOCAL lock_timeout = '1s'"))
        client = api_client(scientific_db=reader)
        path = f"/api/runs/{run_id}"
        detail = client.get(path)
        assert detail.status_code == 200, detail.text
        assert detail.json()["name"] == "Before"
        assert detail.json()["metadata"] == {"source": "test"}
        assert detail.headers["cache-control"] == "private, no-cache"
        etag = detail.headers["etag"]
        assert etag.startswith('"')
        cached = client.get(path, headers={"If-None-Match": etag})
        assert cached.status_code == 304
        assert cached.headers["etag"] == etag
        assert client.get(f"/api/runs/{uuid4()}").status_code == 404


@pytest.mark.integration
@pytest.mark.core
def test_run_events_are_returned_in_time_order(development_db, api_client):
    db = development_db
    run_id = uuid4()
    db.add(Run(id=run_id, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Event order"))
    db.flush()
    for hour, event in [(3, "feed_start"), (1, "inoculation")]:
        db.add(
            RunEvent(
                run_id=run_id,
                event_type=event,
                event_ts_utc=datetime(2026, 1, 1, hour, tzinfo=timezone.utc),
            )
        )
    db.commit()
    response = api_client().get(f"/api/runs/{run_id}/events")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["run_id"] == str(run_id)
    assert body["total"] == 2
    assert [event["event_type"] for event in body["events"]] == ["inoculation", "feed_start"]


@pytest.mark.integration
@pytest.mark.core
def test_run_data_refuses_stale_inputs_and_invalid_quality_before_selection(
    development_db, api_client, monkeypatch
):
    db = development_db
    run_id = uuid4()
    db.add(Run(id=run_id, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Revised", data_revision=8))
    db.commit()
    client = api_client()
    path = f"/api/runs/{run_id}/data"
    params = {"series_representation": "acquisition-v2"}
    fingerprint = client.get(f"/api/runs/{run_id}").json()["catalog_fingerprint"]
    monkeypatch.setattr(
        "app.services.series_queries.read_channel_series",
        lambda *args, **kwargs: pytest.fail("read channels after a refused precondition"),
    )
    for address in ({"rev": "7"}, {"catalog": "b" * 64}):
        response = client.get(path, params={**params, **address})
        assert response.status_code == 409
        assert response.json()["detail"] == {
            "code": "run_data_revision_mismatch",
            "current_data_revision": "8",
            "current_catalog_fingerprint": fingerprint,
        }
        assert response.headers["cache-control"] == "private, no-store"
        assert {"authorization", "cookie", "x-workspace-id"} <= {
            v.strip().lower() for v in response.headers["vary"].split(",")
        }
    invalid = client.get(path, params={**params, "quality": "questionable"})
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "invalid_quality_filter"


def test_immutable_dataset_fields_have_declared_freshness_owners():
    import json
    from pathlib import Path

    ownership = json.loads(
        (Path(__file__).parents[2] / "docs/contracts/run-data-field-ownership.json").read_text()
    )
    schema = RunDataResponse.model_json_schema(mode="serialization")
    objects = {schema["title"]: schema, **schema.get("$defs", {})}
    fields = {
        name: set(model["properties"]) for name, model in objects.items() if "properties" in model
    }
    assert fields == {name: set(declared) for name, declared in ownership.items()}
    assert all(
        owner
        and set(owner.split("+")) <= {"run_id", "data_revision", "catalog_fingerprint", "request"}
        for declared in ownership.values()
        for owner in declared.values()
    )
    assert not {"run_name", "metadata", "status", "description"} & fields["RunDataResponse"]


def test_comparison_expectations_reject_numeric_revisions_and_wrong_order():
    with pytest.raises(ValidationError, match="canonical decimal string"):
        RunComparisonRequest(
            series_representation="acquisition-v2",
            run_ids=[RUN_A_ID],
            expected_revisions=[{"run_id": RUN_A_ID, "expected_data_revision": 0}],
        )
    with pytest.raises(ValidationError, match="must match run_ids in order"):
        RunComparisonRequest(
            series_representation="acquisition-v2",
            run_ids=[RUN_A_ID, RUN_B_ID],
            expected_revisions=[
                {"run_id": RUN_B_ID, "expected_data_revision": "0"},
                {"run_id": RUN_A_ID, "expected_data_revision": "0"},
            ],
        )


def test_series_identity_tracks_scientific_meaning_and_ignores_descriptive_labels():
    from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView

    acquisition = AcquisitionRead(
        id=uuid4(),
        run_id=uuid4(),
        source_kind="timeseries",
        identity_status="recorded",
        native_origin={"schema_version": 1, "kind": "absolute_utc"},
    )
    descriptor = SeriesDescriptor(
        acquisition=acquisition,
        metric_id=uuid4(),
        metric_version=1,
        unit_id=uuid4(),
        unit_symbol="g/L",
        method="HPLC",
        basis="whole broth",
        catalog_fingerprint="a" * 64,
        view=SeriesView(frame="run_relative"),
    )
    renamed = descriptor.model_copy(
        update={
            "acquisition": acquisition.model_copy(
                update={
                    "instrument_label": "Probe 2",
                    "channel_label": "channel A",
                    "technical_replicate_label": "2",
                }
            )
        }
    )
    assert renamed.series_id() == descriptor.series_id()
    assert (
        SeriesDescriptor.model_validate_json(descriptor.model_dump_json()).series_id()
        == descriptor.series_id()
    )
    variants = [
        {"acquisition": acquisition.model_copy(update={"id": uuid4()})},
        {"metric_id": uuid4()},
        {"metric_version": 2},
        {"unit_id": uuid4()},
        {"method": "enzymatic"},
        {"basis": "dry mass"},
        {"catalog_fingerprint": "b" * 64},
        {"view": SeriesView(frame="absolute")},
        {
            "view": SeriesView(
                frame="anchor_relative",
                anchor_event_id=uuid4(),
                anchor_event_type="inoculation",
                anchor_ts_utc=datetime.now(timezone.utc),
            )
        },
    ]
    identities = {descriptor.model_copy(update=update).series_id() for update in variants}
    assert len(identities) == len(variants)
    assert descriptor.series_id() not in identities


@pytest.mark.integration
def test_run_pages_project_experiment_names_and_count_only_matching_runs(
    development_db, api_client
):
    db = development_db
    feed, strain = uuid4(), uuid4()
    db.add_all(
        [
            Experiment(id=feed, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Feed study"),
            Experiment(id=strain, workspace_id=DEVELOPMENT_SANDBOX_ID, name="Strain screen"),
        ]
    )
    db.flush()
    ids = [uuid4() for _ in range(5)]
    for id_, name, experiment in zip(
        ids, ["A", "B", "C", "D", "E"], [feed, None, strain, None, None], strict=True
    ):
        db.add(
            Run(id=id_, workspace_id=DEVELOPMENT_SANDBOX_ID, name=name, experiment_id=experiment)
        )
    db.commit()
    client = api_client()

    def page(offset, **filters):
        result = client.get(
            "/api/runs", params={"sort": "name", "order": "asc", "offset": offset, **filters}
        )
        assert result.status_code == 200, result.text
        return result.json()

    pages = [page(offset, ids=[str(uid) for uid in ids[:3]], limit=2) for offset in (0, 2)]
    assert [p["total"] for p in pages] == [3, 3]
    assert [
        (r["name"], r["experiment_id"], r["experiment_name"]) for p in pages for r in p["runs"]
    ] == [("A", str(feed), "Feed study"), ("B", None, None), ("C", str(strain), "Strain screen")]
    unassigned = [
        page(offset, ids=[str(uid) for uid in ids[:4]], unassigned=True, limit=1)
        for offset in range(3)
    ]
    assert [p["total"] for p in unassigned] == [2, 2, 2]
    assert [[r["id"] for r in p["runs"]] for p in unassigned] == [[str(ids[1])], [str(ids[3])], []]


@pytest.mark.parametrize(
    "field,max_length",
    [("event_type", 50), ("event_ts_raw", 100), ("time_source", 20), ("timezone", 64)],
)
def test_overlong_run_event_field_returns_422(field, max_length, api_client, principal_factory):
    principal = principal_factory("technician")
    client = api_client(principal=principal, authorization=principal, lifespan=False)
    response = client.post(
        f"/api/runs/{uuid4()}/events",
        json={"event_type": "note", field: "a" * (max_length + 1)},
        headers={"Idempotency-Key": "overlong-event"},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["body", field]
