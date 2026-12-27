"""Calibrated optical density in yields and nitrogen closures."""

from dataclasses import replace
from datetime import UTC, datetime
from fractions import Fraction
from uuid import UUID

import pytest
from test_scientific_specs_v2 import PHASE_WINDOW, _closure, _entry, _spec

from app.schemas.balance_roles import MetricIdentity
from app.schemas.run_calibrations import RunCalibrationRead
from app.schemas.run_volumes import MetricReference
from app.services.balance.evaluator import BalanceInputAccounting, BalanceReason
from app.services.balance.kernel import Basis, RefusalReason
from app.services.scientific_methods import (
    Outcome,
    ReasonCode,
    ResolvedInterval,
    Unresolved,
)
from tests.scientific_balance_fixtures import evaluate_fixture as evaluate_balance_fixture
from tests.scientific_closure_fixtures import (
    IDENTITIES,
    METRICS,
    NITROGEN,
    SIX_PLACES,
    SPECIES,
)
from tests.scientific_closure_fixtures import (
    constant_series as _flat,
)
from tests.scientific_closure_fixtures import evaluate_fixture as evaluate_closure_fixture
from tests.scientific_closure_fixtures import (
    run_input as _input,
)
from tests.scientific_closure_fixtures import (
    run_inputs as _run_inputs,
)

OD_600 = UUID(int=300)
OD_KEY = "species.0.optical_density"
DRY_KEY = "species.0.concentration"
DRY_WEIGHT = METRICS["biomass", "concentration"]
OD_POINTS = [(0, 0.0), (10, 40.0)]
CALIBRATION = RunCalibrationRead(
    id=UUID(int=301),
    metric=MetricReference(id=OD_600, code="od_600", name="Optical density at 600 nm"),
    g_per_l_per_unit=0.35,
    note="Measured on paired broth samples",
    actor_name="Scientist",
    declared_at=datetime(2026, 12, 2, tzinfo=UTC),
)
CALIBRATIONS = {OD_600: CALIBRATION}
OPTICAL_IDENTITIES = IDENTITIES | {
    OD_600: MetricIdentity("optical_density", "biomass", canonical_symbol="AU")
}


def _closure_run(*, optical_density=OD_POINTS, dry_weight=None, window=None):
    biomass = {"optical_density": OD_600}
    run = {"biomass": {"optical_density": optical_density}, "ammonium": NITROGEN["ammonium"]}
    ammonium = {role: METRICS["ammonium", role] for role in run["ammonium"]}
    if dry_weight is not None:
        biomass["concentration"] = DRY_WEIGHT
    spec = _closure(
        [_entry(**biomass), _entry(**ammonium)],
        element="nitrogen",
        gap=5,
        selection={} if window is None else {"window": window},
    )
    inputs = _run_inputs(run)
    if dry_weight is not None:
        inputs[DRY_KEY] = dry_weight
    return spec, inputs


@pytest.fixture
def yield_run():
    spec = _spec(
        roles={
            "formed_optical_density": OD_600,
            "consumed_concentration": METRICS["glucose", "concentration"],
        },
        gap=5,
        selection={"window": {"kind": "interval", "start_hours": 0, "end_hours": 10}},
    )
    inputs = {
        "volume": _input(_flat(2.0)),
        "formed_optical_density": _input([(-1, 100.0), (0, 10.0), (10, 40.0), (11, 100.0)]),
        "consumed_concentration": _input([(0, 20.0), (10, 5.0)]),
    }
    return spec, inputs


@pytest.mark.parametrize(
    ("volume", "end_mol"),
    [(1.0, 0.113700), (2.0, 0.227399)],
    ids=["14-g-per-liter", "28-g-in-two-liters"],
)
def test_closure_counts_calibrated_biomass_per_liter_of_broth(volume, end_mol):
    spec, inputs = _closure_run()
    result = evaluate_closure_fixture(
        spec, inputs, OPTICAL_IDENTITIES, SPECIES, volume=_flat(volume), calibrations=CALIBRATIONS
    )

    assert result.outcome is Outcome.VALUE
    assert result.closure is not None
    biomass = result.closure.terms["biomass"]
    assert biomass.start_mol == 0
    assert biomass.end_mol == pytest.approx(end_mol, abs=SIX_PLACES)
    assert result.closure.basis["biomass"] is Basis.BROTH
    assert list(result.calibrations) == [OD_KEY]
    assert result.calibrations[OD_KEY].id == UUID(int=301)
    assert result.calibrations[OD_KEY].g_per_l_per_unit == 0.35
    assert result.accounting[OD_KEY] == BalanceInputAccounting(included=2)


def test_yield_uses_calibrated_formation_and_keeps_optical_density_offline(yield_run):
    spec, inputs = yield_run
    result = evaluate_balance_fixture(
        spec, inputs, identities=OPTICAL_IDENTITIES, calibrations=CALIBRATIONS
    )

    assert result.outcome is Outcome.VALUE
    assert result.value == pytest.approx(0.7)
    assert result.accounting["formed_optical_density"] == BalanceInputAccounting(
        included=2, outside_window=2
    )
    assert result.calibrations["formed_optical_density"].g_per_l_per_unit == 0.35


