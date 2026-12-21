"""Working volume forms, broth density, a gassed level and the liquid basis on hand-built runs.

Every expected value is worked out by hand from the run's definition. Units are g, L and h.
"""

import math
from dataclasses import replace

import pytest

from app.services.balance.kernel import (
    Channel,
    ControllerVolume,
    DensityConstant,
    DensitySeries,
    DensityValue,
    MeasuredVolume,
    ReactorRecord,
    ReconstructedVolume,
    Refusal,
    RefusalReason,
    Series,
    SpeciesBalance,
    VolumeReading,
    VolumeSource,
    WeightOverDensity,
    corrected_log_amounts,
    density_at,
    species_balance,
)

UNGASSED = VolumeReading.UNGASSED_VOLUME
FLAT = {"x": Series([0, 10], [1.0, 1.0])}
BROTH_MASS = Series([0, 10], [3210.0, 3210.0])


def _value(result, kind):
    assert isinstance(result, kind), result
    return result


def _balance(record, species="x", start=0, end=10, gap=10):
    return species_balance(record, species, start, end, max_bracket_gap_hours=gap)


@pytest.mark.reference
def test_a_volume_declares_its_source_and_every_source_gives_the_same_terms():
    litres = Series([0, 5, 10], [2.0, 2.5, 3.0])
    run = ReactorRecord(
        volume=None,
        concentrations_g_per_l={"s": Series([0, 10], [10.0, 4.0])},
        delivered_g={"s": Series([0, 5, 10], [0.0, 5.0, 10.0])},
    )
    terms = set()
    for source, volume in (
        (VolumeSource.MEASURED, MeasuredVolume(litres, UNGASSED)),
        (VolumeSource.CONTROLLER, ControllerVolume(litres)),
        (VolumeSource.RECONSTRUCTED, ReconstructedVolume(litres, "counted")),
    ):
        balance = _value(_balance(replace(run, volume=volume), "s", gap=5), SpeciesBalance)
        assert balance.volume_source is source
        terms.add(
            (
                balance.start_amount_g,
                balance.end_amount_g,
                balance.delivered_g,
                balance.net_formation_g,
            )
        )
    assert terms == {(20, 12, 10, 12 - 20 - 10)}
    with pytest.raises(ValueError, match="working volume.*source"):
        replace(run, volume=litres)


def test_a_tared_broth_mass_over_its_density_is_the_working_volume():
    def balance(density):
        record = ReactorRecord(
            volume=WeightOverDensity(BROTH_MASS, density), concentrations_g_per_l=FLAT
        )
        return _value(_balance(record), SpeciesBalance)

    declared = balance(DensityConstant(1070.0, "pycnometer, broth at 30 h"))
    water = balance(DensityConstant(1000.0, "water"))
    assert declared.volume_source is VolumeSource.WEIGHT_OVER_DENSITY
    assert (declared.start_amount_g, declared.end_amount_g) == pytest.approx(
        (3.00, 3.00), rel=1e-12
    )
    assert water.end_amount_g == pytest.approx(3.21, rel=1e-12)
    assert water.end_amount_g / declared.end_amount_g == pytest.approx(1.07, rel=1e-12)


def test_a_density_value_refuses_a_volume_read_outside_its_range():
    record = ReactorRecord(
        volume=WeightOverDensity(BROTH_MASS, DensityValue(1070.0, 4, 8)),
        concentrations_g_per_l={"x": Series([4, 8, 10], [1.0, 1.0, 1.0])},
    )
    assert _balance(record) == Refusal(RefusalReason.NO_OFFLINE_BRACKET, Channel.DENSITY, None, 10)
    inside = _value(_balance(record, end=8), SpeciesBalance)
    assert (inside.start_hours, inside.end_hours) == (4, 8)
    assert inside.end_amount_g == pytest.approx(3.00, rel=1e-12)


def test_a_declared_density_is_above_zero_and_states_its_source():
    record = ReactorRecord(
        volume=WeightOverDensity(BROTH_MASS, DensityConstant(0.0, "entry error")),
        concentrations_g_per_l=FLAT,
    )
    assert _balance(record) == Refusal(RefusalReason.OUT_OF_RANGE, Channel.DENSITY, None, 0)
    for source in ("", "   "):
        with pytest.raises(ValueError, match="density.*source"):
            DensityConstant(1070.0, source)


