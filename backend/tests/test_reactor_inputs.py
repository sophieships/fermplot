"""The withdrawal list and the working volume a run gives the reactor balance (#134).

Expected values are written out by hand from the samples each test builds.
"""

from uuid import uuid4

import pytest

from app.models.domain import Sample
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.services.reactor_balance import (
    Refusal,
    RefusalReason,
    SpeciesBalance,
    species_balance,
)
from app.services.reactor_inputs import sample_withdrawals, working_volume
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

HOURS = [float(t) for t in range(11)]


def _sample(code: str, hours: float | None, volume_ml: float | None) -> Sample:
    return Sample(sample_code=code, sample_time_hours=hours, volume_ml=volume_ml)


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
