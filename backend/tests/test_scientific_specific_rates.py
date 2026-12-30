"""Fitted and mean rates on integrated biomass through the balance evaluator."""

from dataclasses import replace
from fractions import Fraction
from uuid import UUID

import pytest

from app.core.composition import Formula
from app.schemas.balance_roles import MetricIdentity, SpeciesIdentity
from app.schemas.balance_specs import BalanceRole, ScientificSpecV2
from app.schemas.run_solutions import RunSolutionDeclare
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.services.balance.evaluator import (
    REPORTED_IVCD_INPUT,
    RunChannels,
    evaluate_balance_run,
    evaluate_balance_spec,
    retain_balance_result,
)
from app.services.balance.kernel import OpeningContext, Series, WithdrawalSource
from app.services.balance.run_facts import RunFacts, SolutionFacts, Withdrawals
from app.services.scientific_methods import Observation
from app.services.solution_strengths import Strengths
from tests.balance_response_fixtures import balance_spec as api_balance_spec
from tests.scientific_balance_fixtures import (
    ACQUISITION,
    OTHER_RUN,
    RUN,
    UNIT,
    YIELD,
    balance_spec,
    evaluate_fixture,
    run_input,
    vessel_facts,
)
from tests.scientific_balance_fixtures import balance_value as _value
from tests.scientific_balance_fixtures import evaluate_run as _evaluate


def test_two_species_observations_have_a_mean_specific_rate_only():
    inputs = {
        "volume": [(0, 1), (3, 1)],
        "biomass": [(0, 3), (1.5, 3.75), (3, 4.5)],
        "species": [(0, 0), (3, 0.90)],
    }
    mean = _evaluate("mean_specific_rate:v1", inputs, gap=3, direction="formation")
    fitted = _evaluate("specific_rate:v1", inputs, gap=3, direction="formation")
    assert _value(mean) == pytest.approx(0.0800)
    assert (fitted.reason, fitted.value) == ("insufficient_observations", None)


def test_mean_specific_consumption_is_positive_and_counts_delivery():
    inputs = {
        "volume": [(0, 1), (3, 1)],
        "biomass": [(0, 3), (3, 4.5)],
        "species": [(0, 2), (3, 0.8)],
        "delivered": [(0, 0), (3, 0.6)],
    }
    result = _evaluate("mean_specific_rate:v1", inputs, gap=3, direction="consumption")
    assert _value(result) == pytest.approx(0.1600)


def test_mean_specific_consumption_carries_bounds_and_a_common_display_value():
    result = _evaluate(
        "mean_specific_rate:v1",
        {
            "volume": [(0, 1), (1, 1)],
            "biomass": [(0, 1), (1, 1)],
            "species": [
                (0, 2),
                Observation("residual", ACQUISITION, "good", 0.0001, 1, censoring="left"),
            ],
        },
        direction="consumption",
    )
    assert result.outcome == "bounded"
    assert result.value is None
    assert result.display_value == 2.0
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == pytest.approx((1.9999, 2.0))


@pytest.mark.reference
@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_a_censored_interior_assay_with_zero_weight_keeps_the_rate_scalar(method):
    # Exposure is 0, 1, 2. The midpoint has zero weight in the fitted slope.
    inputs = {
        "volume": [(0, 1), (1, 1), (2, 1.25)],
        "biomass": [(0, 1), (1, 1), (2, 0.8)],
        "species": [
            (0, 5),
            Observation("interior", ACQUISITION, "good", 0.1, 1, censoring="left"),
            (2, 1),
        ],
    }
    result = _evaluate(method, inputs, direction="consumption")
    assert _value(result) == pytest.approx(1.875)
    assert result.bounds is None

    inputs["species"][-1] = Observation("final", ACQUISITION, "good", 1, 2, censoring="left")
    bounded = _evaluate(method, inputs, direction="consumption")
    assert bounded.bounds is not None
    assert (bounded.bounds.lower, bounded.bounds.upper) == pytest.approx((1.875, 2.5))
    assert [assay.assay_origin for assay in bounded.bounds.assays] == ["final"]


@pytest.mark.reference
@pytest.mark.parametrize(
    ("biomass", "readings", "censored", "rate"),
    [
        # The assay at 1 h sets only the interpolated amount at the window start.
        pytest.param(1, [5, 0.1, 1.6, 1, 0.3], 1, 0.65, id="before-the-fit"),
        # The assay at 3 h is at mean exposure, so its weight in the slope is zero.
        pytest.param(0.7, [8.36, 5.18, 3.2, 0.88, 1.4], 3, 1.8 / 1.4, id="zero-weight"),
    ],
)
def test_a_window_start_between_assays_leaves_the_fitted_slope_scalar(
    biomass, readings, censored, rate
):
    species: list = list(enumerate(readings))
    species[censored] = Observation(
        "censored", ACQUISITION, "good", readings[censored], censored, censoring="left"
    )
    result = _evaluate(
        "specific_rate:v1",
        {"volume": [(0, 1), (4, 1)], "biomass": [(1.5, biomass), (4, biomass)], "species": species},
        gap=4,
        direction="consumption",
    )
    assert (result.actual_start_hours, result.actual_end_hours) == (1.5, 4)
    assert _value(result) == pytest.approx(rate, rel=1e-15)
    assert result.bounds is None


def _censored(time, limit):
    return Observation(f"{time} h", ACQUISITION, "good", limit, time, censoring="left")


