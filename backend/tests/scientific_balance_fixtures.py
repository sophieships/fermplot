"""Canonical series and evaluator inputs shared by the scientific balance tests."""

from uuid import UUID

from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.services.balance.evaluator import evaluate_balance_spec
from app.services.balance.kernel import OpeningContext, Series
from app.services.balance.run_facts import RunFacts
from app.services.scientific_methods import (
    Observation,
    Outcome,
    ResolvedAcquisition,
    RunEvaluationInput,
)

RUN, OTHER_RUN, ACQUISITION, UNIT, PHASE = (UUID(int=index) for index in range(1, 6))
HOURS = [float(t) for t in range(11)]
GAP = 1.0
GROWTH, NET, YIELD = "growth_rate_on_amounts:v1", "net_formation:v1", "yield:v1"
PHASE_WINDOW = {"kind": "phase", "phase": {"policy": "unique_phase_type:v1", "phase_type": "x"}}


def points(times, f):
    return [(t, f(t)) for t in times]


def run_input(points, *, run=RUN, unit=UNIT, acquisition=None, instance=None, dimensionless=False):
    observations = [
        point
        if isinstance(point, Observation)
        else Observation(
            origin_id=str(index),
            acquisition_id=ACQUISITION,
            quality="good",
            value=point[1],
            time_hours=point[0],
        )
        for index, point in enumerate(points)
    ]
    return RunEvaluationInput(
        run_id=run,
        acquisition=acquisition or ResolvedAcquisition(ACQUISITION),
        values_unit_id=unit,
        observations=observations,
        window_instance=instance,
        values_dimensionless=dimensionless,
    )


def balance_spec(method, roles, window=None, gap=GAP, *, direction=None):
    parameters = {"max_bracket_gap_hours": gap}
    if direction is not None:
        parameters["direction"] = direction
    return ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {
                role: {
                    "metric_id": str(UNIT),
                    "source_kind": (
                        "assay_results"
                        if role in {"consumed_concentration", "species"}
                        or (method == NET and role == "concentration")
                        else "measurements"
                    ),
                }
                for role in roles
                if role != "volume"
            },
            "selection": {"window": window or {"kind": "all"}},
            "calculation": {"method": method, "parameters": parameters},
        }
    )


def vessel_facts(run, volume_id, points, **kwargs):
    opening = kwargs.pop("opening", OpeningContext(run, 0))
    return RunFacts(
        opening,
        volume=RunVolumeSourceDeclare(
            source="measured", metric_id=volume_id, reading="ungassed_volume"
        ),
        **kwargs,
    ), {volume_id: Series.from_points(points)}


def evaluate_fixture(
    spec,
    inputs,
    *,
    opening=None,
    formation_species="product",
    withdrawals=None,
    samples=(),
    sample_order=None,
    calibrations=None,
    identities=None,
):
    supplied = {role: given for role, given in inputs.items() if role != "volume"}
    volume = inputs.get("volume")
    points = (
        []
        if volume is None
        else [
            (o.time_hours, o.value)
            for o in volume.observations
            if o.time_hours is not None and o.value is not None
        ]
    )
    facts, channels = vessel_facts(
        RUN,
        UNIT,
        points,
        opening=opening or OpeningContext(RUN, 0),
        **({"withdrawals": withdrawals} if withdrawals else {}),
        calibrations=calibrations or {},
        samples=samples,
        sample_order=sample_order,
    )
    if identities is None:
        identities = {UNIT: MetricIdentity("concentration", formation_species)}
    return evaluate_balance_spec(spec, supplied, identities, {}, facts=facts, channels=channels)


def evaluate_run(method, inputs, window=None, gap=GAP, *, inoculation=0, direction=None):
    runs = {
        role: x if isinstance(x, RunEvaluationInput) else run_input(x) for role, x in inputs.items()
    }
    return evaluate_fixture(
        balance_spec(method, runs, window, gap, direction=direction),
        runs,
        opening=OpeningContext(RUN, inoculation),
        formation_species="product",
    )


def vessel_inputs(volume=lambda t: 2.0, sampled=None, online=HOURS):
    vessel = {"volume": points(online, volume)}
    if sampled is not None:
        vessel["sampled_volume"] = points(online, sampled)
    return vessel


def balance_value(result):
    assert result.outcome is Outcome.VALUE, result
    return result.value