def test_a_density_series_is_linear_between_readings_and_never_capped():
    density = DensitySeries(Series([0, 10, 20], [1000.0, 1050.0, -1.0]))
    assert density_at(density, 4) == pytest.approx(1020, rel=1e-12)
    assert density_at(density, 25) == Refusal(
        RefusalReason.NO_OFFLINE_BRACKET, Channel.DENSITY, None, 25
    )
    assert density_at(density, 15) == Refusal(RefusalReason.OUT_OF_RANGE, Channel.DENSITY, None, 20)
    value = DensityValue(1070.0, 4, 8)
    assert (density_at(value, 4), density_at(value, 8)) == (1070, 1070)
    assert density_at(value, 8.5) == Refusal(
        RefusalReason.NO_OFFLINE_BRACKET, Channel.DENSITY, None, 8.5
    )
    repeated = DensitySeries(Series([0, 1, 1], [1000.0, 1010.0, 1020.0]))
    assert density_at(repeated, 0) == Refusal(RefusalReason.REPEATED_TIME, Channel.DENSITY, None, 1)


def test_the_growth_correction_bends_at_every_reading_of_the_scale_and_the_density():
    record = ReactorRecord(
        volume=WeightOverDensity(
            Series([0, 1, 3, 4], [2000.0, 2000.0, 4000.0, 4000.0]),
            DensitySeries(Series([0, 2, 4], [1000.0, 2000.0, 1000.0])),
        ),
        concentrations_g_per_l={"x": Series([0, 1, 4], [1.0, 1.0, 1.0])},
        sampled_volume_l=Series([0, 1, 3, 4], [0.0, 0.1, 0.3, 0.4]),
    )
    corrected = _value(corrected_log_amounts(record, "x", 0, 4, max_bracket_gap_hours=2), Series)
    # On 1–2 h, rho/M = 0.5 + 500/M. On 2–3 h, rho/M = -0.5 + 3500/M.
    to_four = 0.0625 + 0.05 * math.log(1.5) + 0.35 * math.log(4 / 3) + 0.03125
    expected = [math.log(2), math.log(4 / 3) + 0.0625, math.log(4) + to_four]
    assert corrected.values == pytest.approx(expected, rel=1e-12)


@pytest.mark.reference
def test_a_gassed_level_is_refused_and_the_same_series_as_ungassed_volume_is_read():
    litres = Series([0, 10], [2.0, 2.0])
    gassed = ReactorRecord(
        volume=MeasuredVolume(litres, VolumeReading.GASSED_LEVEL), concentrations_g_per_l=FLAT
    )
    assert _balance(gassed) == Refusal(RefusalReason.GASSED_LEVEL, Channel.VOLUME)
    ungassed = ReactorRecord(volume=MeasuredVolume(litres, UNGASSED), concentrations_g_per_l=FLAT)
    assert _value(_balance(ungassed), SpeciesBalance).start_amount_g == 2


@pytest.mark.parametrize(
    "sampling",
    [
        {"withdrawals": [(5, 0.1)]},
        {"sampled_volume_l": Series([0, 4, 6, 10], [0.0, 0.0, 0.1, 0.1])},
    ],
)
def test_a_liquid_fraction_scales_the_amounts_and_not_the_masses(sampling):
    def balance(**fields):
        record = ReactorRecord(
            volume=MeasuredVolume(Series([0, 10], [2.0, 2.0]), UNGASSED),
            concentrations_g_per_l={"p": Series([0, 10], [4.0, 10.0])},
            delivered_g={"p": [(3, 1.5)]},
            removed_g={"p": Series([0, 10], [0.0, 0.4])},
            **sampling,
            **fields,
        )
        return _value(_balance(record, "p", gap=4), SpeciesBalance)

    broth = balance()
    liquid = balance(liquid_fractions={"p": Series([0, 10], [0.85, 0.85])})
    assert (broth.start_amount_g, broth.end_amount_g, broth.withdrawn_g) == pytest.approx(
        (8, 20, 0.7), rel=1e-12
    )
    assert (liquid.start_amount_g, liquid.end_amount_g, liquid.withdrawn_g) == pytest.approx(
        (6.8, 17, 0.595), rel=1e-12
    )
    assert (
        (liquid.delivered_g, liquid.removed_g) == (broth.delivered_g, broth.removed_g) == (1.5, 0.4)
    )


def test_supernatant_glycerol_read_per_litre_of_broth_overstates_its_formation():
    def formed(**fields):
        record = ReactorRecord(
            volume=MeasuredVolume(Series([0, 10], [2.0, 3.0]), UNGASSED),
            concentrations_g_per_l={"glycerol": Series([0, 10], [0.0, 24.0])},
            withdrawals=[(5, 0.05)],
            **fields,
        )
        return _value(_balance(record, "glycerol"), SpeciesBalance).net_formation_g

    liquid = formed(liquid_fractions={"glycerol": Series([0, 10], [0.99384, 0.81520])})
    broth = formed()
    assert liquid == pytest.approx(
        24 * 3 * 0.81520 + 12 * (0.99384 + 0.81520) / 2 * 0.05, rel=1e-12
    )
    assert round(liquid, 2) == 59.24
    assert broth == pytest.approx(72.60, rel=1e-12)
    assert broth / liquid - 1 == pytest.approx(0.226, abs=5e-4)


