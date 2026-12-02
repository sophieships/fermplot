"""The withdrawal list a run's samples give the reactor balance (#134).

Expected values are written out by hand from the samples each test builds.
"""

import pytest

from app.models.domain import Sample
from app.services.reactor_balance import SpeciesBalance, species_balance
from app.services.reactor_inputs import sample_withdrawals
from app.services.reactor_record import (
    MeasuredVolume,
    ReactorRecord,
    Series,
    VolumeReading,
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
