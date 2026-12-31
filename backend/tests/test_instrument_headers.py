"""Column bindings for the sources in fixtures/instrument-headers.md."""

import csv
from pathlib import Path

import pytest

from app.core.csv_processor import CSVProcessor
from app.db.adopt_canonical_units import CanonicalUnitPlan
from app.db.database import SessionLocal
from app.db.development_database import CANONICAL_UNIT_PLANS
from app.services.column_resolution import resolve_column
from app.services.metric_resolver import MetricResolver
from app.services.unit_resolution import load_unit_resolver
from tests.unit_resolution_support import adopt_default_units

pytestmark = pytest.mark.integration


def test_instrument_headers(requires_postgres):
    defaults = {}
    for path in CANONICAL_UNIT_PLANS:
        defaults.update(CanonicalUnitPlan.model_validate_json(path.read_bytes()).units)
    adopt_default_units({code: unit for code, unit in defaults.items() if unit})
    producer = CSVProcessor()
    errors = []
    seen = set()
    path = Path(__file__).parent / "fixtures" / "instrument-headers.tsv"
    with SessionLocal() as db, path.open(encoding="utf-8") as stream:
        units = load_unit_resolver(db)
        metrics = MetricResolver(db, units)
        for group, headers, row_unit, expected in csv.reader(stream, delimiter="\t"):
            for index, header in enumerate(headers.split("|")):
                assert header not in seen
                seen.add(header)
                symbol = row_unit if not index and row_unit else producer.extract_unit(header)
                result = resolve_column(producer, metrics, units, header, symbol)
                actual = (
                    result.metric.code if result.metric else "ask" if result.candidates else "none"
                )
                if actual != expected:
                    errors.append((group, header, symbol, expected, actual))
    assert len(seen) >= 400
    assert not errors, "\n".join(map(str, errors))