@pytest.mark.reference
@pytest.mark.parametrize("limit", [4, 5, 10])
def test_a_fixed_fit_keeps_uncertainty_at_the_interpolated_window_end(limit):
    # The slope is fixed at -1. The closing amount is (1 + x) / 2 versus 3 at opening.
    result = retain_balance_result(
        _evaluate(
            "specific_rate:v1",
            {
                "volume": [(0, 1), (3, 1)],
                "biomass": [(0, 1), (2.5, 1)],
                "species": [(0, 3), (1, 2), (2, 1), _censored(3, limit)],
            },
            gap=3,
            direction="consumption",
        )
    )
    if limit == 4:
        assert (result.outcome, result.value, result.bounds) == ("value", 1, None)
    else:
        assert (result.outcome, result.value) == ("bounded", None)
        assert result.bounds is not None
        assert (result.bounds.lower, result.bounds.upper) == (1, 1)
        assert [a.assay_origin for a in result.bounds.assays] == ["3 h"]


@pytest.mark.reference
@pytest.mark.parametrize(
    ("reading", "closing", "lower", "origins"),
    [
        ((2, 0), 20, 1.5, ["3 h"]),
        (_censored(2, 1e-16), 20, 1.5, ["2 h", "3 h"]),
        (_censored(2, 1e-15), 20, 1.4999999999999996, ["2 h", "3 h"]),
        (_censored(2, 1e-15), 5, 1.4999999999999996, ["2 h"]),
    ],
)
def test_rate_rounding_preserves_evidence_of_an_uncertain_window_sign(
    reading, closing, lower, origins
):
    # Only the first three readings enter the fit. The last two set the closing amount.
    result = retain_balance_result(
        _evaluate(
            "specific_rate:v1",
            {
                "volume": [(0, 1), (3, 1)],
                "biomass": [(0, 1), (2.5, 1)],
                "species": [(0, 3), (1, 2), reading, _censored(3, closing)],
            },
            gap=3,
            direction="consumption",
        )
    )
    assert (result.outcome, result.value, result.display_value) == ("bounded", None, 1.5)
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (lower, 1.5)
    assert [a.assay_origin for a in result.bounds.assays] == origins


@pytest.mark.reference
@pytest.mark.parametrize(
    ("at_two", "bounds"),
    [
        pytest.param(1, None, id="disjoint"),
        pytest.param(0.9, None, id="strict-contact"),
        pytest.param(0.8, (-0.052, 0.068), id="interior-only"),
    ],
)
def test_one_assignment_must_give_both_positive_rate_and_positive_total(at_two, bounds):
    # Rate = (0.6 + 0.6x - 1.4b) / 10 and total = 0.2 - (x + b) / 10.
    # For b = 0.9 both vanish at x = 1.1. For b = 0.8 only 13/15 < x < 1.2 works.
    result = retain_balance_result(
        _evaluate(
            "specific_rate:v1",
            {
                "volume": [(0, 1), (3, 1)],
                "biomass": [(0, 1), (3, 1)],
                "species": [(0, 1.2), _censored(1, 2), (2, at_two), (3, 1)],
                "sampled_volume": [(0, 0), (1, 0), (2, 0.2), (3, 0.2)],
            },
            inoculation=None,
            gap=4,
            direction="consumption",
        )
    )
    if bounds is None:
        assert (result.outcome, result.reason) == ("incompatible", "non_positive_consumption")
        assert (result.value, result.bounds) == (None, None)
    else:
        assert result.bounds is not None
        assert (result.bounds.lower, result.bounds.upper) == bounds
        assert [a.assay_origin for a in result.bounds.assays] == ["1 h"]


@pytest.mark.reference
def test_an_interior_assignment_can_require_varying_two_opposing_readings():
    # Rate = (2.2x + 0.2y - 2.5) / 35, total = 0.15 - 0.1(x + y).
    # No corner works. Lowering y first allows x = 1.25 and y = 0.
    result = retain_balance_result(
        _evaluate(
            "specific_rate:v1",
            {
                "volume": [(0, 1), (5, 1)],
                "biomass": [(0, 1), (5, 1)],
                "species": [(0, 1.15), _censored(1, 2), _censored(2, 2), (3, 0.25), (4, 1), (5, 1)],
                "sampled_volume": [(0, 0), (1, 0), (2, 0.2), (5, 0.2)],
            },
            inoculation=None,
            gap=5,
            direction="consumption",
        )
    )
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (-1 / 14, 23 / 350)
    assert [a.assay_origin for a in result.bounds.assays] == ["1 h", "2 h"]


@pytest.mark.reference
def test_a_positive_fitted_range_cannot_establish_consumption_over_a_rising_window():
    # Every slope is negative, but the amount increases from 1 to 2 over the full window.
    result = retain_balance_result(
        _evaluate(
            "specific_rate:v1",
            {
                "volume": [(0, 1), (3, 1)],
                "biomass": [(0, 1), (3, 1)],
                "species": [(0, 1), (1, 8), _censored(2, 3), (3, 2)],
            },
            gap=3,
            direction="consumption",
        )
    )
    assert (result.outcome, result.reason) == ("incompatible", "non_positive_consumption")
    assert (result.value, result.bounds) == (None, None)


@pytest.mark.reference
def test_the_same_assay_cancels_in_opening_and_withdrawal_before_the_fit():
    # Opening is x/2 + 2 and withdrawal is x/2 + 6, so net formation is always -1.
    result = _evaluate(
        "specific_rate:v1",
        {
            "volume": [(0, 1), (3, 1)],
            "biomass": [(0.5, 1), (3, 1)],
            "species": [_censored(0, 10), (1, 4), (2, 3), (3, 2)],
            "sampled_volume": [(0.5, 0), (1, 2), (3, 2)],
            "delivered": [(0.5, 0), (1, 7), (3, 7)],
        },
        inoculation=None,
        gap=3,
        direction="consumption",
    )
    assert _value(result) == 1
    assert result.bounds is None


