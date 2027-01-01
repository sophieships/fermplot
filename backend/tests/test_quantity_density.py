from uuid import uuid4

import pytest

from app.models.domain import Unit
from app.schemas.retained_inputs import FormulaReading
from app.schemas.scientific_specs import ScientificSpecV1
from app.schemas.series import AbsoluteOrigin, AcquisitionRead
from app.services.scalar_formula import Readings, calculate
from app.services.scientific_methods import ObservationAccounting, Outcome, ScalarResult

pytestmark = pytest.mark.reference


def _integral(viability, *, gap=24, threshold=90, unit="%"):
    run = uuid4()
    density = Unit(id=uuid4(), symbol="10^6 cells/mL", unit_type="cell_density")
    percent = Unit(id=uuid4(), symbol=unit, unit_type="percentage")
    area = Unit(id=uuid4(), symbol="10^6 cell day/mL", unit_type="integrated_cell_density")
    acquisition = AcquisitionRead(
        id=uuid4(),
        run_id=run,
        source_kind="timeseries",
        identity_status="recorded",
        native_origin=AbsoluteOrigin(kind="absolute_utc", schema_version=1),
    )
    spec = ScientificSpecV1.model_validate(
        {
            "input": {"metric_id": uuid4(), "source_kind": "measurements"},
            "calculation": {"method": "max:v1"},
            "output": {"unit_id": area.id},
            "formula": {
                "operation": "viable_area:v1",
                "input_unit_id": density.id,
                "left_name": "VCD",
                "comparison": "at_least",
                "threshold": threshold,
                "gap_hours": gap,
                "right": {
                    "name": "Viability",
                    "unit_id": percent.id,
                    "method": "last:v1",
                    "quality": ["good"],
                    "window": {"kind": "all"},
                    "input": {"metric_id": uuid4(), "source_kind": "measurements"},
                },
            },
        }
    )

    def rows(pairs):
        return Readings(
            [FormulaReading(hours=t, value=x, sample=None, reason=None) for t, x in pairs]
        )

    return calculate(
        spec,
        {u.id: u for u in (density, percent, area)},
        "concentration",
        ScalarResult(run, "max:v1", Outcome.VALUE, ObservationAccounting(included=3), value=6.0),
        ScalarResult(
            run,
            "last:v1",
            Outcome.VALUE,
            ObservationAccounting(included=len(viability)),
            value=80.0,
        ),
        rows([(0, 2), (12, 4), (36, 6)]),
        rows(viability),
        acquisition,
        acquisition,
        None,
    )


def test_density_days_use_only_whole_qualifying_trapezoids():
    percentages = [(36, 80), (0, 95), (12, 90)]
    result = _integral(percentages)
    assert result.value == 1.5
    assert result.calculated is not None
    assert "integrated 1 of 2 intervals" in result.calculated.formula
    assert result.calculated.left[-1].reason == "viability_condition_not_met"
    assert _integral(percentages, threshold=80).value == 6.5
    assert _integral(percentages, threshold=91).reason == "threshold_not_reached"
    assert _integral(percentages, gap=12).reason == "calculation_gap"
    assert _integral(percentages, unit="g/L").reason == "output_unit_incompatible"


def test_density_integral_requires_complete_unique_percentages():
    missing = _integral([(0, 95), (12, 90)])
    assert missing.value is None
    assert missing.calculated is not None
    assert missing.calculated.left[-1].reason == "unmatched"
    duplicate = _integral([(0, 95), (12, 90), (12, 85), (36, 80)])
    assert duplicate.value is None
    assert duplicate.calculated is not None
    assert duplicate.calculated.right[1].reason == "ambiguous_partner"
    invalid = _integral([(0, 101), (12, 95), (36, 95)])
    assert invalid.value is None
    assert invalid.calculated is not None
    assert invalid.calculated.right[0].reason == "invalid_viability_percent"
