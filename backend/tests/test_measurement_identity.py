"""Coverage for measurement-row metric filtering and type-id resolution."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.core.measurement_identity import metric_filter, resolve_metric_type_ids
from app.models.domain import Measurement, MeasurementType


def _compiled_metric_filter(metric_codes: list[str], type_ids: list) -> str:
    statement = select(Measurement.id).where(metric_filter(metric_codes, type_ids))
    return str(
        statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def test_metric_filter_prunes_on_the_measurement_row():
    sql = _compiled_metric_filter(["vcd"], [uuid4()])

    assert "measurements.measurement_type_id IN" in sql
    assert "measurements.measurement_type_id IS NULL" in sql
    assert "measurement_types" not in sql


def test_metric_filter_with_no_resolved_ids_only_matches_legacy_rows():
    sql = _compiled_metric_filter(["vcd"], [])

    assert "measurements.measurement_type_id IS NULL" in sql
    assert "measurements.metadata ->> 'variable_name'" in sql


@pytest.mark.integration
def test_resolve_metric_type_ids_returns_only_known_codes(guarded_database):
    engine = create_engine(guarded_database.database_url)
    known = {
        "identity_known_one": uuid4(),
        "identity_known_two": uuid4(),
    }
    try:
        with Session(engine) as db:
            db.add_all(
                MeasurementType(id=type_id, code=code, name=code, current_version=1)
                for code, type_id in known.items()
            )
            db.commit()

            resolved = resolve_metric_type_ids(
                db,
                [*known, "identity_unknown"],
            )
    finally:
        engine.dispose()

    assert resolved == known