@pytest.mark.reference
@pytest.mark.parametrize("limit", [2, 1e17])
@pytest.mark.parametrize(
    ("volume", "biomass", "species", "rate"),
    [
        pytest.param(
            [(0, 1), (5, 1)],
            [(0.5, 0.1), (5, 0.1)],
            [(0, 6), (1, 5), (2, 4), (3, None), (4, 2), (5, 1)],
            10,
            id="constant-biomass",
        ),
        pytest.param(
            [(0, 1), (2.4, 1)],
            [(0, 0.7), (2.4, 0.7)],
            [(0, 6), (0.7, 5), (1.2, None), (1.7, 2), (2.4, 1)],
            (1.2 * 5 + 0.5 * 3) / (2 * (1.2**2 + 0.5**2)) / 0.7,
            id="decimal-times",
        ),
        # Exposure is 0, 1.5, 4, 6.5 and 8, summed over volume readings on tenths of an hour.
        pytest.param(
            [(index / 10, 1) for index in range(41)],
            [(0, 1), (2, 3), (4, 1)],
            [(0, 6), (1, 5), (2, None), (3, 2), (4, 1)],
            (4 * 5 + 2.5 * 3) / (2 * (4**2 + 2.5**2)),
            id="dense-volume",
        ),
    ],
)
def test_an_assay_at_mean_exposure_keeps_the_fitted_rate_scalar(
    volume, biomass, species, rate, limit
):
    readings = [
        _censored(time, limit) if value is None else (time, value) for time, value in species
    ]
    inputs = {"volume": volume, "biomass": biomass, "species": readings}
    result = _evaluate("specific_rate:v1", inputs, gap=6, direction="consumption")
    assert _value(result) == pytest.approx(rate, rel=1e-15)
    assert result.bounds is None


@pytest.mark.reference
def test_an_assay_just_off_mean_exposure_bounds_the_fitted_rate():
    # Exposure is 0, 1 and 2 + d, so the assay's weight in the slope is d / 6.
    offset = 1e-12
    end = 2 + offset
    result = _evaluate(
        "specific_rate:v1",
        {
            "volume": [(0, 1), (end, 1)],
            "biomass": [(0, 1), (end, 1)],
            "species": [(0, 5), _censored(1, 3), (end, 1)],
        },
        gap=3,
        direction="consumption",
    )
    assert result.bounds is not None
    assert result.bounds.upper - result.bounds.lower == pytest.approx(3 * offset / 6, rel=0.01)
    assert [assay.assay_origin for assay in result.bounds.assays] == ["1 h"]


@pytest.mark.reference
def test_volume_and_biomass_on_unrelated_dense_clocks_keep_the_bounds():
    # Exposure t + t²/2 is 0, 4 and 12, and consumption is 0, 3 and 5 to 6 g.
    # No two biomass spacings are alike, so the interpolated amounts share no short denominator.
    hours = [4 * (index / 400) ** 1.5 for index in range(401)]
    result = _evaluate(
        "specific_rate:v1",
        {
            "volume": [(index / 128, 1) for index in range(4 * 128 + 1)],
            "biomass": [(time, 1 + time) for time in hours],
            "species": [(0, 6), (2, 3), _censored(4, 1)],
        },
        gap=4,
        direction="consumption",
    )
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == pytest.approx(
        (22 / 56, 27 / 56), rel=1e-12
    )


@pytest.mark.reference
@pytest.mark.parametrize("count", [65, 66])
def test_an_interpolated_density_can_exhaust_the_fitted_sum_denominator(count):
    # Density cancels in the biomass amount. At t = 1, ..., n the other amount rounds
    # to (n + 1)t, but each exact term introduces an almost 1000-bit denominator.
    density_id = UUID(int=42)
    end = count + 1
    inputs = {
        "biomass": run_input([(0, 1e-300), (end, 1)]),
        "species": run_input([(t, t * t) for t in range(1, end)]),
    }
    volume = RunVolumeSourceDeclare(
        source="weight_over_density",
        metric_id=UNIT,
        broth_mass_tared=True,
        density={"form": "series", "metric_id": density_id},
    )
    result = retain_balance_result(
        evaluate_balance_spec(
            balance_spec("specific_rate:v1", inputs, gap=end, direction="formation"),
            inputs,
            {UNIT: MetricIdentity("concentration", "product")},
            {},
            facts=RunFacts(OpeningContext(RUN), volume=volume),
            channels={UNIT: Series((0, end), (1, 1)), density_id: Series((0, end), (1e-300, 1))},
        )
    )
    if count == 65:
        assert (result.outcome, result.value) == ("value", 66)
    else:
        assert (result.outcome, result.reason) == ("incompatible", "out_of_range")


@pytest.mark.reference
@pytest.mark.parametrize(
    ("method", "start", "bounds"),
    [
        # Consumption since 0 h is 0.5t + 0.05t² for a final reading of 1 g/L. A final reading of 0
        # adds 1.05 g: 1 g in the vessel and 0.05 g in the samples of the last hour.
        ("specific_rate:v1", 0, (0.7, 0.7 + 1.05 * 2 / 10)),
        ("specific_rate:v1", 0.5, (0.75, 0.75 + 1.05 * 1.5 / 5)),
        ("mean_specific_rate:v1", 0.5, (0.725, 0.725 + 1.05 / 3.5)),
    ],
)
def test_a_dense_sampling_channel_counts_once_in_the_consumption_bounds(method, start, bounds):
    hours = [index / 32 for index in range(4 * 32 + 1)]
    result = _evaluate(
        method,
        {
            "volume": [(0, 1), (4, 1)],
            "sampled_volume": [(time, 0.1 * time) for time in hours],
            "biomass": [(start, 1), (4, 1)],
            "species": [
                *((time, 5 - time) for time in range(4)),
                Observation("final", ACQUISITION, "good", 1, 4, censoring="left"),
            ],
        },
        gap=4,
        direction="consumption",
    )
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == pytest.approx(bounds, rel=1e-12)
    assert [assay.assay_origin for assay in result.bounds.assays] == ["final"]


