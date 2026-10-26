"""Tests for metric mapping review API endpoints."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.endpoints.metric_mappings import (
    confirm_metric_mapping,
    list_data_source_metric_mappings,
    list_run_metric_mappings,
    update_metric_mapping,
)
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    DataSource,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
    UnitAlias,
    UploadedFile,
)
from app.schemas.metric_mappings import MetricMappingUpdate
from tests.db_doubles import FakeQuery
from tests.identity_doubles import FakeQuery as FilteringQuery


class FakeMappingDb:
    """Small in-memory DB facade for mapping review endpoint tests."""

    def __init__(
        self,
        *,
        run: Run,
        data_source: DataSource,
        mappings: list[MetricMapping],
        metrics: list[MeasurementType],
        units: list[Unit],
        raw_rows: list[MeasurementRaw],
        uploaded_file: UploadedFile | None = None,
    ):
        self.run = run
        self.data_source = data_source
        self.mappings = mappings
        self.metrics = metrics
        self.units = units
        self.raw_rows = raw_rows
        self.uploaded_file = uploaded_file
        self.commits = 0
        self.refreshed = []
        self.queries = {}

    def get(self, model, identifier):
        if model is Run and identifier == self.run.id:
            return self.run
        if model is DataSource and identifier == self.data_source.id:
            return self.data_source
        if model is MetricMapping:
            return next(
                (mapping for mapping in self.mappings if mapping.id == identifier),
                None,
            )
        if model is Unit:
            return next((unit for unit in self.units if unit.id == identifier), None)
        return None

    def query(self, *models):
        model = models[0]
        if len(models) == 7:
            numeric_values = [
                raw.value_numeric for raw in self.raw_rows if raw.value_numeric is not None
            ]
            time_values = [raw.time_hours for raw in self.raw_rows if raw.time_hours is not None]
            query = FakeQuery(
                [
                    SimpleNamespace(
                        data_source_id=self.data_source.id,
                        column_name=self.raw_rows[0].column_name,
                        raw_count=len(self.raw_rows),
                        time_hours_min=min(time_values) if time_values else None,
                        time_hours_max=max(time_values) if time_values else None,
                        value_numeric_min=(min(numeric_values) if numeric_values else None),
                        value_numeric_max=(max(numeric_values) if numeric_values else None),
                    )
                ]
                if self.raw_rows
                else []
            )
        elif len(models) == 3:
            query = FakeQuery(
                [
                    SimpleNamespace(
                        data_source_id=self.data_source.id,
                        column_name=raw.column_name,
                        unit_raw=raw.unit_raw,
                    )
                    for raw in self.raw_rows
                    if raw.unit_raw
                ]
            )
        elif model is Run:
            query = FilteringQuery([self.run])
        elif model is DataSource:
            query = FilteringQuery([self.data_source])
        elif model is MetricMapping:
            query = FakeQuery(self.mappings)
        elif model is MeasurementType:
            query = FakeQuery(self.metrics)
        elif model is Unit:
            query = FakeQuery(self.units)
        elif model is UnitAlias:
            query = FakeQuery([])
        elif model is UploadedFile:
            query = FakeQuery([self.uploaded_file] if self.uploaded_file else [])
        elif model is MeasurementRaw:
            query = FakeQuery(self.raw_rows)
        else:
            raise AssertionError(f"Unexpected query for {model!r}")
        self.queries.setdefault(model, []).append(query)
        return query

    def commit(self):
        self.commits += 1

    def refresh(self, instance):
        self.refreshed.append(instance)


def _mapping_fixture():
    now = datetime.now(timezone.utc)
    run_id = uuid4()
    data_source_id = uuid4()
    uploaded_file_id = uuid4()
    unit_id = uuid4()
    metric_id = uuid4()
    candidate_id = uuid4()
    workspace_id = uuid4()
    run = Run(id=run_id, workspace_id=workspace_id, name="Mapping Run", timezone="UTC")
    data_source = DataSource(
        id=data_source_id,
        workspace_id=workspace_id,
        run_id=run_id,
        uploaded_file_id=uploaded_file_id,
        source_type="csv_upload",
        source_name="mapping.csv",
        checksum="checksum",
        ingested_at=now,
    )
    uploaded_file = UploadedFile(
        id=uploaded_file_id,
        filename="mapping.csv",
        file_path="/tmp/mapping.csv",
        file_size=128,
        status="completed",
    )
    unit = Unit(id=unit_id, symbol="AU", name="absorbance unit", unit_type="signal")
    metric = MeasurementType(
        id=metric_id,
        code="od_600",
        name="OD 600",
        current_version=2,
        is_reviewed=False,
    )
    candidate = MeasurementType(
        id=candidate_id,
        code="optical_density",
        name="Optical Density",
        current_version=1,
        is_reviewed=True,
    )
    mapping = MetricMapping(
        id=uuid4(),
        data_source_id=data_source_id,
        column_name="OD 600 (AU)",
        measurement_type_id=metric_id,
        unit_id=unit_id,
        unit_resolution="resolved",
        unit_symbol_raw="AU",
        resolution_method="auto_created",
        confidence=0.0,
        candidates_json=["optical_density"],
        is_confirmed=False,
        created_at=now,
        updated_at=now,
    )
    raw_rows = [
        MeasurementRaw(
            id=uuid4(),
            job_id=uuid4(),
            data_source_id=data_source_id,
            row_index=0,
            column_name="OD 600 (AU)",
            time_raw="0",
            time_hours=0.0,
            value_raw="0.1",
            value_numeric=0.1,
            unit_raw="AU",
        ),
        MeasurementRaw(
            id=uuid4(),
            job_id=uuid4(),
            data_source_id=data_source_id,
            row_index=1,
            column_name="OD 600 (AU)",
            time_raw="1",
            time_hours=1.0,
            value_raw="0.5",
            value_numeric=0.5,
            unit_raw="AU",
        ),
    ]
    db = FakeMappingDb(
        run=run,
        data_source=data_source,
        mappings=[mapping],
        metrics=[metric, candidate],
        units=[unit],
        raw_rows=raw_rows,
        uploaded_file=uploaded_file,
    )
    return SimpleNamespace(
        db=db,
        run=run,
        data_source=data_source,
        mapping=mapping,
        metric=metric,
        candidate=candidate,
        unit=unit,
    )


def test_list_run_metric_mappings_returns_review_table_context(http_request, principal_factory):
    fixture = _mapping_fixture()

    result = list_run_metric_mappings(
        request=http_request(path=f"/api/runs/{fixture.run.id}/metric-mappings"),
        run_id=fixture.run.id,
        confirmation_state="all",
        resolution_method=None,
        limit=100,
        offset=0,
        principal=principal_factory("viewer", workspace_id=fixture.run.workspace_id),
        db=fixture.db,
    )

    assert result.total == 1
    row = result.mappings[0]
    assert row.original_column == "OD 600 (AU)"
    assert row.current_metric.code == "od_600"
    assert row.current_metric.is_reviewed is False
    assert row.unit is not None
    assert row.unit.symbol == "AU"
    assert row.candidates[0].code == "optical_density"
    assert row.candidates[0].display_name == "Optical Density"
    assert row.data_source.uploaded_filename == "mapping.csv"
    assert row.source_data_context.raw_count == 2
    assert row.source_data_context.value_numeric_max == 0.5


@pytest.mark.integration
def test_data_source_mapping_review_filters_select_by_confirmation_and_method(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    states = {
        "confirmed auto": (True, "auto_created"),
        "unconfirmed auto": (False, "auto_created"),
        "confirmed exact": (True, "exact"),
        "unconfirmed manual": (False, "manual"),
    }
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            metric = MeasurementType(
                id=uuid4(), code="review_filter_metric", name="Review Filter Metric",
                current_version=1,
            )
            run = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Review Run")
            db.add_all([metric, run])
            db.flush()
            sources = []
            for label in ("reviewed", "sibling"):
                uploaded = UploadedFile(
                    id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, filename=f"{label}.csv",
                    file_size=0, status="completed",
                )
                db.add(uploaded)
                db.flush()
                source = DataSource(
                    id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, run_id=run.id,
                    uploaded_file_id=uploaded.id, source_type="csv_upload",
                    source_name=f"{label}.csv",
                )
                db.add(source)
                sources.append(source)
            db.flush()
            reviewed, sibling = sources
            for source in sources:
                for column_name, (is_confirmed, method) in states.items():
                    db.add(
                        MetricMapping(
                            id=uuid4(),
                            data_source_id=source.id,
                            column_name=column_name,
                            measurement_type_id=metric.id,
                            resolution_method=method,
                            confidence=100,
                            is_confirmed=is_confirmed,
                        )
                    )
            db.commit()
            reviewed_id = reviewed.id

        with TestClient(app) as client:
            for confirmation_state in ("all", "confirmed", "unconfirmed"):
                for resolution_method in (None, "auto_created"):
                    params = {"confirmation_state": confirmation_state}
                    if resolution_method is not None:
                        params["resolution_method"] = resolution_method
                    response = client.get(
                        f"/api/data-sources/{reviewed_id}/metric-mappings", params=params
                    )
                    assert response.status_code == 200
                    expected = {
                        column_name
                        for column_name, (is_confirmed, method) in states.items()
                        if confirmation_state == "all"
                        or is_confirmed == (confirmation_state == "confirmed")
                        if resolution_method is None or method == resolution_method
                    }
                    body = response.json()
                    assert body["total"] == len(expected), params
                    assert {
                        mapping["original_column"] for mapping in body["mappings"]
                    } == expected, params
                    assert {
                        mapping["data_source"]["id"] for mapping in body["mappings"]
                    } == {str(reviewed_id)}, params
    finally:
        engine.dispose()


def test_large_raw_rows_response_bounded(http_request, principal_factory):
    fixture = _mapping_fixture()
    job_id = uuid4()
    fixture.db.raw_rows = [
        MeasurementRaw(
            id=uuid4(),
            job_id=job_id,
            data_source_id=fixture.data_source.id,
            row_index=index,
            column_name=fixture.mapping.column_name,
            time_raw=str(index),
            time_hours=float(index),
            value_raw=str(index / 10),
            value_numeric=index / 10,
            unit_raw="AU",
        )
        for index in range(10_050)
    ]

    result = list_data_source_metric_mappings(
        request=http_request(path=f"/api/data-sources/{fixture.data_source.id}/metric-mappings"),
        data_source_id=fixture.data_source.id,
        confirmation_state="all",
        resolution_method=None,
        limit=100,
        offset=0,
        principal=principal_factory("viewer", workspace_id=fixture.run.workspace_id),
        db=fixture.db,
    )

    context = result.mappings[0].source_data_context
    assert context.raw_count == 10_050
    assert context.time_hours_min == 0.0
    assert context.time_hours_max == 10_049.0
    assert context.value_numeric_min == 0.0
    assert context.value_numeric_max == 1004.9
    assert context.unit_raw_values == ["AU"]
    assert len(context.sample_values) == 5
    assert [sample.row_index for sample in context.sample_values] == [0, 1, 2, 3, 4]


def test_update_metric_mapping_uses_existing_metric_and_confirms(monkeypatch, principal_factory, http_request):
    fixture = _mapping_fixture()
    manual_metric = MeasurementType(
        id=uuid4(),
        code="biomass_od_600",
        name="Biomass OD 600",
        current_version=4,
        is_reviewed=True,
        is_active=True,
    )
    percent_unit = Unit(
        id=uuid4(),
        symbol="%",
        name="percent",
        unit_type="fraction",
    )
    fixture.db.metrics = [manual_metric, fixture.metric, fixture.candidate]
    fixture.db.units = [percent_unit, fixture.unit]
    audit_calls = []
    monkeypatch.setattr(
        "app.api.endpoints.metric_mappings.log_event",
        lambda *args, **kwargs: audit_calls.append(kwargs),
    )

    result = update_metric_mapping(
        request=http_request(method="PATCH", path=f"/api/metric-mappings/{fixture.mapping.id}"),
        mapping_id=fixture.mapping.id,
        payload=MetricMappingUpdate(
            measurement_type_code="biomass_od_600",
            unit_symbol="%",
            candidates=[],
            confirm=True,
        ),
        actor=principal_factory(
            "technician",
            display_name="mapping-reviewer",
            workspace_id=fixture.run.workspace_id,
        ),
        db=fixture.db,
    )

    assert result.current_metric.code == "biomass_od_600"
    assert result.unit is not None
    assert result.unit.symbol == "%"
    assert result.resolution_method == "manual"
    assert result.is_confirmed is True
    assert fixture.mapping.measurement_type_id == manual_metric.id
    assert fixture.mapping.unit_id == percent_unit.id
    assert fixture.mapping.unit_resolution == "resolved"
    assert result.unit_resolution == "resolved"
    assert fixture.mapping.candidates_json == []
    assert fixture.db.commits == 1
    assert audit_calls[0]["target_type"] == "metric_mapping"


def test_confirming_an_assumed_default_unit_stops_the_assumption(monkeypatch, principal_factory, http_request):
    fixture = _mapping_fixture()
    fixture.mapping.unit_resolution = "absent_default"
    fixture.mapping.unit_symbol_raw = None
    monkeypatch.setattr(
        "app.api.endpoints.metric_mappings.log_event",
        lambda *args, **kwargs: None,
    )

    result = update_metric_mapping(
        request=http_request(method="PATCH", path=f"/api/metric-mappings/{fixture.mapping.id}"),
        mapping_id=fixture.mapping.id,
        payload=MetricMappingUpdate(unit_id=fixture.unit.id),
        actor=principal_factory(
            "technician",
            display_name="mapping-reviewer",
            workspace_id=fixture.run.workspace_id,
        ),
        db=fixture.db,
    )

    assert fixture.mapping.unit_id == fixture.unit.id
    assert fixture.mapping.unit_resolution == "resolved"
    assert result.resolution_method == "manual"


@pytest.mark.parametrize("resolution", ["resolved", "explicit_unresolved"])
def test_clearing_a_unit_records_that_none_is_supplied(monkeypatch, resolution, principal_factory, http_request):
    fixture = _mapping_fixture()
    fixture.mapping.unit_resolution = resolution
    if resolution == "explicit_unresolved":
        fixture.mapping.unit_id = None
        fixture.mapping.unit_symbol_raw = "unknown-unit"
        fixture.mapping.is_confirmed = True
    monkeypatch.setattr(
        "app.api.endpoints.metric_mappings.log_event",
        lambda *args, **kwargs: None,
    )

    update_metric_mapping(
        request=http_request(method="PATCH", path=f"/api/metric-mappings/{fixture.mapping.id}"),
        mapping_id=fixture.mapping.id,
        payload=MetricMappingUpdate(clear_unit=True),
        actor=principal_factory(
            "technician",
            display_name="mapping-reviewer",
            workspace_id=fixture.run.workspace_id,
        ),
        db=fixture.db,
    )

    assert fixture.mapping.unit_id is None
    assert fixture.mapping.unit_resolution == "absent"
    assert fixture.db.commits == 1


def test_update_metric_mapping_noop_does_not_relabel_or_audit(monkeypatch, principal_factory, http_request):
    fixture = _mapping_fixture()
    fixture.mapping.resolution_method = "exact"
    fixture.mapping.confidence = 100.0
    fixture.mapping.candidates_json = []
    audit_calls = []
    monkeypatch.setattr(
        "app.api.endpoints.metric_mappings.log_event",
        lambda *args, **kwargs: audit_calls.append(kwargs),
    )

    result = update_metric_mapping(
        request=http_request(method="PATCH", path=f"/api/metric-mappings/{fixture.mapping.id}"),
        mapping_id=fixture.mapping.id,
        payload=MetricMappingUpdate(
            measurement_type_code="od_600",
            unit_symbol="AU",
            confidence=100.0,
            candidates=[],
        ),
        actor=principal_factory(
            "technician",
            display_name="mapping-reviewer",
            workspace_id=fixture.run.workspace_id,
        ),
        db=fixture.db,
    )

    assert result.resolution_method == "exact"
    assert fixture.mapping.resolution_method == "exact"
    assert fixture.db.commits == 0
    assert audit_calls == []


def test_confirm_metric_mapping_sets_persistent_confirmation(monkeypatch, principal_factory, http_request):
    fixture = _mapping_fixture()
    audit_calls = []
    monkeypatch.setattr(
        "app.api.endpoints.metric_mappings.log_event",
        lambda *args, **kwargs: audit_calls.append(kwargs),
    )

    result = confirm_metric_mapping(
        request=http_request(method="POST", path=f"/api/metric-mappings/{fixture.mapping.id}/confirm"),
        mapping_id=fixture.mapping.id,
        payload=None,
        actor=principal_factory(
            "technician",
            display_name="mapping-reviewer",
            workspace_id=fixture.run.workspace_id,
        ),
        db=fixture.db,
    )

    assert result.is_confirmed is True
    assert fixture.mapping.is_confirmed is True
    assert fixture.db.commits == 1
    assert audit_calls[0]["action"] == "review"


def test_metric_mapping_routes_require_auth(client):
    response = client.get(f"/api/runs/{uuid4()}/metric-mappings")

    assert response.status_code == 401


def test_metric_mapping_route_registered_with_auth_override(api_client, principal_factory):
    fixture = _mapping_fixture()
    actor = principal_factory(
        "viewer",
        display_name="mapping-reviewer",
        workspace_id=fixture.run.workspace_id,
    )
    test_client = api_client(principal=actor, authorization=actor, db=fixture.db)
    response = test_client.get(f"/api/runs/{fixture.run.id}/metric-mappings")

    assert response.status_code == 200
    assert response.json()["mappings"][0]["current_metric"]["code"] == "od_600"


@pytest.mark.parametrize(
    ("path", "body", "detail"),
    [
        (
            "",
            {"unit_symbol": "no-such-unit"},
            {"code": "unit_not_found", "message": "Unit 'no-such-unit' not found"},
        ),
        (
            "/confirm",
            None,
            {
                "code": "mapping_unresolved",
                "message": "Unresolved mappings must be assigned a metric before confirmation",
            },
        ),
    ],
    ids=["unknown_unit", "unresolved_confirm"],
)
def test_mapping_write_refusals_carry_their_code(api_client, principal_factory, path, body, detail):
    fixture = _mapping_fixture()
    if path:
        fixture.mapping.measurement_type_id = None
    actor = principal_factory("technician", workspace_id=fixture.run.workspace_id)
    test_client = api_client(principal=actor, authorization=actor, db=fixture.db)
    url = f"/api/metric-mappings/{fixture.mapping.id}{path}"
    response = test_client.post(url) if path else test_client.patch(url, json=body)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == detail
    assert fixture.db.commits == 0
