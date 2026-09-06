"""Tests for metric mapping review API endpoints."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from fastapi.testclient import TestClient
from starlette.requests import Request

from app.api.endpoints.metric_mappings import (
    confirm_metric_mapping,
    list_data_source_metric_mappings,
    list_run_metric_mappings,
    update_metric_mapping,
)
from app.core.auth import require_auth
from app.db.database import get_db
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
from app.schemas.auth import Principal
from app.schemas.metric_mappings import MetricMappingUpdate


def _principal() -> Principal:
    return Principal(
        id=uuid4(),
        display_name="mapping-reviewer",
        principal_type="service",
        roles=["admin"],
    )


def _request(method: str = "GET", path: str = "/api/runs/run-1/metric-mappings") -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


class FakeQuery:
    """Minimal query object for mapping endpoint tests."""

    def __init__(self, items):
        self.items = list(items)
        self.filters = []

    def filter(self, *args, **kwargs):
        self.filters.extend(args)
        return self

    def order_by(self, *args, **kwargs):
        return self

    def group_by(self, *args, **kwargs):
        return self

    def distinct(self):
        return self

    def offset(self, offset):
        self.items = self.items[offset:]
        return self

    def limit(self, limit):
        self.items = self.items[:limit]
        return self

    def count(self):
        return len(self.items)

    def all(self):
        return self.items

    def first(self):
        return self.items[0] if self.items else None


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
        elif model is DataSource:
            query = FakeQuery([self.data_source])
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
    run = Run(id=run_id, name="Mapping Run", timezone="UTC")
    data_source = DataSource(
        id=data_source_id,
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


def test_list_run_metric_mappings_returns_review_table_context():
    fixture = _mapping_fixture()

    result = list_run_metric_mappings(
        request=_request(path=f"/api/runs/{fixture.run.id}/metric-mappings"),
        run_id=fixture.run.id,
        confirmation_state="all",
        resolution_method=None,
        limit=100,
        offset=0,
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


def test_list_data_source_metric_mappings_applies_review_filters():
    fixture = _mapping_fixture()

    result = list_data_source_metric_mappings(
        request=_request(path=f"/api/data-sources/{fixture.data_source.id}/metric-mappings"),
        data_source_id=fixture.data_source.id,
        confirmation_state="confirmed",
        resolution_method="auto_created",
        limit=100,
        offset=0,
        db=fixture.db,
    )

    assert result.total == 1
    mapping_query = fixture.db.queries[MetricMapping][0]
    filter_text = " ".join(str(arg) for arg in mapping_query.filters)
    assert "metric_mappings.data_source_id IN" in filter_text
    assert "metric_mappings.is_confirmed IS true" in filter_text
    assert "metric_mappings.resolution_method" in filter_text


def test_large_raw_rows_response_bounded():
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
        request=_request(path=f"/api/data-sources/{fixture.data_source.id}/metric-mappings"),
        data_source_id=fixture.data_source.id,
        confirmation_state="all",
        resolution_method=None,
        limit=100,
        offset=0,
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


def test_update_metric_mapping_uses_existing_metric_and_confirms(monkeypatch):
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
        request=_request(method="PATCH", path=f"/api/metric-mappings/{fixture.mapping.id}"),
        mapping_id=fixture.mapping.id,
        payload=MetricMappingUpdate(
            measurement_type_code="biomass_od_600",
            unit_symbol="%",
            candidates=[],
            confirm=True,
        ),
        actor=_principal(),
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


def test_confirming_an_assumed_default_unit_stops_the_assumption(monkeypatch):
    fixture = _mapping_fixture()
    fixture.mapping.unit_resolution = "absent_default"
    fixture.mapping.unit_symbol_raw = None
    monkeypatch.setattr(
        "app.api.endpoints.metric_mappings.log_event",
        lambda *args, **kwargs: None,
    )

    result = update_metric_mapping(
        request=_request(method="PATCH", path=f"/api/metric-mappings/{fixture.mapping.id}"),
        mapping_id=fixture.mapping.id,
        payload=MetricMappingUpdate(unit_id=fixture.unit.id),
        actor=_principal(),
        db=fixture.db,
    )

    assert fixture.mapping.unit_id == fixture.unit.id
    assert fixture.mapping.unit_resolution == "resolved"
    assert result.resolution_method == "manual"


@pytest.mark.parametrize("resolution", ["resolved", "explicit_unresolved"])
def test_clearing_a_unit_records_that_none_is_supplied(monkeypatch, resolution):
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
        request=_request(method="PATCH", path=f"/api/metric-mappings/{fixture.mapping.id}"),
        mapping_id=fixture.mapping.id,
        payload=MetricMappingUpdate(clear_unit=True),
        actor=_principal(),
        db=fixture.db,
    )

    assert fixture.mapping.unit_id is None
    assert fixture.mapping.unit_resolution == "absent"
    assert fixture.db.commits == 1


def test_update_metric_mapping_noop_does_not_relabel_or_audit(monkeypatch):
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
        request=_request(method="PATCH", path=f"/api/metric-mappings/{fixture.mapping.id}"),
        mapping_id=fixture.mapping.id,
        payload=MetricMappingUpdate(
            measurement_type_code="od_600",
            unit_symbol="AU",
            confidence=100.0,
            candidates=[],
        ),
        actor=_principal(),
        db=fixture.db,
    )

    assert result.resolution_method == "exact"
    assert fixture.mapping.resolution_method == "exact"
    assert fixture.db.commits == 0
    assert audit_calls == []


def test_confirm_metric_mapping_sets_persistent_confirmation(monkeypatch):
    fixture = _mapping_fixture()
    audit_calls = []
    monkeypatch.setattr(
        "app.api.endpoints.metric_mappings.log_event",
        lambda *args, **kwargs: audit_calls.append(kwargs),
    )

    result = confirm_metric_mapping(
        request=_request(method="POST", path=f"/api/metric-mappings/{fixture.mapping.id}/confirm"),
        mapping_id=fixture.mapping.id,
        payload=None,
        actor=_principal(),
        db=fixture.db,
    )

    assert result.is_confirmed is True
    assert fixture.mapping.is_confirmed is True
    assert fixture.db.commits == 1
    assert audit_calls[0]["action"] == "review"


def test_metric_mapping_routes_require_auth(client):
    response = client.get(f"/api/runs/{uuid4()}/metric-mappings")

    assert response.status_code == 401


def test_metric_mapping_route_registered_with_auth_override():
    fixture = _mapping_fixture()
    app.dependency_overrides[require_auth] = _principal
    app.dependency_overrides[get_db] = lambda: fixture.db
    try:
        with TestClient(app) as test_client:
            response = test_client.get(f"/api/runs/{fixture.run.id}/metric-mappings")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["mappings"][0]["current_metric"]["code"] == "od_600"