def test_fitted_specific_rate_reads_exposure_at_species_observations():
    inputs = {
        "volume": [(0, 1), (3, 1)],
        "biomass": [(0, 3), (3, 4.5)],
        "species": [(0, 0), (1.5, 0.30), (3, 0.90)],
    }
    fitted = _evaluate("specific_rate:v1", inputs, gap=3, direction="formation")
    mean = _evaluate("mean_specific_rate:v1", inputs, gap=3, direction="formation")
    assert _value(fitted) == pytest.approx(0.080620155)
    assert _value(mean) == pytest.approx(0.0800)


@pytest.mark.reference
def test_fed_batch_yield_and_product_rates_match_the_closed_form_balance():
    biomass_id, substrate_id, product_id, pump_id = (UUID(int=i) for i in range(10, 14))
    feed = SolutionFacts(
        pump_id,
        RunSolutionDeclare(name="Feed", lines=[], channel_metric_id=pump_id, rate_basis="vessel"),
        Strengths({}, {"glucose": 100}, None, (), {}),
        channel_kind="vessel_volume_feed_rate",
        rate_conversion=(Fraction(1), Fraction(0)),
    )
    facts, channels = vessel_facts(
        RUN, UNIT, [(0, 0.6), (1, 0.8), (2, 1.0)], solutions=(feed,), operation_mode="fed_batch"
    )
    channels[pump_id] = Series((0, 1, 2), (0.2, 0.2, 0.2))
    # Biomass amounts of 30, 40 and 50 g give exposures of 0, 35 and 80 g·h.
    # At qP = 0.2 g/(g·h), the corresponding product amounts are 0, 7 and 16 g.
    biomass = run_input([(0, 50), (1, 50), (2, 50)])
    product = run_input([(0, 0), (1, 8.75), (2, 16)])
    substrate = run_input([(0, 0), (1, 0), (2, 0)])
    identities = {
        biomass_id: MetricIdentity("concentration", "biomass"),
        substrate_id: MetricIdentity("concentration", "glucose"),
        product_id: MetricIdentity("concentration", "product"),
    }

    yield_spec = ScientificSpecV2.model_validate(
        api_balance_spec(
            YIELD, formed_concentration=biomass_id, consumed_concentration=substrate_id
        )
    )
    yield_inputs = {"formed_concentration": biomass, "consumed_concentration": substrate}
    result = evaluate_balance_spec(
        yield_spec, yield_inputs, identities, {}, facts=facts, channels=channels
    )
    # All 40 g of fed glucose is consumed and 20 g of biomass is formed.
    assert _value(result) == pytest.approx(0.5, rel=1e-12)

    # With zero residual glucose at every assay, dropping the feed leaves zero consumption.
    control = evaluate_balance_spec(
        yield_spec,
        yield_inputs,
        identities,
        {},
        facts=replace(facts, solutions=()),
        channels=channels,
    )
    assert (control.reason, control.value) == ("non_positive_consumption", None)

    for method in ("mean_specific_rate:v1", "specific_rate:v1"):
        definition = api_balance_spec(method, species=product_id, biomass=biomass_id)
        definition["calculation"]["parameters"]["direction"] = "formation"
        rate = evaluate_balance_spec(
            ScientificSpecV2.model_validate(definition),
            {"species": product, "biomass": biomass},
            identities,
            {},
            facts=facts,
            channels=channels,
        )
        assert _value(rate) == pytest.approx(0.2, rel=1e-12)


@pytest.mark.reference
def test_specific_rates_integrate_a_zero_first_biomass_knot():
    assays = [(0, 0), (1, 2), (2, 4)]
    inputs = {
        "volume": [(0, 2), (0.5, 2), (1, 2), (1.5, 2), (2, 2)],
        "biomass": assays,
        "species": assays,
    }
    mean = _evaluate("mean_specific_rate:v1", inputs, gap=0.5, direction="formation")
    fitted = _evaluate("specific_rate:v1", inputs, gap=0.5, direction="formation")

    exposure_at_one = ((0 + 2) + (2 + 4)) * 0.5 / 2
    exposure_at_two = exposure_at_one + ((4 + 6) + (6 + 8)) * 0.5 / 2
    formation_at_one = 2 * 2
    formation_at_two = 4 * 2
    exposure_sum = exposure_at_one + exposure_at_two
    formation_sum = formation_at_one + formation_at_two
    cross_products = exposure_at_one * formation_at_one + exposure_at_two * formation_at_two
    exposure_squares = exposure_at_one**2 + exposure_at_two**2
    slope = (3 * cross_products - exposure_sum * formation_sum) / (
        3 * exposure_squares - exposure_sum**2
    )
    assert _value(mean) == formation_at_two / exposure_at_two
    assert _value(fitted) == pytest.approx(slope)


@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_specific_rates_integrate_a_zero_interior_biomass_knot(method):
    result = _evaluate(
        method,
        {
            "volume": [(0, 2), (1, 2), (2, 2)],
            "biomass": [(0, 2), (1, 0), (2, 2)],
            "species": [(0, 0), (1, 1), (2, 2)],
        },
        direction="formation",
    )
    assert _value(result) == pytest.approx(1.0)


