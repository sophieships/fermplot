"""Session and query doubles shared by the endpoint and service suites.

`FakeQuery` records the criteria it is handed instead of evaluating them, so the rows a
test hands it come back whatever the code under test filtered on. Identity lookups need
the opposite and use `identity_doubles.FakeQuery`, which evaluates every criterion.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, ClassVar
from uuid import UUID, uuid4

from app.models.domain import (
    CurationAction,
    DataSource,
    IngestionJob,
    MeasurementType,
    MetricMapping,
    Unit,
    UnitAlias,
)
from app.services.ingestion_pipeline import IngestionPipeline
from tests.identity_doubles import FakeQuery as FilteringQuery

_UNSET = object()


def metric_identity(measurement, metric) -> tuple[str | None, str | None, str | None]:
    """Return the variable name, display name and unit of a curated row and its metric."""
    metadata = measurement.measurement_metadata or {}
    variable_name = getattr(metric, "code", None) or metadata.get("variable_name")
    if not variable_name:
        return None, None, None
    display_name = (
        metadata.get("variable_display_name") or getattr(metric, "name", None) or variable_name
    )
    return variable_name, display_name, metadata.get("unit_symbol")


class FakeQuery:
    """Chainable query double that records its criteria and pages preset rows."""

    def __init__(self, items=(), *, first: Any = _UNSET, count_value: int | None = None):
        self.items = list(items)
        self.criteria: list[Any] = []
        self.filter_calls = 0
        self.locked = False
        self._first = first
        self._count_value = count_value
        self._offset = 0
        self._limit: int | None = None

    def filter(self, *criteria, **_kwargs):
        self.filter_calls += 1
        self.criteria.extend(criteria)
        return self

    def _chain(self, *_args, **_kwargs):
        return self

    join = _chain
    outerjoin = _chain
    select_from = _chain
    order_by = _chain
    group_by = _chain
    having = _chain
    distinct = _chain
    options = _chain
    populate_existing = _chain
    add_columns = _chain

    def with_for_update(self, *_args, **_kwargs):
        self.locked = True
        return self

    def offset(self, offset):
        self._offset = offset
        return self

    def limit(self, limit):
        self._limit = limit
        return self

    def count(self):
        return len(self.items) if self._count_value is None else self._count_value

    def _page(self):
        end = None if self._limit is None else self._offset + self._limit
        return self.items[self._offset : end]

    def all(self):
        return self._page()

    def one(self):
        (item,) = self.items
        return item

    def first(self):
        if self._first is not _UNSET:
            return self._first
        page = self._page()
        return page[0] if page else None


class FakeLookupDB:
    """Session double answering every query with one row list, and `get` from preset rows."""

    def __init__(self, query_rows=(), gets=None):
        self.query_rows = list(query_rows)
        self.gets = {model: list(rows) for model, rows in (gets or {}).items()}

    def get(self, model, object_id):
        rows = self.gets.get(model, self.query_rows)
        return next((row for row in rows if getattr(row, "id", None) == object_id), None)

    def query(self, *_entities):
        return FakeQuery(self.query_rows)


class _NoopTransaction:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


class FakePipeline(IngestionPipeline):
    """Ingestion pipeline double that records reprocess calls and completes the job."""

    calls: ClassVar[list] = []
    should_fail = False
    replay_summary: ClassVar[dict] = {"replayed_action_ids": [], "orphaned_action_ids": []}

    @classmethod
    def reset(cls):
        """Forget recorded calls and restore the succeeding, empty-replay defaults."""
        cls.calls = []
        cls.should_fail = False
        cls.replay_summary = {"replayed_action_ids": [], "orphaned_action_ids": []}

    def __init__(self, db, workspace_id=None, **kwargs):
        self.db = db
        self.workspace_id = workspace_id

    def reprocess(
        self,
        data_source_id,
        actor,
        ctx=None,
        job=None,
        workspace_id=None,
    ):
        FakePipeline.calls.append(
            {
                "data_source_id": data_source_id,
                "actor": actor,
                "ctx": ctx,
                "job": job,
                "workspace_id": workspace_id,
            }
        )
        if FakePipeline.should_fail:
            raise RuntimeError("source file missing")
        if job is not None:
            job.status = "completed"
            job.current_step = "curate"
            job.error_message = None
            details = dict(job.step_details or {})
            details["curation_replay"] = dict(FakePipeline.replay_summary)
            job.step_details = details
            return job
        return SimpleNamespace(
            id=uuid4(),
            data_source_id=UUID(str(data_source_id)),
            status="completed",
            current_step="curate",
            error_message=None,
        )


class DatabaseClockDouble:
    """Answers the ingestion worker's database clock read, pinned when ``database_clock`` is set."""

    database_clock: datetime | None = None

    def scalar(self, statement):
        return self.database_clock or datetime.now(timezone.utc)


