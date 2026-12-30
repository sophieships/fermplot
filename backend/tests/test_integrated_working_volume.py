"""Reference working-volume integrals behind culture-average productivity on hand-built runs."""

from fractions import Fraction

import pytest

from app.schemas.balance_specs import ProductivityParameters
from app.services.balance.kernel import (
    Channel,
    DensityConstant,
    DensitySeries,
    MeasuredVolume,
    OpeningContext,
    ReactorRecord,
    ReconstructedVolume,
    Refusal,
    RefusalReason,
    SampleOrder,
    Series,
    VolumeReading,
    WeightOverDensity,
    productivity_balance,
)
from tests.scientific_balance_fixtures import RUN


def _weighed(weights, densities):
    return WeightOverDensity(
        Series.from_points(weights), DensitySeries(Series.from_points(densities))
    )


def _measured(litres):
    return MeasuredVolume(Series.from_points(litres), VolumeReading.UNGASSED_VOLUME)


def _productivity(
    volume,
    variant,
    *,
    start=0,
    end=24,
    draw=1.0,
    gap=24,
    order=SampleOrder.BEFORE,
    opening_g_per_l=0.0,
    assay_hours=None,
):
    """Reduce a run whose product concentration rises to 12 g/L at the final harvest."""
    assayed = start if assay_hours is None else assay_hours
    record = ReactorRecord(
        volume=volume,
        concentrations_g_per_l={"product": Series([assayed, end], [opening_g_per_l, 12.0])},
        withdrawals=[],
        harvested=[(end, draw)],
        final_harvest_hours=end,
        sample_order=order,
        opening=OpeningContext(RUN, start, assay_origins={"product": {assayed: "assay"}}),
    )
    turnaround = {"turnaround_hours": 2} if variant == "whole_cycle" else {}
    return productivity_balance(
        record,
        start,
        end,
        ProductivityParameters(max_bracket_gap_hours=gap, variant=variant, **turnaround),
        first_harvest_reading=Fraction(end),
    )


def _culture_average(volume, **changes):
    return _productivity(volume, "culture_average", **changes)


CURVED_DENSITY = [(0, 1000), (12, 1050), (24, 1000)]
FLAT_DENSITY = [(0, 1000), (12, 1000), (24, 1000)]
END_WEIGHTS = [(0, 1000), (24, 1000)]
ALL_WEIGHTS = [(0, 1000), (12, 1000), (24, 1000)]


@pytest.mark.reference
@pytest.mark.parametrize(
    ("volume", "volume_hours"),
    [
        # V = 1, 20/21 and 1 L at 0, 12 and 24 h: 12 * (1 + 20/21) = 164/7 L·h.
        (_weighed(END_WEIGHTS, CURVED_DENSITY), Fraction(164, 7)),
        (_weighed(ALL_WEIGHTS, CURVED_DENSITY), Fraction(164, 7)),
        (_measured([(0, 1), (12, 20 / 21), (24, 1)]), Fraction(164, 7)),
        (_weighed(END_WEIGHTS, FLAT_DENSITY), Fraction(24)),
        (_weighed(ALL_WEIGHTS, FLAT_DENSITY), Fraction(24)),
        (
            WeightOverDensity(Series.from_points(END_WEIGHTS), DensityConstant(1000, "pycnometer")),
            Fraction(24),
        ),
        (_measured([(0, 1), (24, 1)]), Fraction(24)),
    ],
    ids=[
        "density-knot",
        "density-knot-and-redundant-weight",
        "same-volume-measured",
        "flat-density-series",
        "flat-density-series-and-redundant-weight",
        "constant-density",
        "constant-volume-measured",
    ],
)
def test_culture_average_integrates_the_volume_over_every_vessel_reading(volume, volume_hours):
    balance, denominator, _ = _culture_average(volume)
    assert denominator == pytest.approx(float(volume_hours), rel=1e-12)
    assert balance.net_formation_g == pytest.approx(12, rel=1e-12)
    assert balance.net_formation_g / denominator == pytest.approx(
        float(12 / volume_hours), rel=1e-12
    )


