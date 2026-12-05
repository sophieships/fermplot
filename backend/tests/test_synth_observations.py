"""Arithmetic checks for calculations from exported observations."""

import pytest

from scripts.synth_data.models import PathologySpec, SamplePoint
from scripts.synth_data.observations import (
    IVCD,
    PRODUCT,
    QP,
    VCD,
    VOLUME,
    derive_observations,
    observation_aliases,
    value_at,
)
from scripts.synth_data.pathologies import apply_pathologies

pytestmark = pytest.mark.synth


def points(*values):
    return [SamplePoint(time_h=index * 24, value=value) for index, value in enumerate(values)]


def test_mass_ivcd_and_qp_units():
    series = {
        PRODUCT: points(0, 3, 6),
        VOLUME: points(2, 4, 5),
        VCD: points(2, 4, 8),
        "Product (kg)": points(0, 0, 0),
        IVCD: points(0, 0, 0),
        QP: points(0, 0, 0),
    }
    derive_observations(series, observation_aliases("cho_fed_batch"))
    assert [p.value for p in series["Product (kg)"]] == [0, 0.012, 0.03]
    assert [p.value for p in series[IVCD]] == [0, 3, 9]
    assert [p.value for p in series[QP]] == pytest.approx([0, 1000, 666.66667])


@pytest.mark.parametrize("missing_index", [0, 1])
def test_missing_density_keeps_ivcd_and_qp_missing(missing_index):
    series = {
        PRODUCT: points(0, 2, 4),
        VOLUME: points(2, 2, 2),
        VCD: points(2, 4, 8),
        IVCD: points(0, 0, 0),
        QP: points(0, 0, 0),
    }
    series[VCD][missing_index].value = None
    assert value_at(series, VCD, 12) is None
    derive_observations(series, observation_aliases("cho_fed_batch"))
    assert all(p.value is None for p in series[IVCD][missing_index:])
    assert all(p.value is None for p in series[QP][missing_index:])


@pytest.mark.parametrize(
    "model,named",
    [
        ("yeast_ethanol", "Ethanol (g/L)"),
        ("penicillium_penicillin", "Penicillin (g/L)"),
    ],
)
def test_pathologies_refresh_alias_and_product_mass(model, named):
    measured = points(1, 2, 3)
    series = {
        named: measured,
        PRODUCT: measured,
        VOLUME: points(2, 2, 2),
        "Product (kg)": points(0, 0, 0),
    }
    apply_pathologies(
        series,
        [
            PathologySpec(kind="spike", metric=PRODUCT, start_h=24, magnitude=3),
            PathologySpec(kind="dropout", metric=named, start_h=48),
        ],
    )
    derive_observations(series, observation_aliases(model))
    assert [p.value for p in series[PRODUCT]] == [1, 5, None]
    assert series[PRODUCT] == series[named]
    assert [p.value for p in series["Product (kg)"]] == [0.002, 0.01, None]


def test_calculations_use_csv_input_precision():
    series = {PRODUCT: points(1.123456), VOLUME: points(1234.123456), "Product (kg)": points(0)}
    derive_observations(series, observation_aliases("ecoli_glucose"))
    assert series["Product (kg)"][0].value == round(1.12346 * 1234.12346 / 1000, 5)


def test_ivcd_requires_a_sample_at_time_zero():
    series = {
        PRODUCT: points(0, 2),
        VOLUME: points(2, 3),
        VCD: points(2, 4)[1:],
        IVCD: points(0, 0),
        QP: points(None, 0),
    }
    derive_observations(series, observation_aliases("cho_fed_batch"))
    assert series[IVCD][0].value is None
    assert series[QP][1].value is None