@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
@pytest.mark.parametrize(
    "biomass",
    [
        pytest.param([(0, 0), (1, 0), (2, 0)], id="zero-exposure"),
        pytest.param([(0, 2), (1, -1), (2, 2)], id="negative-knot"),
    ],
)
def test_specific_rates_refuse_zero_exposure_and_negative_biomass(method, biomass):
    result = _evaluate(
        method,
        {
            "volume": [(0, 2), (1, 2), (2, 2)],
            "biomass": biomass,
            "species": [(0, 0), (1, 1), (2, 2)],
        },
        direction="formation",
    )
    assert (result.outcome, result.reason, result.value) == ("missing", "non_positive_amount", None)


def test_specific_rate_fit_is_degenerate_when_exposure_rises_after_the_fitted_assays():
    inputs = {
        "volume": [(0, 2), (1, 2), (2, 2), (3, 2)],
        "biomass": [(0, 0), (1, 0), (2, 0), (2.5, 2)],
        "species": [(0, 0), (1, 1), (2, 2), (3, 3)],
    }
    fitted = _evaluate("specific_rate:v1", inputs, direction="formation")
    mean = _evaluate("mean_specific_rate:v1", inputs, direction="formation")

    assert (fitted.outcome, fitted.reason, fitted.value) == (
        "incompatible",
        "degenerate_rate_time",
        None,
    )
    total_exposure = 0.5 * (0 + 4) / 2
    net_formation = 2.5 * 2
    assert _value(mean) == pytest.approx(net_formation / total_exposure)


def test_specific_rate_exposure_follows_the_lower_volume_after_a_sample():
    points: dict[BalanceRole, list[tuple[float, float]]] = {
        "volume": [(0, 1.0), (1, 1.0), (2, 0.5), (4, 0.5)],
        "biomass": [(0, 4.0), (4, 4.0)],
        "species": [(0, 0.0), (4, 4.0)],
    }
    inputs = {role: run_input(series) for role, series in points.items()}
    spec = balance_spec("mean_specific_rate:v1", inputs, gap=2, direction="formation")
    sample = Withdrawals(WithdrawalSource.SAMPLES, ((1, 0.5),))
    result = evaluate_fixture(spec, inputs, withdrawals=sample)
    assert _value(result) == pytest.approx(
        (4.0 * 0.5 + 1.0 * 0.5) / (1 * (4.0 + 4.0) / 2 + 1 * (4.0 + 2.0) / 2 + 2 * (2.0 + 2.0) / 2)
    )


def _evaluate_cell_reference(method, *, end=72, volume=True, numerator="product", species=None):
    density = run_input([(0, 0.5), (24, 1.0), (48, 2.0), (72, 3.0)])
    concentrations = run_input([(0, 0.0), (24, 0.05), (48, 0.15), (72, 0.30)])
    is_specific = method in ("specific_rate:v1", "mean_specific_rate:v1")
    if is_specific:
        inputs = {"biomass": density, "species": concentrations}
    else:
        inputs = {"concentration" if method == "growth_rate_on_amounts:v1" else "biomass": density}
    spec = balance_spec(
        method,
        inputs,
        window={"kind": "interval", "start_hours": 0, "end_hours": end},
        gap=24,
        direction="formation" if is_specific else None,
    )
    if is_specific:
        spec.inputs["species"] = spec.inputs["species"].model_copy(update={"metric_id": OTHER_RUN})
    facts, channels = vessel_facts(RUN, UNIT, [(0, 1.00), (24, 1.00), (48, 1.05), (72, 1.10)])
    if not volume:
        facts, channels = replace(facts, volume=None), {}
    return retain_balance_result(
        evaluate_balance_spec(
            spec,
            inputs,
            {
                UNIT: MetricIdentity(
                    "concentration", "viable_cells", canonical_symbol="10^6 cells/mL"
                ),
                OTHER_RUN: MetricIdentity("concentration", numerator),
            },
            species or {},
            facts=facts,
            channels=channels,
        )
    )


@pytest.mark.reference
def test_viable_cell_reference_case():
    fitted = _evaluate_cell_reference("specific_rate:v1")
    mean = _evaluate_cell_reference("mean_specific_rate:v1")
    assert (fitted.unit, mean.unit) == ("pg/cell/day", "pg/cell/day")
    assert fitted.value == pytest.approx(66.0688, abs=0.00005)
    assert mean.value == pytest.approx(66.0000)

    for end, amount in ((24, 0.05), (48, 0.1575), (72, 0.33)):
        formation = _evaluate(
            "net_formation:v1",
            {
                "volume": [(0, 1.00), (24, 1.00), (48, 1.05), (72, 1.10)],
                "concentration": [(0, 0.0), (24, 0.05), (48, 0.15), (72, 0.30)],
            },
            window={"kind": "interval", "start_hours": 0, "end_hours": end},
            gap=24,
        )
        assert _value(formation) == pytest.approx(amount)

    first = _evaluate_cell_reference("viable_cell_integrals:v1", end=24)
    second = _evaluate_cell_reference("viable_cell_integrals:v1", end=48)
    full = _evaluate_cell_reference("viable_cell_integrals:v1")
    assert (first.value, second.value, full.value) == pytest.approx((7.5e8, 2.3e9, 5.0e9))
    assert full.unit == "cells·day"
    assert full.viable_cell_integrals is not None
    assert full.viable_cell_integrals.ivcd_cell_days_per_l == pytest.approx(4.75e9)
    assert full.viable_cell_integrals.reported is None
    assert first.value is not None
    assert first.value * 24 == pytest.approx(1.8000e10)
    assert first.value * 24 / 1.7312e10 - 1 == pytest.approx(0.040, abs=0.0005)