class FakeRemapSession(DatabaseClockDouble):
    """Session double over the rows a metric remap reads and writes."""

    def __init__(
        self,
        *,
        mapping,
        metrics,
        units,
        data_source,
        raw_count=3,
        curated_count=3,
    ):
        self.mapping = mapping
        self.metrics = {metric.id: metric for metric in metrics}
        self.metrics_by_code = {metric.code: metric for metric in metrics}
        self.units = {unit.id: unit for unit in units}
        self.units_by_symbol = {unit.symbol: unit for unit in units}
        self.data_source = data_source
        self.raw_count = raw_count
        self.curated_count = curated_count
        self.actions = {}
        self.jobs = {}
        self.added = []
        self.flush_count = 0
        self.commit_count = 0
        self.rollback_count = 0

    def get(self, model, value):
        key = value if isinstance(value, UUID) else UUID(str(value))
        if model is MetricMapping and key == self.mapping.id:
            return self.mapping
        if model is MeasurementType:
            return self.metrics.get(key)
        if model is Unit:
            return self.units.get(key)
        if model is DataSource and key == self.data_source.id:
            return self.data_source
        if model is CurationAction:
            return self.actions.get(key)
        if model is IngestionJob:
            return self.jobs.get(key)
        return None

    def query(self, model, *columns):
        if columns:
            return FakeQuery([(self.raw_count, self.curated_count)])
        if model is CurationAction:
            return FilteringQuery(self.actions.values())
        if model is MetricMapping:
            return FakeQuery([self.mapping])
        if model is MeasurementType:
            return FakeQuery(list(self.metrics_by_code.values()))
        if model is Unit:
            return FakeQuery(list(self.units_by_symbol.values()))
        if model is UnitAlias:
            return FakeQuery([])
        raise AssertionError(f"Unexpected query for {model!r}")

    def add(self, value):
        if isinstance(value, CurationAction):
            if value.id is None:
                value.id = uuid4()
            if not isinstance(value.created_at, datetime):
                value.created_at = self.scalar(None)
            self.actions[value.id] = value
        if isinstance(value, IngestionJob) and value.id is None:
            value.id = uuid4()
        if isinstance(value, IngestionJob):
            self.jobs[value.id] = value
        self.added.append(value)

    def execute(self, statement):
        self.added.append(statement)
        inserted_id = len(self.added)
        return SimpleNamespace(scalar_one_or_none=lambda: inserted_id)

    def flush(self):
        self.flush_count += 1

    def commit(self):
        self.commit_count += 1

    def rollback(self):
        self.rollback_count += 1

    def begin_nested(self):
        return _NoopTransaction()


def remap_fixture(workspace_id: UUID) -> SimpleNamespace:
    """A `FakeRemapSession` over a mapping, its two metrics and a unit."""
    data_source_id = uuid4()
    data_source = DataSource(
        id=data_source_id,
        workspace_id=workspace_id,
        run_id=uuid4(),
        source_type="csv_upload",
        source_name="remap.csv",
    )
    old_metric = MeasurementType(
        id=uuid4(),
        code="old_metric",
        name="Old Metric",
        current_version=1,
        is_active=True,
    )
    new_metric = MeasurementType(
        id=uuid4(),
        code="new_metric",
        name="New Metric",
        current_version=1,
        is_active=True,
    )
    unit = Unit(id=uuid4(), symbol="AU", name="absorbance unit", unit_type="signal")
    mapping = MetricMapping(
        id=uuid4(),
        data_source_id=data_source_id,
        column_name="OD 600 (AU)",
        measurement_type_id=old_metric.id,
        unit_id=None,
        resolution_method="fuzzy",
        confidence=0.0,
        candidates_json=["old_metric"],
        is_confirmed=False,
    )
    db = FakeRemapSession(
        mapping=mapping,
        metrics=[new_metric, old_metric],
        units=[unit],
        data_source=data_source,
    )
    return SimpleNamespace(
        db=db,
        data_source=data_source,
        mapping=mapping,
        old_metric=old_metric,
        new_metric=new_metric,
        unit=unit,
    )
