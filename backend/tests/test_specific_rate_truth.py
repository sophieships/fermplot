"""Reference cases for specific rates and the clean trajectories they use."""

import pytest

from scripts.analysis_scoring.columns import (
    DRY_CELL_WEIGHT,
    GLUCOSE,
    GLUCOSE_DELIVERED,
    SAMPLED_VOLUME,
    VIABLE_CELL_DENSITY,
    VOLUME,
)
from scripts.analysis_scoring.corpus import CorpusRun, Readings
from scripts.analysis_scoring.quantities import QUANTITIES
from scripts.analysis_scoring.results import Measured
from scripts.analysis_scoring.specific_rates import score_specific_rate
from scripts.synth_data.models import SamplePoint
from scripts.synth_data.observations import PRODUCT
from scripts.synth_data.truth_writer import cho_qp_truth, specific_rate_truth


def test_clean_exposure_integrates_the_biomass_present_before_and_after_sampling():
    rows = [
        {
            "Time (h)": time,
            VOLUME: volume,
            SAMPLED_VOLUME: sampled,
            DRY_CELL_WEIGHT: 2.0,
            GLUCOSE: glucose,
            GLUCOSE_DELIVERED: delivered,
        }
        for time, volume, sampled, glucose, delivered in (
            (0, 4, 0, 5, 0),
            (1, 3, 1, 4, 0.004),
            (2, 3, 1, 2, 0.004),
        )
    ]
    sampled = {
        DRY_CELL_WEIGHT: [SamplePoint(time_h=0, value=2), SamplePoint(time_h=2, value=2)],
        GLUCOSE: [SamplePoint(time_h=1, value=99), SamplePoint(time_h=2, value=99)],
    }

    truth = specific_rate_truth(rows, sampled)

    assert truth["glucose"] == {
        "times_h": [0, 1, 2],
        "net_formation_g": [0, -8, -14],
        "biomass_exposure_g_h": [0, 8, 14],
    }
    assert truth["biomass"]["net_formation_g"] == [0, 0]


def test_clean_cho_qp_counts_sampled_product_and_integrates_cells_before_each_draw():
    rows = [
        {
            "Time (h)": time,
            VOLUME: volume,
            SAMPLED_VOLUME: sampled,
            VIABLE_CELL_DENSITY: density,
            PRODUCT: product,
        }
        for time, volume, sampled, density, product in (
            (0, 2, 0, 1, 0.1),
            (24, 2, 1, 2, 0.4),
            (48, 4, 1, 3, 0.5),
        )
    ]
    whole = cho_qp_truth(rows, 0, 48)
    assert whole.net_formation_g == pytest.approx(2.2)
    assert whole.ivcc_cell_days == pytest.approx(1.2e10)
    assert whole.mean_qp_pg_per_cell_day == pytest.approx(183.333333333)

    after_draw = cho_qp_truth(rows, 24, 48)
    assert after_draw.net_formation_g == pytest.approx(1.2)
    assert after_draw.ivcc_cell_days == pytest.approx(8.0e9)
    assert after_draw.mean_qp_pg_per_cell_day == pytest.approx(150.0)


@pytest.mark.reference
@pytest.mark.parametrize(
    ("row", "expected"), [("specific_rate", 1.75), ("mean_specific_rate", 4 / 3)]
)
def test_scores_consumption_on_the_shared_span_with_only_species_assays_in_the_fit(row, expected):
    glucose_truth = {
        "times_h": [0.5, 1, 1.5, 2, 3, 3.5],
        "net_formation_g": [-1, -2, -2.5, -3, -9, -9],
        "biomass_exposure_g_h": [1, 2, 3, 4, 6, 7],
    }
    run = CorpusRun(
        "mismatched_assay_clocks",
        "ecoli_recombinant",
        {"balance": {"specific_rates": {"glucose": glucose_truth}}},
        {
            GLUCOSE: Readings((0, 1, 2, 3, 4), (22, 20, 19, 13, 13)),
            DRY_CELL_WEIGHT: Readings((0.5, 1.5, 3.5), (2, 2, 2)),
            VOLUME: Readings(tuple(t / 2 for t in range(9)), (1,) * 9),
        },
    )

    (quantity,) = (quantity for quantity in QUANTITIES if quantity.key == row)
    score = quantity.score(run)

    assert isinstance(score, Measured)
    assert score.truth == pytest.approx(expected)
    assert score.value == pytest.approx(expected)


def test_bacillus_scores_assays_on_the_fed_interval():
    times = (0, 1, 2, 3, 4)
    run = CorpusRun(
        "bacillus_fed_interval",
        "bacillus_secreted",
        {
            "events": [{"event_type": "feed_start", "time_hours": 1.5}],
            "balance": {
                "specific_rates": {
                    "biomass": {
                        "times_h": times,
                        "net_formation_g": (0, 0, 1, 3, 7),
                        "biomass_exposure_g_h": (0, 1, 2, 5, 11),
                    },
                },
            },
        },
        {
            DRY_CELL_WEIGHT: Readings(times, (0, 0, 2, 4, 8)),
            VOLUME: Readings(tuple(t / 2 for t in range(9)), (1,) * 9),
        },
    )

    for method in ("specific_rate:v1", "mean_specific_rate:v1"):
        score = score_specific_rate(run, method=method)
        assert isinstance(score, Measured)
        assert score.truth == pytest.approx(2 / 3)
        assert score.value == pytest.approx(2 / 3)
