"""The withdrawal list, working volume, and delivered mass a run gives the balance.

Expected values are written out by hand from the samples each test builds.
"""

from uuid import uuid4

import pytest

from app.models.domain import Sample
from app.schemas.run_solutions import BottleScale, RunSolutionDeclare
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.services.reactor_balance import species_balance
from app.services.reactor_balance_results import SpeciesBalance
from app.services.reactor_inputs import (
    BottleReversal,
    bottle_delivered,
    delivered_species,
    delivery,
    sample_withdrawals,
    working_volume,
)
from app.services.reactor_record import (
    ControllerVolume,
    DensityConstant,
    DensitySeries,
    DensityValue,
    MeasuredVolume,
    ReactorRecord,
    Series,
    VolumeReading,
    WeightOverDensity,
    WithdrawalSource,
)
from app.services.reactor_refusals import Refusal, RefusalReason
from app.services.solution_strengths import SolutionRefused, Strengths

HOURS = [float(t) for t in range(11)]


def _sample(code: str, hours: float | None, volume_ml: float | None) -> Sample:
    return Sample(
        sample_code=code,
        sample_time_hours=hours,
        volume_ml=volume_ml,
        withdrawal_kind="analytical_sample",
    )


def test_samples_become_litres_in_time_order():
    samples = [_sample("S-3", 24.0, 250.0), _sample("S-1", 2.0, 100.0), _sample("S-2", 8.0, 50.0)]

    built = sample_withdrawals(samples, has_sampled_volume=False)

    assert built.source is WithdrawalSource.SAMPLES
    assert built.withdrawals == ((2.0, 0.1), (8.0, 0.05), (24.0, 0.25))
    assert (built.without_time, built.without_volume) == ((), ())


def test_samples_without_a_time_or_a_volume_are_named_and_nothing_is_supplied():
    samples = [
        _sample("S-4", None, None),
        _sample("S-1", 2.0, 100.0),
        _sample("S-2", 8.0, None),
        _sample("S-3", None, 40.0),
    ]

    built = sample_withdrawals(samples, has_sampled_volume=False)

    assert built.source is WithdrawalSource.NOT_SUPPLIED
    assert built.withdrawals is None
    assert built.without_time == ("S-3", "S-4")
    assert built.without_volume == ("S-2", "S-4")
    assert built.samples_without_volume == 2


def test_a_sampled_volume_channel_wins_over_the_samples():
    samples = [_sample("S-1", 2.0, 100.0), _sample("S-2", 8.0, None)]

    built = sample_withdrawals(samples, has_sampled_volume=True)

    assert built.source is WithdrawalSource.CHANNEL
    assert built.withdrawals is None


def test_a_run_without_samples_withdrew_nothing():
    built = sample_withdrawals([], has_sampled_volume=False)

    assert (built.source, built.withdrawals) == (WithdrawalSource.SAMPLES, ())


def test_a_liquid_basis_species_withdraws_its_fraction_of_the_broth_sample():
    built = sample_withdrawals([_sample("S-1", 5.0, 100.0)], has_sampled_volume=False)
    record = ReactorRecord(
        volume=MeasuredVolume(Series(HOURS, [2.0] * 11), VolumeReading.UNGASSED_VOLUME),
        concentrations_g_per_l={"x": Series(HOURS, [10.0] * 11)},
        withdrawals=built.withdrawals,
        liquid_fractions={"x": Series(HOURS, [0.85] * 11)},
    )

    balance = species_balance(record, "x", 0.0, 10.0, max_bracket_gap_hours=1.0)

    assert record.withdrawals == ((5.0, 0.1),)
    assert isinstance(balance, SpeciesBalance)
    assert balance.withdrawal_source is WithdrawalSource.SAMPLES
    assert balance.withdrawn_g == pytest.approx(0.85)


MASS, DENSITY, VOLUME = uuid4(), uuid4(), uuid4()


def _declared(**fields: object) -> RunVolumeSourceDeclare:
    return RunVolumeSourceDeclare.model_validate(fields)


def _weight_over_density(density: dict) -> RunVolumeSourceDeclare:
    return _declared(
        source="weight_over_density", metric_id=MASS, broth_mass_tared=True, density=density
    )


def _balance(volume):
    record = ReactorRecord(
        volume=volume, concentrations_g_per_l={"x": Series(HOURS, [10.0] * 11)}, withdrawals=()
    )
    return species_balance(record, "x", 0.0, 10.0, max_bracket_gap_hours=1.0)


