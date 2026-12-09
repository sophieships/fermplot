"""The whole-load Effects digest fences numerical and presentation inputs."""

from dataclasses import replace
from uuid import uuid4

import pytest

from app.schemas.prepared_study import PreparedEvidence, PreparedRefresh
from app.schemas.retained_inputs import RetainedUnit, RetainedWindow
from app.schemas.scientific_specs import SpecOutput
from app.services.effects.fit.result import Scale
from app.services.effects.retained.inputs import EffectsInputs
from app.services.effects.retained.prepared_design import ActiveFactor
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies


@pytest.fixture
def inputs(prepared_studies):
    response = prepared_studies.response()
    dose, feed = uuid4(), uuid4()
    levels = {dose: "1", feed: "2"}
    run = prepared_studies.run({response.id: 2.5}, levels)
    other = prepared_studies.run({response.id: None}, levels, freshness="uncomputed")
    unit = RetainedUnit(
        id=uuid4(),
        symbol="mg/L",
        base_unit_id=None,
        factor_numerator=None,
        factor_denominator=None,
        offset_numerator=None,
        offset_denominator=None,
    )
    evidence = PreparedEvidence(
        output=SpecOutput(unit_id=unit.id),
        output_unit=unit,
        acquisition=None,
        metric_id=uuid4(),
        metric_name="Titer",
        window=RetainedWindow(kind="all"),
        selected_count=1,
        resolver_exclusions={},
    )
    run.cells[0] = run.cells[0].model_copy(update={"evidence": evidence})
    other.cells[0] = other.cells[0].model_copy(
        update={
            "refresh": PreparedRefresh(dependency_digest="0" * 64, status="needed", job_id=None)
        }
    )
    return EffectsInputs(
        study=prepared_studies.study([response], [run, other]),
        factors=(ActiveFactor(dose, "Dose", 1), ActiveFactor(feed, "Feed", 1)),
        scales={response.id: prepared_studies.scale(Scale.LOG)},
        plan=EFFECTS_PLAN,
        planned_units=(),
        unexecuted_units=(),
        unit_symbols={dose: "mg/L", feed: "mL"},
        control_levels={},
        response_ids=(response.id,),
    )


def test_digest_matches_equivalent_loads_despite_mapping_order(inputs):
    equivalent = replace(
        inputs,
        study=inputs.study.model_copy(deep=True),
        unit_symbols=dict(reversed(inputs.unit_symbols.items())),
    )
    assert equivalent.digest() == inputs.digest()


@pytest.mark.parametrize(
    "field", ["value", "label", "output_unit", "run_name", "refresh", "origin"]
)
def test_digest_changes_when_a_fit_input_changes(inputs, field):
    before = inputs.digest()
    study = inputs.study.model_copy(deep=True)
    run, withheld = study.rows
    (cell,) = run.cells
    (response,) = study.responses
    changed = replace(inputs, study=study)
    if field == "value":
        run.cells[0] = cell.model_copy(
            update={"scalar": cell.scalar.model_copy(update={"value": 3.0})}
        )
    elif field == "label":
        study.responses[0] = response.model_copy(update={"label": "Peak titer"})
    elif field == "output_unit":
        unit = cell.evidence.output_unit.model_copy(update={"symbol": "g/L"})
        run.cells[0] = cell.model_copy(
            update={"evidence": cell.evidence.model_copy(update={"output_unit": unit})}
        )
    elif field == "run_name":
        study.rows[0] = run.model_copy(update={"name": "Named run"})
    elif field == "refresh":
        (withheld_cell,) = withheld.cells
        refresh = withheld_cell.refresh.model_copy(update={"status": "running"})
        withheld.cells[0] = withheld_cell.model_copy(update={"refresh": refresh})
    else:
        scale = inputs.scales[response.id]
        changed = replace(
            changed,
            scales={
                response.id: replace(
                    scale, origin=scale.origin.model_copy(update={"actor": "Editor"})
                )
            },
        )
    assert changed.digest() != before
