"""Shared lazy query doubles and measurement rows for run export tests."""

from itertools import islice
from types import SimpleNamespace
from typing import ClassVar
from uuid import NAMESPACE_URL, uuid4, uuid5

from app.schemas.series import AcquisitionRead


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


class FakeExportDB:
    """DB double that dispatches export queries by their selected entities."""

    DISPATCH: ClassVar[dict] = {
        (
            "Measurement",
            "MeasurementType",
            "Acquisition",
            "anon_1.ineligibility_reason",
        ): "measurements",
        (
            "MeasurementType.code",
            "Measurement.measurement_type_version",
        ): "metric_versions",
        ("AssayResult",): "assay_projections",
        ("RunEvent",): "events",
        ("ProcessPhase",): "phases",
        ("CurationAction",): "curation_actions",
        ("AuditLog",): "audit_logs",
        ("DataSource", "UploadedFile"): "data_source_uploads",
    }

    def __init__(self, **rows):
        self.rows = rows

    def query(self, *entities):
        signature = tuple(
            entity.__name__ if isinstance(entity, type) else str(entity) for entity in entities
        )
        name = (
            "measurements"
            if signature[:3] == ("Measurement", "MeasurementType", "Acquisition")
            else "assays"
            if signature[:4] == ("AssayResult", "Sample", "MeasurementType", "Unit")
            else self.DISPATCH.get(signature)
        )
        if name is None:
            raise AssertionError(f"unexpected export query for {signature}")
        query = FakeQuery(self.rows.get(name, []))
        query.is_single_entity = len(entities) == 1
        return query

    def scalar(self, statement):
        return bool(self.rows.get("measurements") or self.rows.get("assays"))


def _measurement_row(time_hours, value_numeric=1.0, *, code="od600", display=None, value_text=None):
    measurement = SimpleNamespace(
        id=uuid4(),
        time_hours=time_hours,
        value_numeric=value_numeric,
        value_text=value_text,
        quality="good",
        measurement_metadata={"unit_symbol": "AU", "variable_display_name": display}
        if display
        else {"unit_symbol": "AU"},
    )
    metric = SimpleNamespace(
        id=uuid5(NAMESPACE_URL, code), code=code, name="OD 600", method=None, basis=None
    )
    acquisition = AcquisitionRead(
        id=uuid5(NAMESPACE_URL, "probe"),
        run_id=uuid5(NAMESPACE_URL, "run"),
        source_kind="timeseries",
        identity_status="recorded",
        native_origin={"schema_version": 1, "kind": "absolute_utc"},
    )
    measurement.id = uuid5(NAMESPACE_URL, str(time_hours))
    measurement.acquisition_id = acquisition.id
    measurement.measurement_type_version = 1
    measurement.unit_id = None
    measurement.observation_origin = {"kind": "manual_entry", "entry_id": str(measurement.id)}
    return (measurement, metric, acquisition, None, "AU")