def test_a_tared_broth_mass_over_a_declared_constant_reads_three_litres():
    declaration = _weight_over_density(
        {"form": "constant", "g_per_l": 1070.0, "source": "Supplier sheet"}
    )
    mass = Series(HOURS, [3210.0] * 11)

    volume = working_volume(declaration, {MASS: mass})
    balance = _balance(volume)

    assert volume == WeightOverDensity(mass, DensityConstant(1070.0, "Supplier sheet"))
    assert isinstance(balance, SpeciesBalance)
    assert balance.start_amount_g == pytest.approx(30.0)


def test_a_density_value_and_a_density_series_reach_the_volume_in_their_forms():
    mass, density = Series(HOURS, [3210.0] * 11), Series([0.0, 10.0], [1070.0, 1070.0])
    value = _weight_over_density(
        {"form": "value", "g_per_l": 1070.0, "start_hours": 0.0, "end_hours": 10.0}
    )
    series = _weight_over_density({"form": "series", "metric_id": DENSITY})

    assert working_volume(value, {MASS: mass}) == WeightOverDensity(
        mass, DensityValue(1070.0, 0.0, 10.0)
    )
    assert working_volume(series, {MASS: mass, DENSITY: density}) == WeightOverDensity(
        mass, DensitySeries(density)
    )
    assert working_volume(series, {MASS: mass}) is None


def test_a_probe_and_a_controller_volume_keep_their_series():
    litres = Series(HOURS, [2.0] * 11)
    measured = _declared(source="measured", metric_id=VOLUME, reading="gassed_level")
    controller = _declared(source="controller", metric_id=VOLUME)

    assert working_volume(measured, {VOLUME: litres}) == MeasuredVolume(
        litres, VolumeReading.GASSED_LEVEL
    )
    assert working_volume(controller, {VOLUME: litres}) == ControllerVolume(litres)


def test_no_declaration_or_a_missing_channel_gives_no_volume_and_the_balance_refuses():
    controller = _declared(source="controller", metric_id=VOLUME)

    assert working_volume(controller, {MASS: Series(HOURS, [1.0] * 11)}) is None
    assert working_volume(None, {VOLUME: Series(HOURS, [2.0] * 11)}) is None
    assert _balance(None) == Refusal(RefusalReason.NO_VOLUME_CHANNEL)


def test_a_bottle_scale_counts_what_left_its_bottles():
    readings = Series([0, 1, 2, 3, 4], [1000, 990, 980, 1500, 1490])

    built = bottle_delivered(readings, change_hours=[3.0], resolution_g=2.0, solution="Feed")

    assert built == Series([0, 1, 2, 3, 4], [0, 10, 20, 20, 30])


def test_a_reversal_below_the_resolution_holds():
    readings = Series([0, 1, 2, 3, 4], [1000, 990, 980, 981, 979])

    built = bottle_delivered(readings, change_hours=[], resolution_g=2.0, solution="Feed")

    assert built == Series([0, 1, 2, 3, 4], [0, 10, 20, 20, 21])


@pytest.mark.parametrize(("last_g", "size_g"), [(982, 2.0), (983, 3.0)])
def test_a_reversal_at_or_above_the_resolution_is_refused(last_g, size_g):
    readings = Series([0, 1, 2, 3], [1000, 990, 980, last_g])

    with pytest.raises(BottleReversal) as error:
        bottle_delivered(readings, change_hours=[], resolution_g=2.0, solution="Feed")

    assert error.value.code == "bottle_reversal"
    assert error.value.context == {"solution": "Feed", "time_hours": 3.0, "size_g": size_g}


def test_the_raw_readings_are_unchanged():
    noisy = Series([0, 1, 2, 3, 4], [1000, 990, 980, 981, 979])
    reversed_scale = Series([0, 1], [980, 983])
    noisy_copy = Series(list(noisy.times_hours), list(noisy.values))
    reversed_copy = Series(list(reversed_scale.times_hours), list(reversed_scale.values))

    bottle_delivered(noisy, change_hours=[], resolution_g=2.0, solution="Feed")
    with pytest.raises(BottleReversal):
        bottle_delivered(reversed_scale, change_hours=[], resolution_g=2.0, solution="Feed")

    assert noisy == noisy_copy
    assert reversed_scale == reversed_copy


def test_a_jump_without_a_stated_change_is_refused():
    readings = Series([0, 1, 2], [1000, 990, 25356])

    with pytest.raises(BottleReversal) as error:
        bottle_delivered(readings, change_hours=[], resolution_g=2.0, solution="Feed")

    assert error.value.code == "bottle_reversal"
    assert error.value.context == {"solution": "Feed", "time_hours": 2.0, "size_g": 24366.0}


