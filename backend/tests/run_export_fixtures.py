"""Shared lazy query doubles and stored channels for run export tests."""

import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from itertools import islice
from types import SimpleNamespace
from typing import ClassVar
from uuid import NAMESPACE_URL, uuid4, uuid5

import numpy as np
import pytest

from app.models.domain import CHANNEL_QUALITY_CODES, MeasurementType
from app.schemas.series import AcquisitionRead
from app.services import run_export_timeseries
from app.services.run_export import iter_run_bundle
from tests.db_doubles import FakeLookupDB

NOW = datetime(2026, 8, 16, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def stub_run_export_catalog(monkeypatch, request):
    """Keep bundle tests focused on exported component contents."""
    for module in (
        "app.services.run_export",
        "app.services.run_export_timeseries",
        "app.services.series_queries",
    ):
        monkeypatch.setattr(f"{module}.scientific_catalog_fingerprint", lambda db: "a" * 64)
    monkeypatch.setattr("app.services.run_detail.run_data_catalog_fingerprint", lambda db: "a" * 64)
    if request.node.get_closest_marker("integration") is None:
        monkeypatch.setattr("app.services.run_export.unit_evidence_fingerprints", lambda db: {})
        monkeypatch.setattr(
            "app.services.run_export_timeseries.unit_evidence_fingerprints", lambda db: {}
        )
    if request.node.get_closest_marker("integration") is None:
        use_channel_doubles(monkeypatch)


def export_run(**overrides):
    values = {
        "id": uuid4(),
        "workspace_id": uuid4(),
        "vessel_id": None,
        "name": "Fed-batch #7",
        "description": "pilot",
        "status": "completed",
        "data_revision": 0,
        "ph_calibration_buffers": None,
        "timezone": "UTC",
        "origin_ts_utc": NOW,
        "origin_kind": "declared",
        "run_start_ts_utc": NOW,
        "run_end_ts_utc": NOW + timedelta(hours=48),
        "duration_hours": 48.0,
        "organism": None,
        "strain": None,
        "operation_mode": None,
        "operation_mode_origin": None,
        "run_metadata": {"program": "alpha"},
        "experiment_id": uuid4(),
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeQuery:
    """Chainable query double replaying preset rows, kept unmaterialized to prove lazy pulls."""

    def __init__(self, rows):
        self._rows = iter(rows)
        self._limit = None
        self._columns = ()

    def add_columns(self, *columns):
        self._columns = columns
        return self

    def limit(self, limit):
        self._limit = limit
        return self

    def _same(self, *args, **kwargs):
        return self

    filter = _same
    join = _same
    outerjoin = _same
    options = _same
    select_from = _same
    order_by = _same
    distinct = _same
    yield_per = _same

    def count(self):
        return len(list(self._rows))

    def all(self):
        rows = list(islice(self._rows, self._limit)) if self._limit else list(self._rows)
        if self._columns:
            return [
                (*(row if isinstance(row, tuple) else (row,)), *([None] * len(self._columns)))
                for row in rows
            ]
        return rows

    def __iter__(self):
        return iter(self._rows)


class FakeExportDB(FakeLookupDB):
    """DB double that dispatches export queries by their selected entities."""

    DISPATCH: ClassVar[dict[tuple[str, ...], str]] = {
        (
            "MeasurementType.code",
            "MeasurementChannel.measurement_type_version",
        ): "metric_versions",
        ("AssayResult",): "assay_projections",
        ("Sample",): "samples",
        ("RunEvent",): "events",
        ("ProcessPhase",): "phases",
        ("CurationAction",): "curation_actions",
        ("AuditLog",): "audit_logs",
        ("DataSource", "UploadedFile"): "data_source_uploads",
    }

    def __init__(self, **rows):
        super().__init__()
        self.rows = rows

    def query(self, *entities):
        signature = tuple(
            entity.__name__ if isinstance(entity, type) else str(entity) for entity in entities
        )
        name = (
            "assays"
            if signature[:4] == ("AssayResult", "Sample", "MeasurementType", "Unit")
            else self.DISPATCH.get(signature)
        )
        if name is None:
            raise AssertionError(f"unexpected export query for {signature}")
        query = FakeQuery(self.rows.get(name, []))
        query.is_single_entity = len(entities) == 1
        return query

    def scalar(self, statement):
        if statement.column_descriptions[0].get("entity") is MeasurementType:
            return None
        return bool(self.rows.get("channels") or self.rows.get("assays"))


def use_channel_doubles(monkeypatch, fetched: list[str] | None = None) -> None:
    """Serve a ``FakeExportDB``'s ``channels`` to the export, recording each metric fetched."""

    def fetch(db, workspace_id, *, run_ids, metric_codes, **_kwargs):
        if fetched is not None:
            fetched.extend(metric_codes)
        return [
            stored for stored in db.rows.get("channels", []) if stored.metric_code in metric_codes
        ]

    monkeypatch.setattr(run_export_timeseries, "fetch_stored_channels", fetch)
    monkeypatch.setattr(
        run_export_timeseries,
        "point_reasons",
        lambda stored, fingerprints: np.full(stored.row_index.size, stored.reason, dtype=object),
    )


def _channel(times, values=None, *, code="od600", display=None, reason=None, quality="good"):
    """Build a stored channel of one metric whose points sit at ``times``."""
    times = np.asarray(times, dtype=np.float64)
    values = np.ones(times.size) if values is None else np.asarray(values, dtype=np.float64)
    acquisition = AcquisitionRead(
        id=uuid5(NAMESPACE_URL, "probe"),
        run_id=uuid5(NAMESPACE_URL, "run"),
        source_kind="timeseries",
        identity_status="recorded",
        native_origin={"schema_version": 1, "kind": "absolute_utc"},
    )
    channel = SimpleNamespace(
        acquisition_id=acquisition.id,
        data_source_id=uuid5(NAMESPACE_URL, "source"),
        column_name=code,
        measurement_type_id=uuid5(NAMESPACE_URL, code),
        measurement_type_version=1,
        unit_id=None,
        variable_display_name=display,
    )
    return SimpleNamespace(
        channel=channel,
        acquisition=acquisition,
        metric_code=code,
        metric_name="OD 600",
        method=None,
        basis=None,
        unit="AU",
        time_hours=times,
        value=values,
        row_index=np.arange(times.size, dtype=np.int64),
        quality=np.full(times.size, CHANNEL_QUALITY_CODES.index(quality), dtype=np.int16),
        reason=reason,
    )


def _bundle(principal_factory, db, run, include, actor=None):
    chunks = list(iter_run_bundle(db, actor or principal_factory("admin"), run, include))
    archive = zipfile.ZipFile(io.BytesIO(b"".join(chunks)))
    assert archive.testzip() is None
    return chunks, archive


def _manifest(archive):
    return json.loads(archive.read("manifest.json"))
