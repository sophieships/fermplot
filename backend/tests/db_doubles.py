"""Session and query doubles shared by the endpoint and service suites.

`FakeQuery` records the criteria it is handed instead of evaluating them, so the rows a
test hands it come back whatever the code under test filtered on. Identity lookups need
the opposite and use `identity_doubles.FakeQuery`, which evaluates every criterion.
"""

from __future__ import annotations

from typing import Any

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