@pytest.mark.parametrize(
    ("fraction", "refusal"),
    [
        (
            Series([0, 10], [0.0, 0.9]),
            Refusal(RefusalReason.OUT_OF_RANGE, Channel.LIQUID_FRACTION, "p", 0),
        ),
        (
            Series([0, 10], [0.9, 1.02]),
            Refusal(RefusalReason.OUT_OF_RANGE, Channel.LIQUID_FRACTION, "p", 10),
        ),
        (
            Series([0, 8], [0.9, 0.9]),
            Refusal(RefusalReason.NO_OFFLINE_BRACKET, Channel.LIQUID_FRACTION, "p", 10),
        ),
    ],
)
def test_a_liquid_fraction_outside_its_bounds_or_its_readings_is_refused(fraction, refusal):
    record = ReactorRecord(
        volume=MeasuredVolume(Series([0, 10], [2.0, 2.0]), UNGASSED),
        concentrations_g_per_l={"p": Series([0, 10], [4.0, 10.0])},
        liquid_fractions={"p": fraction},
    )
    assert _balance(record, "p") == refusal


def test_a_liquid_fraction_is_never_capped_and_only_the_readings_used_are_checked():
    record = ReactorRecord(
        volume=MeasuredVolume(Series([0, 10], [2.0, 2.0]), UNGASSED),
        concentrations_g_per_l={"p": Series([0, 10], [4.0, 10.0])},
        liquid_fractions={"p": Series([0, 4, 10], [0.9, 1.02, 0.9])},
    )
    balance = _value(_balance(record, "p", gap=0), SpeciesBalance)
    assert (balance.start_amount_g, balance.end_amount_g) == pytest.approx((7.2, 18), rel=1e-12)


def test_in_growth_a_liquid_fraction_multiplies_the_amount_only():
    run = ReactorRecord(
        volume=MeasuredVolume(Series([0, 1, 2, 3], [2.0, 1.9, 1.8, 1.7]), UNGASSED),
        concentrations_g_per_l={"x": Series([0, 1, 2, 3], [1.0, 2.0, 4.0, 8.0])},
        sampled_volume_l=Series([0, 1, 2, 3], [0.0, 0.1, 0.2, 0.3]),
    )
    broth = _value(corrected_log_amounts(run, "x", 0, 3, max_bracket_gap_hours=1), Series)
    liquid_run = replace(run, liquid_fractions={"x": Series([0, 3], [0.85, 0.85])})
    liquid = _value(corrected_log_amounts(liquid_run, "x", 0, 3, max_bracket_gap_hours=1), Series)
    shift = [
        on_liquid - on_broth
        for on_liquid, on_broth in zip(liquid.values, broth.values, strict=True)
    ]
    assert shift == pytest.approx([math.log(0.85)] * 4, rel=1e-12)


def test_a_volume_or_density_outside_its_forms_cannot_be_built():
    for build, reason in (
        (lambda: WeightOverDensity(BROTH_MASS, 1070.0), "density.*series"),
        (lambda: DensityValue(1070.0, 8, 4), "range.*before it starts"),
        (lambda: DensityValue(math.nan, 4, 8), "g_per_l.*finite"),
        (lambda: MeasuredVolume(BROTH_MASS, "level"), "level.*VolumeReading"),
    ):
        with pytest.raises(ValueError, match=reason):
            build()


def test_continuous_sampling_ratio_survives_extreme_finite_mass_scale():
    """Extreme finite positive mass ratios do not overflow the linear-ratio weights."""
    run = ReactorRecord(
        volume=WeightOverDensity(
            Series([0, 1, 2], [1e-155, 1e154, 1e154]),
            DensitySeries(Series([0, 1, 2], [1e-155, 1e154, 1e154])),
        ),
        concentrations_g_per_l={"x": Series([0, 1, 2], [5.0, 5.0, 5.0])},
        sampled_volume_l=Series([0, 1, 2], [0.0, 0.1, 0.2]),
    )
    corrected = _value(corrected_log_amounts(run, "x", 0, 2, max_bracket_gap_hours=2), Series)
    expected = [math.log(5.0) + c for c in (0.0, 0.1, 0.2)]
    assert corrected.values == pytest.approx(expected, rel=1e-12)
