"""Column bindings for the sources in fixtures/instrument-headers.md."""

import csv
from collections import Counter
from pathlib import Path

import pytest

from app.core.csv_processor import CSVProcessor
from app.db.adopt_canonical_units import CanonicalUnitPlan
from app.db.database import SessionLocal
from app.db.development_database import CANONICAL_UNIT_PLANS
from app.db.seeds.analytes import ANALYTE_METRICS
from app.db.seeds.process_signals import PROCESS_SIGNALS
from app.services.column_resolution import resolve_column
from app.services.metric_resolver import MetricResolver
from app.services.unit_resolution import load_unit_resolver
from tests.unit_resolution_support import adopt_default_units

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("fixture", "cases", "minimum_right", "question_limit"),
    [
        ("instrument-headers", 699, 395, 49),
        ("review-headers", 578, 326, 184),
        ("holdout-headers", 100, 63, 30),
        ("annotation-headers", 37, 17, 17),
        ("analyte-headers", 315, 217, 28),
        ("controller-headers", 164, 111, 30),
    ],
)
def test_instrument_headers(requires_postgres, fixture, cases, minimum_right, question_limit):
    defaults = {}
    for path in CANONICAL_UNIT_PLANS:
        defaults.update(CanonicalUnitPlan.model_validate_json(path.read_bytes()).units)
    adopt_default_units({code: unit for code, unit in defaults.items() if unit})
    producer = CSVProcessor()
    errors = []
    seen = set()
    binding_counts = Counter()
    correct = asked = wanted = disputed_targets = 0
    path = Path(__file__).parent / "fixtures" / f"{fixture}.tsv"
    with SessionLocal() as db, path.open(encoding="utf-8") as stream:
        units = load_unit_resolver(db)
        metrics = MetricResolver(db, units)
        for group, headers, row_unit, expected in csv.reader(stream, delimiter="\t"):
            for index, header in enumerate(headers.split("|")):
                key = (header, row_unit if not index else "")
                assert key not in seen
                seen.add(key)
                symbol = row_unit if not index and row_unit else producer.extract_unit(header)
                result = resolve_column(producer, metrics, units, header, symbol)
                actual = (
                    result.metric.code if result.metric else "ask" if result.candidates else "none"
                )
                binding_counts[actual] += 1
                asked += actual == "ask"
                wanted += expected not in {"ask", "none"}
                disputed_targets += actual == "ask" and expected not in {"ask", "none"}
                correct += actual == expected and result.metric is not None
                if actual != expected and (
                    fixture in {"instrument-headers", "annotation-headers"}
                    or result.metric is not None
                ):
                    errors.append((group, header, symbol, expected, actual))
    if fixture == "analyte-headers":
        assert binding_counts["none"] + binding_counts["ask"] >= 60
        assert all(binding_counts[m["code"]] >= 2 for m in ANALYTE_METRICS)
    if fixture == "controller-headers":
        assert all(binding_counts[m["code"]] >= 2 for m in PROCESS_SIGNALS)
    assert len(seen) == cases
    assert not errors, "\n".join(map(str, errors))
    assert correct >= max(minimum_right, 0.85 * wanted)
    assert disputed_targets <= 0.10 * wanted
    # Unknown annotations now require a question even on deliberate negative controls.
    assert asked <= question_limit
