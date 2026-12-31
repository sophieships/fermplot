from uuid import uuid4

import pytest

from app.models.domain import Unit
from app.schemas.retained_inputs import RetainedObservation, RetainedWindow
from app.schemas.retained_numbers import RetainedNumber
from app.schemas.scientific_specs import ScientificSpecV1
from app.schemas.series import AcquisitionRead
from app.services.scalar_formula import Readings, calculate
from app.services.scientific_methods import ObservationAccounting, Outcome, ScalarResult

pytestmark = pytest.mark.reference


def _capture(start, end, operation="linear:v1", **options):
    unit = Unit(id=uuid4(), symbol="g/L", unit_type="concentration")
    spec = ScientificSpecV1.model_validate(
        {
            "input": {"metric_id": uuid4(), "source_kind": "measurements"},
            "selection": {"window": dict(kind="interval", start_hours=start, end_hours=end)},
            "calculation": {"method": "max:v1"},
            "output": {"unit_id": unit.id},
            "formula": {
                "operation": operation,
                "input_unit_id": unit.id,
                "left_name": "Titer",
                **options,
            },
        }
    )
    rows = Readings()
    window = RetainedWindow(kind="interval", start_hours=start, end_hours=end)
    records = (
        RetainedObservation.model_construct(
            evaluation_time_hours=RetainedNumber.encode(float(t)),
            output_value=RetainedNumber.encode(float(t)),
            quality="good",
            exclusion=None,
            sample_id=None,
            timestamp_utc=None,
        )
        for t in range(20000)
    )
    for _ in rows.capture(records, spec, window, "left"):
        pass
    return unit, spec, rows


def _acquisition(run_id, origin):
    return AcquisitionRead(
        id=uuid4(),
        run_id=run_id,
        source_kind="timeseries",
        identity_status="recorded",
        native_origin=origin,
    )


def test_window_limit_excludes_unselected_rows_and_evidence_does_not_truncate_the_calculation():
    options = dict(factor=2.0, factor_unit="1", intercept=1.0)
    _, _, narrow = _capture(19998.0, 19999.0, **options)
    assert [r.hours for r in narrow.rows] == [19998, 19999]
    assert narrow.omitted == 0
    unit, spec, rows = _capture(0.0, 19999.0, **options)
    run_id = uuid4()
    acquisition = _acquisition(run_id, dict(kind="absolute_utc", schema_version=1))
    result = calculate(
        spec,
        {unit.id: unit},
        None,
        ScalarResult(
            run_id, "max:v1", Outcome.VALUE, ObservationAccounting(included=20000), value=19999.0
        ),
        None,
        rows,
        Readings(),
        acquisition,
        None,
        None,
    )
    assert result.value == 39999
    evidence = result.calculated
    assert evidence is not None and evidence.series is not None
    assert evidence.omitted > 0
    assert len(evidence.left) + len(evidence.series) + evidence.omitted == 40000
    compact = result.for_matrix().calculated
    assert compact is not None and compact.omitted == 40000