@pytest.mark.parametrize("metric_id", [None, UUID(int=302)])
def test_closure_requires_a_calibration_for_the_optical_density_metric(metric_id):
    spec, inputs = _closure_run()
    calibrations = (
        {}
        if metric_id is None
        else {
            metric_id: CALIBRATION.model_copy(
                update={
                    "metric": MetricReference(
                        id=metric_id, code="od_730", name="Optical density at 730 nm"
                    )
                }
            )
        }
    )
    result = evaluate_closure_fixture(
        spec, inputs, OPTICAL_IDENTITIES, SPECIES, volume=_flat(2.0), calibrations=calibrations
    )

    assert (result.outcome, result.reason, result.role) == (
        Outcome.MISSING,
        BalanceReason.CALIBRATION_MISSING,
        OD_KEY,
    )
    assert result.closure is None
    assert result.calibrations == {}


def test_yield_requires_calibration_before_checking_input_context(yield_run):
    spec, inputs = yield_run
    inputs["consumed_concentration"] = replace(
        inputs["consumed_concentration"],
        acquisition=Unresolved(ReasonCode.ACQUISITION_NONE_ELIGIBLE),
    )

    result = evaluate_balance_fixture(spec, inputs, identities=OPTICAL_IDENTITIES)

    assert (result.outcome, result.reason, result.role) == (
        Outcome.MISSING,
        BalanceReason.CALIBRATION_MISSING,
        "formed_optical_density",
    )
    assert result.value is None
    assert result.accounting["formed_optical_density"] == BalanceInputAccounting()


@pytest.mark.parametrize("calibrations", [CALIBRATIONS, {}], ids=["calibrated", "uncalibrated"])
def test_dry_weight_wins_when_its_acquisition_resolves(calibrations):
    spec, inputs = _closure_run(dry_weight=_input([(0, 1.0), (10, 12.0)]))
    if not calibrations:
        inputs[OD_KEY] = replace(
            inputs[OD_KEY], values_unit_id=Unresolved(ReasonCode.OUTPUT_UNIT_INCOMPATIBLE)
        )
    result = evaluate_closure_fixture(
        spec, inputs, OPTICAL_IDENTITIES, SPECIES, volume=_flat(2.0), calibrations=calibrations
    )

    assert result.outcome is Outcome.VALUE
    assert result.closure is not None
    assert result.closure.terms["biomass"].end_mol == pytest.approx(0.194914, abs=SIX_PLACES)
    assert result.calibrations == {}
    assert result.accounting[OD_KEY] == BalanceInputAccounting()


def test_optical_density_stands_in_when_dry_weight_has_no_eligible_acquisition():
    missing = replace(_input([]), acquisition=Unresolved(ReasonCode.ACQUISITION_NONE_ELIGIBLE))
    spec, inputs = _closure_run(dry_weight=missing, window=PHASE_WINDOW)
    phase = ResolvedInterval(UUID(int=303), 0, 10)
    inputs = {
        key: replace(given, window_instance=phase) if key != DRY_KEY else given
        for key, given in inputs.items()
    }
    result = evaluate_closure_fixture(
        spec, inputs, OPTICAL_IDENTITIES, SPECIES, volume=_flat(2.0), calibrations=CALIBRATIONS
    )

    assert result.outcome is Outcome.VALUE
    assert result.closure is not None
    assert result.closure.terms["biomass"].end_mol == pytest.approx(0.227399, abs=SIX_PLACES)
    assert list(result.calibrations) == [OD_KEY]
    assert result.accounting[DRY_KEY] == BalanceInputAccounting()


def test_an_empty_dry_weight_acquisition_still_takes_precedence():
    spec, inputs = _closure_run(dry_weight=_input([]))
    result = evaluate_closure_fixture(
        spec, inputs, OPTICAL_IDENTITIES, SPECIES, volume=_flat(2.0), calibrations=CALIBRATIONS
    )

    assert (result.outcome, result.reason, result.role) == (
        Outcome.MISSING,
        RefusalReason.INSUFFICIENT_OBSERVATIONS,
        DRY_KEY,
    )
    assert result.calibrations == {}


def test_a_closure_refusal_names_the_optical_density_input_it_read():
    spec, inputs = _closure_run(optical_density=[(10, 40.0)])
    result = evaluate_closure_fixture(
        spec, inputs, OPTICAL_IDENTITIES, SPECIES, volume=_flat(2.0), calibrations=CALIBRATIONS
    )

    assert (result.outcome, result.reason, result.role) == (
        Outcome.MISSING,
        RefusalReason.INSUFFICIENT_OBSERVATIONS,
        OD_KEY,
    )
    assert result.closure is None


def test_a_yield_refusal_names_the_optical_density_input_it_read(yield_run):
    spec, inputs = yield_run
    inputs["formed_optical_density"] = _input([(10, 40.0)])
    result = evaluate_balance_fixture(
        spec, inputs, identities=OPTICAL_IDENTITIES, calibrations=CALIBRATIONS
    )

    assert (result.outcome, result.reason, result.role) == (
        Outcome.MISSING,
        RefusalReason.INSUFFICIENT_OBSERVATIONS,
        "formed_optical_density",
    )


@pytest.mark.reference
def test_optical_density_yield_uses_both_endpoint_volumes(yield_run):
    spec, inputs = yield_run
    inputs["volume"] = _input([(0, 2), (5, 2.25), (10, 2.5)])
    result = evaluate_balance_fixture(
        spec, inputs, identities=OPTICAL_IDENTITIES, calibrations=CALIBRATIONS
    )
    # Dry mass increases from 7 to 35 g while substrate falls from 40 to 12.5 g.
    assert result.value == pytest.approx(Fraction(56, 55), abs=1e-12)