@pytest.mark.reference
@pytest.mark.parametrize("litres", [[(0, 2), (24, 2)], [(0, 2), (12, 2), (24, 2)]])
def test_culture_average_bends_a_rebuilt_volume_at_its_correction_readings(litres):
    none = Series([0, 24], [0.0, 0.0])
    volume = ReconstructedVolume(
        Series.from_points(litres),
        "not_counted",
        carbon_dioxide_out_g=none,
        oxygen_in_g=none,
        density=DensityConstant(1000, "pycnometer"),
        evaporation=Series([0, 12, 24], [0.0, 0.0, 100.0]),
    )
    balance, denominator, _ = _culture_average(volume)
    # V = 2, 2 and 1.9 L: 12 * 2 + 12 * 1.95 L·h.
    assert denominator == pytest.approx(47.4, rel=1e-12)
    assert balance.volume_warning is None


@pytest.mark.reference
@pytest.mark.parametrize(
    ("weights", "order"),
    [
        ([(0, 2000), (3, 2000), (5, 500)], SampleOrder.BEFORE),
        ([(0, 2000), (3, 2000), (5, 500)], SampleOrder.AFTER),
        ([(0, 2000), (4, 2000)], SampleOrder.BEFORE),
        ([(0, 2000), (4, 500)], SampleOrder.AFTER),
    ],
    ids=["between-before", "between-after", "on-reading-before", "on-reading-after"],
)
@pytest.mark.parametrize(
    ("density", "volume_hours"),
    # V = 2 L throughout, or 2, 2, 1.6 and 2 L at 0, 3, 3.5 and 4 h.
    [(1000, 8.0), (1250, 7.8)],
)
def test_a_density_reading_before_the_final_harvest_keeps_the_pre_draw_volume(
    weights, order, density, volume_hours
):
    densities = [(0, 1000), (3, 1000), (3.5, density), (4, 1000), (5, 1000)]
    _, denominator, _ = _culture_average(
        _weighed(weights, densities), end=4, draw=1.5, gap=4, order=order
    )
    assert denominator == pytest.approx(volume_hours, rel=1e-12)


def _rebuilt(litres):
    none = Series([0, 5], [0.0, 0.0])
    return ReconstructedVolume(
        Series.from_points([(time, grams / 1000) for time, grams in litres]),
        "not_counted",
        carbon_dioxide_out_g=none,
        oxygen_in_g=none,
        density=DensityConstant(1000, "pycnometer"),
        evaporation=Series([0, 1, 2, 4, 5], [0.0, 0.0, 50.0, 60.0, 60.0]),
    )


@pytest.mark.reference
@pytest.mark.parametrize("opening_reading", [[], [(1, 2000)]], ids=["before-start", "at-start"])
@pytest.mark.parametrize(
    ("closing_hours", "order"),
    [(4, SampleOrder.AFTER), (5, SampleOrder.BEFORE), (5, SampleOrder.AFTER)],
    ids=["read-after-draw", "between-before", "between-after"],
)
@pytest.mark.parametrize(
    ("volume", "volume_hours"),
    [
        # V = 2 L at 1, 2 and 4 h.
        (lambda grams: _weighed(grams, [(0, 1000), (5, 1000)]), Fraction(6)),
        (lambda grams: _measured([(time, mass / 1000) for time, mass in grams]), Fraction(6)),
        # V = 2, 40/21 and 2 L at 1, 2 and 4 h.
        (
            lambda grams: _weighed(grams, [(0, 1000), (1, 1000), (2, 1050), (4, 1000), (5, 1000)]),
            Fraction(41, 7),
        ),
        # V = 2, 1.95 and 1.94 L at 1, 2 and 4 h.
        (_rebuilt, Fraction(5865, 1000)),
    ],
    ids=["flat-density", "measured", "curved-density", "rebuilt"],
)
def test_the_final_draw_is_excluded_when_the_last_volume_reading_precedes_the_window(
    volume, volume_hours, closing_hours, order, opening_reading
):
    readings = [(0, 2000), *opening_reading, (closing_hours, 500)]
    balance, denominator, _ = _culture_average(
        volume(readings), start=1, end=4, draw=1.5, gap=5, order=order
    )
    assert denominator == pytest.approx(float(volume_hours), rel=1e-12)
    assert balance.start_amount_g == 0