@pytest.mark.reference
@pytest.mark.parametrize(
    ("imported", "value", "times", "reason"),
    [
        ([(12, 0.4), (36, 1.2), (60, 3.55), (84, 6.05)], 4.0e9, (12, 36, 60, 84), None),
        (
            [(12.2, 0.4), (36.2, 1.2), (60.4, 3.55), (84.4, 6.05)],
            3.965e9,
            (12.2, 36.2, 60.4, 84.4),
            None,
        ),
        ([(24, 0.8), (72, 4.8)], 4.0e9, (24, 72), None),
        ([(12.2, 0.4), (36.2 + 1 / 3600, 1.2), (72, 4.8)], None, None, "bracket_too_wide"),
        ([(24, 0.8), (60.4, 3.55), (84.4 + 1 / 3600, 6.05)], None, None, "bracket_too_wide"),
        ([(11.9, 0.4), (36, 1.2), (72, 4.8)], None, None, "bracket_too_wide"),
        ([(24, 0.8), (60, 3.55), (84.1, 6.05)], None, None, "bracket_too_wide"),
        ([(0, 0), (72, 4.8)], None, None, "bracket_too_wide"),
        ([(36, 1.2), (72, 4.8)], None, None, "no_online_bracket"),
        ([(24, 0.8), (60, 3.55)], None, None, "no_online_bracket"),
    ],
    ids=[
        "both-edges-at-the-cap",
        "fractional-hours-at-the-cap",
        "both-edges-observed",
        "start-one-second-over-the-cap",
        "end-one-second-over-the-cap",
        "start-over-the-cap",
        "end-over-the-cap",
        "whole-window-segment",
        "start-unbracketed",
        "end-unbracketed",
    ],
)
def test_reported_ivcd_is_read_under_the_gap_cap_at_each_window_edge(
    imported, value, times, reason
):
    density = run_input([(0, 0.5), (24, 1.0), (48, 2.0), (72, 3.0)])
    inputs = {
        "biomass": density,
        "run.volume": run_input([(0, 1.00), (24, 1.00), (48, 1.05), (72, 1.10)]),
        REPORTED_IVCD_INPUT: run_input(imported),
    }
    spec = balance_spec(
        "viable_cell_integrals:v1",
        {"biomass": density},
        window={"kind": "interval", "start_hours": 24, "end_hours": 72},
        gap=24,
    )
    facts, _ = vessel_facts(RUN, OTHER_RUN, [])
    result = evaluate_balance_run(
        spec,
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
            read=inputs.__getitem__,
        ),
    )
    assert _value(result) == pytest.approx(4.25e9)
    integrals = result.viable_cell_integrals
    assert integrals is not None
    assert integrals.ivcd_cell_days_per_l == pytest.approx(4.0e9)
    assert integrals.reported_reason == reason
    if value is None:
        assert integrals.reported is None
    else:
        assert integrals.reported is not None
        assert integrals.reported.value_cell_days_per_l == pytest.approx(value)
        assert integrals.reported.reading_times_hours == times
    assert result.accounting[REPORTED_IVCD_INPUT].included == len(imported)
    assert result.unread_inputs == ()


def test_viable_cell_growth_uses_amounts():
    growth = _evaluate_cell_reference("growth_rate_on_amounts:v1")
    assert growth.unit == "1/h"
    assert growth.value == pytest.approx(0.0266797762)


def test_viable_cell_specific_rate_requires_working_volume():
    result = _evaluate_cell_reference("specific_rate:v1", volume=False)
    assert (result.outcome, result.reason, result.role) == (
        "missing",
        "no_volume_channel",
        "volume",
    )


def test_viable_cell_specific_rate_uses_moles_for_a_species_with_a_formula():
    glucose = SpeciesIdentity(Formula({"C": 6, "H": 12, "O": 6}), "yes")
    result = _evaluate_cell_reference(
        "mean_specific_rate:v1", numerator="glucose", species={"glucose": glucose}
    )
    assert result.unit == "pmol/cell/day"
    assert result.value == pytest.approx(0.366348, abs=0.00001)


def _evaluate_cell_consumption(method, biomass, species, formula=None, *, volume=None):
    inputs = {"biomass": run_input(biomass), "species": run_input(species)}
    spec = balance_spec(method, inputs, gap=24, direction="consumption")
    spec.inputs["species"] = spec.inputs["species"].model_copy(update={"metric_id": OTHER_RUN})
    facts, channels = vessel_facts(RUN, UNIT, volume or [(time, 1) for time, _ in biomass])
    identities = {
        UNIT: MetricIdentity("concentration", "viable_cells", canonical_symbol="10^6 cells/mL"),
        OTHER_RUN: MetricIdentity("concentration", "glucose"),
    }
    return retain_balance_result(
        evaluate_balance_spec(
            spec,
            inputs,
            identities,
            {"glucose": SpeciesIdentity(formula, "yes")},
            facts=facts,
            channels=channels,
        )
    )


@pytest.mark.reference
def test_decimal_cell_density_and_volume_give_the_same_endpoint_amount():
    result = _evaluate_cell_consumption(
        "specific_rate:v1",
        [(0, 1), (1, 1), (2, 1.001)],
        [(0, 5), _censored(1, 1e17), (2, 1)],
        volume=[(0, 1.001), (1, 1), (2, 1)],
    )
    assert result.bounds is None
    assert result.value == 96120000 / 2001


@pytest.mark.reference
def test_decimal_cell_conversion_keeps_zero_consumption_at_both_limits():
    result = _evaluate_cell_consumption(
        "specific_rate:v1",
        [(0, 1.001), (1, 1), (2, 1)],
        [(0, 1.001), _censored(1, 10), (2, 1)],
        volume=[(0, 1), (1, 1), (2, 1.001)],
    )
    assert (result.outcome, result.reason) == ("incompatible", "non_positive_consumption")
    assert (result.value, result.bounds) == (None, None)