def test_a_change_between_readings_starts_at_the_next_reading():
    readings = Series([0, 1, 2, 3, 4], [1000, 990, 980, 1500, 1490])

    built = bottle_delivered(readings, change_hours=[2.5], resolution_g=2.0, solution="Feed")

    assert built == Series([0, 1, 2, 3, 4], [0, 10, 20, 20, 30])


def test_a_weighed_mass_fraction_feed_delivers_its_glucose():
    feed = delivery(
        RunSolutionDeclare(name="Feed", lines=[]),
        "cumulative_mass_delivered",
        Series([0, 1], [0, 488]),
    )

    built = delivered_species([feed], {"Feed": Strengths({"glucose": 0.55}, {}, None, (), {})})

    assert built["glucose"].values == pytest.approx((0, 268.4))


def test_a_weighed_per_volume_feed_needs_its_density():
    feed = delivery(
        RunSolutionDeclare(name="Feed", lines=[]),
        "cumulative_mass_delivered",
        Series([0, 1], [0, 1000]),
    )
    density = DensityConstant(1186.45, "Lab measurement")

    built = delivered_species([feed], {"Feed": Strengths({}, {"glucose": 500}, density, (), {})})
    with pytest.raises(SolutionRefused) as error:
        delivered_species([feed], {"Feed": Strengths({}, {"glucose": 500}, None, (), {})})

    assert round(built["glucose"].values[-1], 1) == 421.4
    assert error.value.code == "solution_density_missing"
    assert error.value.context["solution"] == "Feed"


def test_a_pumped_per_volume_feed_needs_no_density():
    feed = delivery(
        RunSolutionDeclare(name="Feed", lines=[]),
        "cumulative_volume_delivered",
        Series([0, 1], [0, 0.1]),
    )

    built = delivered_species([feed], {"Feed": Strengths({}, {"glucose": 500}, None, (), {})})

    assert built == {"glucose": Series([0, 1], [0, 50.0])}


def test_pumped_ammonia_is_weighed_through_its_density():
    base = delivery(
        RunSolutionDeclare(name="Base", lines=[]),
        "cumulative_volume_delivered",
        Series([0, 1], [0, 0.1]),
    )
    density = DensityConstant(898.0, "International Critical Tables")

    built = delivered_species([base], {"Base": Strengths({"ammonia": 0.28}, {}, density, (), {})})

    assert round(built["ammonia"].values[-1], 2) == 25.14


@pytest.mark.parametrize(
    ("second_hours", "expected"),
    [
        ([0, 2], Series([0, 1, 2], [0, 52.5, 105])),
        ([0.5, 1.5], Series([0.5, 1, 1.5], [25, 52.5, 80])),
        ([2, 3], Series([2], [100])),
    ],
)
def test_two_solutions_that_carry_one_species_add(second_hours, expected):
    first = delivery(
        RunSolutionDeclare(name="A", lines=[]),
        "cumulative_mass_delivered",
        Series([0, 1, 2], [0, 100, 200]),
    )
    second = delivery(
        RunSolutionDeclare(name="B", lines=[]),
        "cumulative_mass_delivered",
        Series(second_hours, [0, 50]),
    )
    strengths = {
        "A": Strengths({"glucose": 0.5}, {}, None, (), {}),
        "B": Strengths({"glucose": 0.1}, {}, None, (), {}),
    }

    assert delivered_species([first, second], strengths) == {"glucose": expected}


def test_deliveries_for_one_species_with_no_shared_time_are_refused():
    first = delivery(
        RunSolutionDeclare(name="A", lines=[]),
        "cumulative_mass_delivered",
        Series([0, 1], [0, 100]),
    )
    second = delivery(
        RunSolutionDeclare(name="B", lines=[]),
        "cumulative_mass_delivered",
        Series([2, 3], [0, 50]),
    )
    strengths = {
        "A": Strengths({"glucose": 0.5}, {}, None, (), {}),
        "B": Strengths({"glucose": 0.1}, {}, None, (), {}),
    }

    with pytest.raises(SolutionRefused) as error:
        delivered_species([first, second], strengths)

    assert error.value.code == "solution_deliveries_disjoint"
    assert "glucose" in str(error.value)


def test_a_bottle_scale_delivery_runs_the_bottle_builder():
    declaration = RunSolutionDeclare(
        name="Feed", lines=[], bottle=BottleScale(resolution_g=2.0, change_hours=[3.0])
    )
    readings = Series([0, 1, 2, 3, 4], [1000, 990, 980, 1500, 1490])

    built = delivery(declaration, "bottle_mass", readings)

    assert built.weighed
    assert built.amount == Series([0, 1, 2, 3, 4], [0, 10, 20, 20, 30])
