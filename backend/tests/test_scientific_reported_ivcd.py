"""An imported IVCD channel beside the calculated viable cell integrals."""

import pytest

from app.schemas.balance_roles import MetricIdentity
from app.services.balance.evaluator.evaluate import (
    REPORTED_IVCD_INPUT,
    RunChannels,
    evaluate_balance_run,
)
from tests.scientific_balance_fixtures import (
    ACQUISITION,
    OTHER_RUN,
    RUN,
    UNIT,
    balance_spec,
    run_input,
    vessel_facts,
)


@pytest.mark.reference
@pytest.mark.parametrize(
    ("window", "reported_points", "ivcc", "ivcd", "reported_ivcd", "reading_times"),
    [
        ((0, 72), {0: 0, 24: 0.8, 48: 2.3, 72: 4.8}, 5.0e9, 4.75e9, 4.8e9, (0, 72)),
        ((24, 72), {0: 0, 24: 0.8, 48: 2.3, 72: 4.8}, 4.25e9, 4.0e9, 4.0e9, (24, 72)),
        (
            (24, 72),
            {12: 0.4, 36: 1.2, 60: 3.55, 84: 6.05},
            4.25e9,
            4.0e9,
            4.0e9,
            (12, 36, 60, 84),
        ),
        ((24, 72), {0: 0, 24: 0.8, 48: 2.3}, 4.25e9, 4.0e9, None, None),
    ],
    ids=["whole-run", "exact-bounds", "interpolated-bounds", "unbracketed-end"],
)
def test_a_reported_ivcd_is_compared_over_the_calculated_window(
    window, reported_points, ivcc, ivcd, reported_ivcd, reading_times
):
    volume = [(0, 1.00), (24, 1.00), (48, 1.05), (72, 1.10)]
    channels = {
        "biomass": run_input([(0, 0.5), (24, 1.0), (48, 2.0), (72, 3.0)]),
        "run.volume": run_input(volume),
        REPORTED_IVCD_INPUT: run_input(list(reported_points.items())),
    }
    facts, _ = vessel_facts(RUN, OTHER_RUN, volume)
    start, end = window
    result = evaluate_balance_run(
        balance_spec(
            "viable_cell_integrals:v1",
            {"biomass": None},
            window={"kind": "interval", "start_hours": start, "end_hours": end},
            gap=24,
        ),
        RUN,
        {UNIT: MetricIdentity("concentration", "viable_cells", canonical_symbol="10^6 cells/mL")},
        {},
        facts=facts,
        run=RunChannels(
            metric_ids={"run.volume": OTHER_RUN, REPORTED_IVCD_INPUT: ACQUISITION},
            reasons={},
            volume_window=lambda: None,
            gas_source=None,
            refusal=None,
            read=channels.__getitem__,
        ),
    )

    assert result.value == pytest.approx(ivcc)
    integrals = result.viable_cell_integrals
    assert integrals is not None
    assert integrals.ivcd_cell_days_per_l == pytest.approx(ivcd)
    if reported_ivcd is None:
        assert integrals.reported is None
    else:
        assert integrals.reported is not None
        assert integrals.reported.value_cell_days_per_l == pytest.approx(reported_ivcd)
        assert tuple(integrals.reported.reading_times_hours) == reading_times
        assert integrals.reported.time_hours == reading_times[-1]