@pytest.mark.reference
@pytest.mark.parametrize(
    ("method", "grams_per_billion_cell_hours"),
    [
        # Exposure is 0, 36 and 108 (10^9 cells·h). Consumption is 0, 2 and 4.9 to 5 g.
        ("mean_specific_rate:v1", (4.9 / 108, 5 / 108)),
        ("specific_rate:v1", (270 / 6048, 276 / 6048)),
    ],
)
@pytest.mark.parametrize(("formula", "grams_per_mole"), [(None, 1), ("C6H12O6", 180.156)])
def test_viable_cell_consumption_bounds_use_the_reporting_unit(
    method, grams_per_billion_cell_hours, formula, grams_per_mole
):
    result = _evaluate_cell_consumption(
        method,
        [(0, 1), (24, 2), (48, 4)],
        [
            (0, 5),
            (24, 3),
            Observation("residual", ACQUISITION, "good", 0.1, 48, censoring="left"),
        ],
        Formula({"C": 6, "H": 12, "O": 6}) if formula else None,
    )
    assert (result.outcome, result.unit) == (
        "bounded",
        "pmol/cell/day" if formula else "pg/cell/day",
    )
    assert result.value is None and result.display_value is None
    assert result.bounds is not None
    (assay,) = result.bounds.assays
    assert (assay.assay_origin, assay.time_hours, assay.reporting_limit_g_per_l) == (
        "residual",
        48,
        0.1,
    )
    assert (result.bounds.lower, result.bounds.upper) == pytest.approx(
        tuple(rate / 1e9 * 24e12 / grams_per_mole for rate in grams_per_billion_cell_hours)
    )


@pytest.mark.parametrize(
    ("method", "limits"),
    [
        # Each term is 1.03e308 pg/cell/day, so only their sum is outside the number range.
        ("specific_rate:v1", (6e304, 1.5e304)),
        ("mean_specific_rate:v1", (6e304, 3e304)),
    ],
)
def test_cell_consumption_bounds_outside_the_number_range_are_refused(method, limits):
    species = [
        (0, 1),
        *(
            Observation(f"{time} h", ACQUISITION, "good", limit, time, censoring="left")
            for time, limit in zip((2, 3), limits, strict=True)
        ),
    ]
    result = _evaluate_cell_consumption(method, [(0, 1), (3, 1)], species)
    assert (result.outcome, result.reason) == ("incompatible", "out_of_range")
    assert (result.value, result.bounds, result.display_value) == (None, None, None)


def test_consumption_bounds_that_overflow_before_conversion_are_not_finite():
    # The slope weights are 0.1 and 0.3 per 0.001 g·h, so the terms are 0.5e308 and 1.5e308.
    species = [
        (0, 1),
        (1, 1),
        *(
            Observation(f"{time} h", ACQUISITION, "good", 5e305, time, censoring="left")
            for time in (2, 3)
        ),
    ]
    result = _evaluate(
        "specific_rate:v1",
        {"volume": [(0, 1), (3, 1)], "biomass": [(0, 1e-3), (3, 1e-3)], "species": species},
        gap=3,
        direction="consumption",
    )
    assert (result.outcome, result.reason) == ("incompatible", "non_finite_value")
    assert (result.value, result.bounds) == (None, None)


@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_sampled_amounts_outside_the_number_range_are_refused(method):
    # Each hour withdraws 1e308 g, so only their sum is outside the number range.
    result = _evaluate(
        method,
        {
            "volume": [(0, 1), (2, 1)],
            "biomass": [(0, 1), (2, 1)],
            "species": [(0, 2), (1, 2), (2, 2)],
            "sampled_volume": [(0, 0), (1, 5e307), (2, 1e308)],
        },
        gap=2,
        direction="formation",
    )
    assert (result.outcome, result.reason) == ("incompatible", "out_of_range")
    assert (result.value, result.bounds) == (None, None)


@pytest.mark.reference
@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
@pytest.mark.parametrize(
    ("volume", "opening", "limit", "sampled"),
    [
        pytest.param(1, 1e308, 4, 1e308, id="withdrawn"),
        pytest.param(2, 5e307, 1e308, 0, id="closing"),
        pytest.param(1, 1, 1e308, 2, id="net"),
    ],
)
def test_a_finite_slope_cannot_hide_an_overflow_at_the_assay_limit(
    method, volume, opening, limit, sampled
):
    # The last interval withdraws sampled * x / 2. Only the named total reaches 2e308.
    result = retain_balance_result(
        _evaluate(
            method,
            {
                "volume": [(0, volume), (2, volume)],
                "biomass": [(0, 1), (2, 1)],
                "species": [(0, opening), (1, 0), _censored(2, limit)],
                "sampled_volume": [(0, 0), (1, 0), (2, sampled)],
            },
            gap=2,
            direction="consumption",
        )
    )
    assert (result.outcome, result.reason) == ("incompatible", "out_of_range")
    assert (result.value, result.bounds, result.display_value) == (None, None, None)


@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_bounds_that_round_outside_the_number_range_have_no_display_value(method):
    # The largest double is 1.79769e308, and 1.7976e308 rounds to 1.798e308.
    result = _evaluate_cell_consumption(
        method, [(0, 1), (1, 1), (2, 1)], [(0, 1.498e304), (1, 1), _censored(2, 1e299)]
    )
    assert (result.outcome, result.display_value) == ("bounded", None)
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == pytest.approx(
        (1.797588e308, 1.7976e308), rel=1e-12
    )


@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_finite_bounds_keep_a_width_outside_the_number_range(method):
    # Exposure is 0, 0.25 and 0.5 g·h. The final amount is 0 or 1e308 g.
    result = _evaluate(
        method,
        {
            "volume": [(0, 1), (2, 1)],
            "biomass": [(0, 0.25), (2, 0.25)],
            "species": [(0, 5e307), (1, 5e307), _censored(2, 1e308)],
        },
        gap=2,
        direction="consumption",
    )
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == pytest.approx((-1e308, 1e308))