@pytest.mark.reference
@pytest.mark.parametrize("opening_reading", [[], [(1, 2000)]], ids=["before-start", "at-start"])
@pytest.mark.parametrize(
    ("closing_hours", "order"),
    [
        (4, SampleOrder.AFTER),
        (5, SampleOrder.BEFORE),
        (5, SampleOrder.AFTER),
    ],
    ids=["read-after-draw", "between-before", "between-after"],
)
@pytest.mark.parametrize(
    ("volume", "closing_litres", "volume_hours"),
    [
        (lambda grams: _weighed(grams, [(0, 1000), (5, 1000)]), Fraction(2), Fraction(6)),
        (
            lambda grams: _measured([(time, mass / 1000) for time, mass in grams]),
            Fraction(2),
            Fraction(6),
        ),
        # Density falls to 800 g/L at 4 h, so 2000 g fill 2 L at 1 h and 2.5 L at 4 h.
        (
            lambda grams: _weighed(
                [(time, mass if mass == 2000 else 800) for time, mass in grams],
                [(0, 1000), (1, 1000), (4, 800), (5, 800)],
            ),
            Fraction(5, 2),
            Fraction(27, 4),
        ),
        (_rebuilt, Fraction(194, 100), Fraction(5865, 1000)),
    ],
    ids=["flat-density", "measured", "falling-density", "rebuilt"],
)
@pytest.mark.parametrize(
    "variant", ["final_pre_harvest", "culture_average", "production_phase", "whole_cycle"]
)
def test_the_final_draw_is_excluded_from_the_opening_product_amount(
    variant, volume, closing_litres, volume_hours, closing_hours, order, opening_reading
):
    readings = [(0, 2000), *opening_reading, (closing_hours, 500)]
    balance, denominator, _ = _productivity(
        volume(readings),
        variant,
        start=1,
        end=4,
        draw=1.5,
        gap=5,
        order=order,
        opening_g_per_l=4.0,
    )
    # 4 g/L in 2 L at 1 h and 12 g/L in the pre-draw volume at 4 h.
    formed = 12 * closing_litres - 8
    hours = {"whole_cycle": 5}.get(variant, 3)
    expected = volume_hours if variant == "culture_average" else closing_litres * hours
    assert balance.start_amount_g == pytest.approx(8, rel=1e-12)
    assert balance.end_amount_g == pytest.approx(float(12 * closing_litres), rel=1e-12)
    assert balance.net_formation_g / denominator == pytest.approx(
        float(formed / expected), rel=1e-12
    )


@pytest.mark.reference
@pytest.mark.parametrize("opening_reading", [[], [(1.5, 2)]], ids=["before-start", "at-assay"])
@pytest.mark.parametrize("variant", ["final_pre_harvest", "culture_average"])
def test_an_opening_assay_after_inoculation_excludes_the_final_draw(variant, opening_reading):
    balance, denominator, _ = _productivity(
        _measured([(0, 2), *opening_reading, (4, 0.5)]),
        variant,
        start=1,
        end=4,
        draw=1.5,
        order=SampleOrder.AFTER,
        opening_g_per_l=4.0,
        assay_hours=1.5,
    )
    assert balance.start_amount_g == pytest.approx(8, rel=1e-12)
    # (12 - 4) g/L * 2 L / (2 L * 3 h).
    assert balance.net_formation_g / denominator == pytest.approx(8 / 3, rel=1e-12)


def test_a_density_reading_does_not_close_a_gap_between_weight_readings():
    assert _culture_average(_weighed(END_WEIGHTS, CURVED_DENSITY), gap=12) == Refusal(
        RefusalReason.BRACKET_TOO_WIDE, Channel.VOLUME, None, None, 0, 24
    )