@pytest.mark.parametrize(
    ("method", "rate"),
    [
        # Exposure is 0, 1 and 5e307 g·h, and consumption is 0, 1 and 2 g.
        ("mean_specific_rate:v1", 4e-308),
        ("specific_rate:v1", 3e-308),
    ],
)
def test_a_biomass_reading_near_the_number_range_has_a_finite_rate(method, rate):
    result = _evaluate(
        method,
        {
            "volume": [(0, 1), (2, 1)],
            "biomass": [(0, 1), (1, 1), (2, 1e308)],
            "species": [(0, 3), (1, 2), (2, 1)],
        },
        gap=2,
        direction="consumption",
    )
    assert _value(result) == pytest.approx(rate, rel=1e-15, abs=0)


@pytest.mark.reference
@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_zero_upper_consumption_at_a_decimal_volume_is_refused(method):
    result = _evaluate(
        method,
        {
            "volume": [(0, 0.3), (10, 0.3)],
            "biomass": [(0, 1), (10, 1)],
            "species": [_censored(0, 1), (5, 1), (10, 1)],
        },
        gap=10,
        direction="consumption",
    )
    assert (result.reason, result.bounds) == ("non_positive_consumption", None)


@pytest.mark.reference
@pytest.mark.parametrize("last", [(1, 0), _censored(1, 1)])
def test_a_reading_after_the_fit_cannot_change_the_weights(last):
    result = _evaluate(
        "specific_rate:v1",
        {
            "volume": [(0, 1), (1, 1)],
            "biomass": [(0, 1), (0.6, 1)],
            "species": [(0, 5), (0.1, 4), (0.3, 1e17), (0.5, 2), (0.6, 1), last],
        },
        direction="consumption",
    )
    assert _value(result) == 80 / 13
    assert result.bounds is None


@pytest.mark.reference
@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_interpolated_sampling_cancels_the_opening_weight_at_a_derived_volume(method):
    # The opening volume and the integral of the opening reading's share are both 1/3.
    inputs = {
        "biomass": run_input([(0, 3), (10, 3)]),
        "species": run_input([_censored(0, 1), (5, 0), _censored(10, 1)]),
        "sampled_volume": run_input([(0, 0), (7.5, 1), (10, 1)]),
        "delivered": run_input([(0, 0), (10, 2)]),
    }
    spec = balance_spec(method, inputs, gap=10, direction="consumption")
    volume = RunVolumeSourceDeclare(
        source="weight_over_density",
        metric_id=UNIT,
        broth_mass_tared=True,
        density={"form": "constant", "g_per_l": 3, "source": "reference"},
    )
    result = evaluate_balance_spec(
        spec,
        inputs,
        {UNIT: MetricIdentity("concentration", "product")},
        {},
        facts=RunFacts(OpeningContext(RUN), volume=volume),
        channels={UNIT: Series((0, 10), (1, 1))},
    )
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (19 / 120, 0.2)
    assert [a.assay_origin for a in result.bounds.assays] == ["10 h"]


@pytest.mark.reference
def test_only_the_weighted_withdrawal_has_to_fit_the_number_range():
    inputs = {
        "biomass": run_input([(0, 1), (2, 1)]),
        "species": run_input([(0, 1), (1, 0), _censored(2, 0.1)]),
        "sampled_volume": run_input([(0, 0), (1, 0), (2, 1.6e308)]),
    }
    spec = balance_spec("mean_specific_rate:v1", inputs, gap=2, direction="consumption")
    facts, channels = vessel_facts(
        RUN,
        UNIT,
        [(0, 1), (2, 1)],
        channel_withdrawals=Withdrawals(
            WithdrawalSource.CHANNEL, None, harvested=((1.95, 1.4e308),)
        ),
    )
    result = evaluate_balance_spec(
        spec,
        inputs,
        {UNIT: MetricIdentity("concentration", "product")},
        {},
        facts=facts,
        channels=channels,
    )
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (-1.065e307, 0.5)


@pytest.mark.reference
@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_equal_reported_endpoints_return_a_scalar(method):
    result = _evaluate_cell_consumption(
        method, [(0, 1), (20, 1)], [(0, 1), (10, 1), _censored(20, 9e-17)]
    )
    assert (result.outcome, result.value, result.bounds) == ("value", 1200, None)


@pytest.mark.reference
@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_conversion_can_recover_a_rate_below_the_hourly_float_range(method):
    result = _evaluate_cell_consumption(
        method, [(0, 1), (20, 1)], [(0, 1e-320), (10, 0), _censored(20, 5e-321)]
    )
    assert result.bounds is not None
    assert (result.bounds.lower, result.bounds.upper) == (6e-318, 1.2e-317)


@pytest.mark.reference
@pytest.mark.parametrize("method", ["mean_specific_rate:v1", "specific_rate:v1"])
def test_a_nonzero_endpoint_below_the_reporting_range_is_not_zero(method):
    def consume(limit):
        return _evaluate(
            method,
            {
                "volume": [(0, 1), (2, 1)],
                "biomass": [(0, 10), (2, 10)],
                "species": [(0, 1e-322), (1, 0), _censored(2, limit)],
            },
            gap=2,
            direction="consumption",
        )

    result = consume(9.4e-323)
    assert (result.outcome, result.reason) == ("incompatible", "out_of_range")
    zero = consume(1e-322)
    assert zero.bounds is not None
    assert (zero.bounds.lower, zero.bounds.upper) == (0.0, 5e-324)
