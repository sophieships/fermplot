"""The five scalar methods on typed observations: values, ties, missing and domain rules.

Expected values are hand-derived from the fixtures below, never read back from the
evaluator.
"""

import csv
import json
import math
import os
import subprocess
import sys
from dataclasses import asdict, replace
from fractions import Fraction
from pathlib import Path
from typing import get_args
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.schemas.scientific_specs import ScalarMethodName, ScientificSpecV1
from app.services.scientific_methods import (
    METHOD_REGISTRY,
    ORIGIN_SAMPLE_LIMIT,
    Observation,
    Outcome,
    ReasonCode,
    ResolvedAcquisition,
    ResolvedEventInstant,
    ResolvedInterval,
    RunEvaluationInput,
    Unresolved,
    evaluate,
)

METRIC = UUID("00000000-0000-4000-8000-000000000001")
UNIT = UUID("00000000-0000-4000-8000-000000000002")
OTHER_UNIT = UUID("00000000-0000-4000-8000-000000000003")
RUN = UUID("00000000-0000-4000-8000-00000000000a")
ACQUISITION = UUID("00000000-0000-4000-8000-0000000000aa")
OTHER_ACQUISITION = UUID("00000000-0000-4000-8000-0000000000bb")
EVENT = UUID("00000000-0000-4000-8000-0000000000e1")
PHASE = UUID("00000000-0000-4000-8000-0000000000f1")

PARAMETERLESS_METHODS = ["min:v1", "max:v1", "sample_mean:v1", "last:v1"]
INTERVAL_1_3 = {"kind": "interval", "start_hours": 1, "end_hours": 3}
PHASE_WINDOW = {
    "kind": "phase",
    "phase": {"policy": "unique_phase_type:v1", "phase_type": "production"},
}
EVENT_WINDOW = {
    "kind": "event",
    "event": {"policy": "unique_event_kind:v1", "event_kind": "induction"},
}


def _spec(
    method="max:v1",
    *,
    window=None,
    quality=("good",),
    parameters=None,
    source_kind="measurements",
    dimensionless=False,
    titer_basis=None,
):
    selection = {"quality": list(quality)}
    if window is not None:
        selection["window"] = window
    calculation = {"method": method}
    if parameters is not None:
        calculation["parameters"] = parameters
    return ScientificSpecV1.model_validate(
        {
            "input": {
                "metric_id": str(METRIC),
                "source_kind": source_kind,
                "titer_basis": titer_basis,
            },
            "selection": selection,
            "calculation": calculation,
            "output": {
                "unit_id": None if dimensionless else str(UNIT),
                "dimensionless": dimensionless,
            },
        }
    )


def _event_spec(selection, tolerance_hours=None):
    parameters = {"selection": selection}
    if tolerance_hours is not None:
        parameters["tolerance_hours"] = tolerance_hours
    return _spec("event_value:v1", window=EVENT_WINDOW, parameters=parameters)


def _obs(origin, value, time=None, quality="good", acquisition=ACQUISITION):
    return Observation(
        origin_id=origin,
        acquisition_id=acquisition,
        quality=quality,
        value=value,
        time_hours=time,
    )


def _input(
    observations,
    *,
    acquisition=None,
    values_unit_id=UNIT,
    window_instance=None,
    values_dimensionless=False,
):
    return RunEvaluationInput(
        run_id=RUN,
        acquisition=acquisition or ResolvedAcquisition(ACQUISITION),
        values_unit_id=values_unit_id,
        observations=observations,
        window_instance=window_instance,
        values_dimensionless=values_dimensionless,
    )


def _at_event(event_hours, *observations):
    return _input(observations, window_instance=ResolvedEventInstant(EVENT, event_hours))


def _timed(values_by_time):
    return [_obs(f"o{index}", value, time) for index, (time, value) in enumerate(values_by_time)]


@pytest.mark.parametrize(
    ("method", "value", "origin"), [("min:v1", 1.0, "b"), ("max:v1", 3.0, "a")]
)
def test_extrema_pick_the_extremum_and_name_its_origin(method, value, origin):
    result = evaluate(_spec(method), _input([_obs("a", 3.0), _obs("b", 1.0), _obs("c", 2.0)]))

    assert (result.outcome, result.value) == (Outcome.VALUE, value)
    assert (result.origin_ids, result.tie_count) == ((origin,), 1)
    assert result.accounting.included == 3


def test_equal_extrema_share_the_scalar_and_count_their_ties():
    result = evaluate(_spec("max:v1"), _input([_obs("a", 2.0), _obs("b", 2.0), _obs("c", 1.0)]))

    assert (result.outcome, result.value) == (Outcome.VALUE, 2.0)
    assert (result.origin_ids, result.tie_count) == (("a", "b"), 2)


def test_tie_provenance_keeps_the_full_count_and_a_bounded_origin_sample():
    tied = [_obs(f"p{index:02d}", 7.0) for index in range(20)]

    result = evaluate(_spec("min:v1"), _input(tied))

    assert result.tie_count == 20
    assert result.origin_ids == tuple(f"p{index:02d}" for index in range(ORIGIN_SAMPLE_LIMIT))


@pytest.mark.parametrize(
    ("method", "value"), [("min:v1", 1.0), ("max:v1", 4.0), ("sample_mean:v1", 2.5)]
)
def test_untimed_assays_reduce_on_the_all_window(method, value):
    result = evaluate(
        _spec(method, source_kind="assay_results"), _input([_obs("a", 1.0), _obs("b", 4.0)])
    )

    assert (result.outcome, result.value) == (Outcome.VALUE, value)


@pytest.mark.parametrize("method", PARAMETERLESS_METHODS)
def test_an_empty_selection_is_missing_never_zero(method):
    result = evaluate(_spec(method), _input([]))

    assert (result.outcome, result.value) == (Outcome.MISSING, None)
    assert result.reason is ReasonCode.NO_ELIGIBLE_OBSERVATIONS
    assert result.accounting.total == 0


def test_quality_is_filtered_before_the_reduction():
    observations = [
        _obs("g", 3.0),
        _obs("s", 1000.0, quality="suspect"),
        _obs("b", 5000.0, quality="bad"),
    ]

    good_only = evaluate(_spec("max:v1"), _input(observations))
    with_suspect = evaluate(_spec("max:v1", quality=("good", "suspect")), _input(observations))

    assert (good_only.value, good_only.accounting.quality_excluded) == (3.0, 2)
    assert (with_suspect.value, with_suspect.accounting.quality_excluded) == (1000.0, 1)


def test_interval_window_includes_both_bounds():
    observations = _timed([(0.999, 100.0), (1.0, 10.0), (3.0, 20.0), (3.001, 200.0)])

    result = evaluate(_spec("max:v1", window=INTERVAL_1_3), _input(observations))

    assert result.value == 20.0
    assert (result.accounting.included, result.accounting.outside_window) == (2, 2)


def test_missing_markers_are_excluded_and_counted():
    observations = [_obs("a", None), _obs("b", math.nan), _obs("c", 2.0)]

    result = evaluate(_spec("sample_mean:v1"), _input(observations))

    assert result.value == 2.0
    assert (result.accounting.missing_value, result.accounting.included) == (2, 1)


def test_a_censored_assay_does_not_supply_its_reporting_limit_as_a_value():
    spec = _spec("max:v1", source_kind="assay_results")
    reporting_limit = replace(_obs("below-limit", 10, 2), censoring="left")

    result = evaluate(spec, _input([_obs("measured", 3, 1), reporting_limit]))

    assert (result.value, result.origin_ids) == (3, ("measured",))
    assert (result.accounting.included, result.accounting.missing_value) == (1, 1)


@pytest.mark.reference
@pytest.mark.parametrize("direction", ["left", "right"])
def test_event_match_does_not_step_over_a_censored_harvest(direction):
    spec = _event_spec("prior", 4)
    earlier = _obs("earlier", 8.2, 0)
    at_harvest = replace(_obs("harvest", 0.1, 4), censoring=direction)
    result = evaluate(spec, _at_event(4, earlier, at_harvest))
    assert (result.value, result.reason) == (None, "result_censored")
    assert (result.censoring, result.reporting_limit) == (direction, 0.1)
    absent = evaluate(spec, _at_event(4, earlier, _obs("absent", None, 4)))
    assert (absent.value, absent.distance_hours) == (8.2, 4)


def test_untimed_observations_cannot_enter_a_time_window():
    observations = [_obs("timed", 5.0, 2.0), _obs("assay", 50.0)]

    result = evaluate(_spec("max:v1", window=INTERVAL_1_3), _input(observations))

    assert (result.outcome, result.value) == (Outcome.VALUE, 5.0)
    assert (result.accounting.untimed, result.accounting.included) == (1, 1)


def test_an_infinite_value_inside_the_selection_is_incompatible():
    observations = [_obs("a", 1.0), _obs("b", math.inf)]

    result = evaluate(_spec("max:v1"), _input(observations))

    assert (result.outcome, result.value) == (Outcome.INCOMPATIBLE, None)
    assert result.reason is ReasonCode.NON_FINITE_VALUE
    assert (result.accounting.non_finite, result.accounting.included) == (1, 1)


def test_an_infinite_value_outside_the_selection_is_only_counted_where_it_fell():
    observations = [
        _obs("bad", -math.inf, quality="bad"),
        _obs("early", math.inf, 0.0),
        _obs("kept", 4.0, 2.0),
    ]

    result = evaluate(_spec("max:v1", window=INTERVAL_1_3), _input(observations))

    assert result.value == 4.0
    assert result.accounting.non_finite == 0
    assert (result.accounting.quality_excluded, result.accounting.outside_window) == (1, 1)


def test_every_observation_lands_in_exactly_one_bucket():
    observations = [
        _obs("q", 1.0, 2.0, quality="bad"),
        _obs("m", None, 2.0),
        _obs("n", math.nan, 2.0),
        _obs("u", 1.0),
        _obs("w", 1.0, 9.0),
        _obs("i", math.inf, 2.0),
        _obs("a", 1.0, 1.5),
        _obs("b", 2.0, 2.5),
    ]

    result = evaluate(_spec("max:v1", window=INTERVAL_1_3), _input(observations))

    assert asdict(result.accounting) == {
        "quality_excluded": 1,
        "missing_value": 2,
        "untimed": 1,
        "outside_window": 1,
        "non_finite": 1,
        "included": 2,
    }
    assert result.accounting.total == len(observations)


def test_observations_are_consumed_once_from_an_iterator():
    stream = iter(_timed([(hour, float(hour % 7)) for hour in range(10_000)]))

    result = evaluate(_spec("max:v1"), _input(stream))

    assert (result.value, result.tie_count) == (6.0, 1428)
    assert result.accounting.included == 10_000
    assert next(stream, None) is None


def test_results_serialise_without_non_finite_numbers():
    incompatible = evaluate(_spec("max:v1"), _input([_obs("a", math.inf)]))
    value = evaluate(_spec("max:v1"), _input([_obs("a", 1e308)]))

    for result in (incompatible, value):
        json.dumps(asdict(result), default=str, allow_nan=False)


GF07_POINTS = ((0.0, 0.0), (1.0, 10.0), (10.0, 10.0))
GF07_SPEC = _spec("sample_mean:v1")
GF07_RUN = _input(_timed(GF07_POINTS))
GF07_MEAN = Fraction(20, 3)
GF07_TIME_MEAN = 9.5


@pytest.mark.reference
def test_gf07_sample_mean_is_the_observation_mean_not_time_weighted():
    result = evaluate(GF07_SPEC, GF07_RUN)

    assert result.value == float(GF07_MEAN)
    assert abs(Fraction(result.value) - GF07_MEAN) <= Fraction(1, 10**12)
    assert result.value != GF07_TIME_MEAN
    assert result.accounting.included == len(GF07_POINTS)


def test_gf07_example_runs_without_a_database(tmp_path):
    from scripts import gf07

    backend = Path(__file__).resolve().parents[1]
    env = {key: value for key, value in os.environ.items() if not key.endswith("DATABASE_URL")}
    subprocess.run([sys.executable, "-m", gf07.__name__], cwd=backend, env=env, check=True)
    export = tmp_path / "gf07.html"
    # Without -I, Python adds the working directory and masks a missing notebook import path.
    marimo = [sys.executable, "-I", "-m", "marimo"]
    subprocess.run(
        [*marimo, "export", "html", gf07.__file__, "--no-include-code", "-o", export],
        cwd=backend,
        env=env,
        check=True,
    )
    assert "9.5 g/L" in export.read_text()


def test_sample_mean_accumulates_exactly_before_its_single_rounding():
    result = evaluate(_spec("sample_mean:v1"), _input(_timed([(0, 1e16), (1, 1.0), (2, -1e16)])))

    assert result.value == float(Fraction(1, 3))


def test_sample_mean_of_values_near_the_double_limit_does_not_overflow():
    result = evaluate(_spec("sample_mean:v1"), _input([_obs("a", 1.7e308), _obs("b", 1.7e308)]))

    assert result.value == 1.7e308


def test_sample_mean_does_not_depend_on_consumption_order():
    values = [0.1, 0.2, 0.3, 1e-9, 7.0]
    forward = evaluate(
        _spec("sample_mean:v1"), _input([_obs(f"f{i}", v) for i, v in enumerate(values)])
    )
    backward = evaluate(
        _spec("sample_mean:v1"), _input([_obs(f"b{i}", v) for i, v in enumerate(reversed(values))])
    )

    assert forward.value == backward.value == float(sum(map(Fraction, values)) / 5)


def test_last_takes_the_latest_native_time():
    result = evaluate(_spec("last:v1"), _input(_timed([(0.0, 1.0), (5.0, 50.0), (3.0, 30.0)])))

    assert (result.outcome, result.value, result.time_hours) == (Outcome.VALUE, 50.0, 5.0)
    assert (result.origin_ids, result.tie_count) == (("o1",), 1)


def test_last_with_two_observations_at_the_winning_time_is_ambiguous_even_when_equal():
    observations = [_obs("a", 1.0, 1.0), _obs("b", 9.0, 5.0), _obs("c", 9.0, 5.0)]

    result = evaluate(_spec("last:v1"), _input(observations))

    assert (result.outcome, result.value) == (Outcome.AMBIGUOUS, None)
    assert result.reason is ReasonCode.TIED_WINNING_TIME
    assert (result.time_hours, result.tie_count, result.origin_ids) == (5.0, 2, ("b", "c"))


def test_last_refuses_to_drop_an_untimed_eligible_observation():
    result = evaluate(_spec("last:v1"), _input([_obs("timed", 3.0, 2.0), _obs("assay", 4.0)]))

    assert (result.outcome, result.value) == (Outcome.INCOMPATIBLE, None)
    assert result.reason is ReasonCode.UNTIMED_OBSERVATION
    assert (result.accounting.untimed, result.accounting.included) == (1, 1)


def test_last_ignores_untimed_observations_the_selection_already_excluded():
    observations = [_obs("timed", 3.0, 2.0), _obs("bad", 4.0, quality="bad"), _obs("empty", None)]

    result = evaluate(_spec("last:v1"), _input(observations))

    assert (result.outcome, result.value) == (Outcome.VALUE, 3.0)
    assert result.accounting.untimed == 0


def test_last_under_a_time_window_counts_untimed_as_outside_it():
    observations = [_obs("timed", 3.0, 2.0), _obs("assay", 4.0)]

    result = evaluate(_spec("last:v1", window=INTERVAL_1_3), _input(observations))

    assert (result.outcome, result.value) == (Outcome.VALUE, 3.0)
    assert result.accounting.untimed == 1


@pytest.mark.parametrize(
    ("tolerance", "outcome", "value"),
    [(0.1, Outcome.MISSING, None), (2, Outcome.VALUE, 30.0)],
)
def test_nearest_within_tolerance_or_missing(tolerance, outcome, value):
    result = evaluate(
        _event_spec("nearest", tolerance),
        _at_event(2.0, _obs("a", 10.0, 0.0), _obs("b", 30.0, 3.0)),
    )

    assert (result.outcome, result.value) == (outcome, value)
    if outcome is Outcome.MISSING:
        assert result.reason is ReasonCode.NO_CANDIDATE_WITHIN_TOLERANCE
        assert result.accounting.outside_window == 2
    else:
        assert (result.time_hours, result.event_time_hours, result.distance_hours) == (
            3.0,
            2.0,
            1.0,
        )
        assert result.origin_ids == ("b",)


def test_gf08_zero_valued_neighbour_does_not_become_the_answer():
    result = evaluate(
        _event_spec("nearest", 0.1), _at_event(2.0, _obs("a", 0.0, 0.0), _obs("b", 30.0, 3.0))
    )

    assert (result.outcome, result.value) == (Outcome.MISSING, None)


@pytest.mark.parametrize(
    ("selection", "tolerance", "value", "time", "distance"),
    [
        ("prior", 2, 10.0, 0.0, 2.0),
        ("next", 2, 30.0, 3.0, 1.0),
        ("nearest", 2, 30.0, 3.0, 1.0),
    ],
)
def test_directional_selection_picks_its_own_side(selection, tolerance, value, time, distance):
    result = evaluate(
        _event_spec(selection, tolerance),
        _at_event(2.0, _obs("a", 10.0, 0.0), _obs("b", 30.0, 3.0)),
    )

    assert (result.outcome, result.value) == (Outcome.VALUE, value)
    assert (result.time_hours, result.distance_hours) == (time, distance)


@pytest.mark.parametrize(("selection", "tolerance"), [("prior", 1), ("next", 0.5)])
def test_directional_selection_does_not_reach_across_the_event(selection, tolerance):
    result = evaluate(
        _event_spec(selection, tolerance),
        _at_event(2.0, _obs("a", 10.0, 0.0), _obs("b", 30.0, 3.0)),
    )

    assert (result.outcome, result.reason) == (
        Outcome.MISSING,
        ReasonCode.NO_CANDIDATE_WITHIN_TOLERANCE,
    )


@pytest.mark.parametrize(
    ("selection", "tolerance", "times"),
    [("exact", None, (1.0, 2.0, 3.0)), ("prior", 5, (1.0, 2.0)), ("next", 5, (2.0, 3.0))],
)
def test_an_observation_at_the_event_instant_qualifies_for_every_selection(
    selection, tolerance, times
):
    observations = [_obs(f"t{time}", time * 10, time) for time in times]

    result = evaluate(_event_spec(selection, tolerance), _at_event(2.0, *observations))

    assert (result.outcome, result.value, result.distance_hours) == (Outcome.VALUE, 20.0, 0.0)


def test_exact_selection_needs_time_equality():
    result = evaluate(_event_spec("exact"), _at_event(2.0, _obs("a", 10.0, 1.9999999)))

    assert (result.outcome, result.reason) == (
        Outcome.MISSING,
        ReasonCode.NO_CANDIDATE_WITHIN_TOLERANCE,
    )


def test_two_observations_at_the_exact_instant_are_ambiguous_even_when_equal():
    result = evaluate(
        _event_spec("exact"), _at_event(2.0, _obs("a", 5.0, 2.0), _obs("b", 5.0, 2.0))
    )

    assert (result.outcome, result.value) == (Outcome.AMBIGUOUS, None)
    assert result.reason is ReasonCode.TIED_WINNING_CANDIDATE
    assert (result.tie_count, result.origin_ids) == (2, ("a", "b"))


def test_nearest_candidates_at_equal_distance_on_both_sides_are_a_genuine_tie():
    result = evaluate(
        _event_spec("nearest", 1), _at_event(2.0, _obs("a", 10.0, 1.0), _obs("b", 30.0, 3.0))
    )

    assert (result.outcome, result.reason) == (Outcome.AMBIGUOUS, ReasonCode.TIED_WINNING_CANDIDATE)
    assert (result.tie_count, result.distance_hours, result.event_time_hours) == (2, 1.0, 2.0)


def test_tolerance_boundary_is_inclusive_and_a_unique_boundary_candidate_wins():
    result = evaluate(
        _event_spec("nearest", 1), _at_event(2.0, _obs("a", 10.0, 1.0), _obs("b", 30.0, 3.5))
    )

    assert (result.outcome, result.value, result.distance_hours) == (Outcome.VALUE, 10.0, 1.0)
    assert result.accounting.outside_window == 1


def test_several_non_winning_candidates_in_tolerance_are_not_ambiguous():
    observations = [_obs("a", 25.0, 2.5), _obs("b", 30.0, 3.0), _obs("c", 35.0, 3.5)]

    result = evaluate(_event_spec("nearest", 2), _at_event(2.0, *observations))

    assert (result.outcome, result.value, result.tie_count) == (Outcome.VALUE, 25.0, 1)
    assert result.accounting.included == 3


@pytest.mark.parametrize(
    ("selection", "time", "other_side"), [("prior", 1.0, 4.0), ("next", 3.0, 0.0)]
)
def test_directional_ties_at_the_winning_instant_are_ambiguous(selection, time, other_side):
    observations = [_obs("a", 1.0, time), _obs("b", 2.0, time), _obs("far", 3.0, other_side)]

    result = evaluate(_event_spec(selection, 5), _at_event(2.0, *observations))

    assert (result.outcome, result.reason) == (Outcome.AMBIGUOUS, ReasonCode.TIED_WINNING_CANDIDATE)
    assert result.time_hours == time


def test_untimed_observations_are_never_event_candidates():
    result = evaluate(
        _event_spec("nearest", 2), _at_event(2.0, _obs("a", 30.0, 3.0), _obs("assay", 1.0))
    )

    assert (result.outcome, result.value) == (Outcome.VALUE, 30.0)
    assert result.accounting.untimed == 1


def _never_iterated():
    raise AssertionError("observations must not be read when context is unresolved")
    yield


@pytest.mark.parametrize(
    ("method", "expected", "included", "origins"),
    [
        ("min:v1", 1.25, 3, ("o0",)),
        ("max:v1", 3.75, 3, ("o2",)),
        ("sample_mean:v1", 2.5, 3, ()),
        ("last:v1", 3.75, 3, ("o2",)),
        ("event_value:v1", 2.5, 1, ("o1",)),
    ],
)
def test_dimensionless_methods_match_independent_literal_oracles(
    method, expected, included, origins
):
    event = method == "event_value:v1"
    spec = _spec(
        method,
        dimensionless=True,
        window=EVENT_WINDOW if event else None,
        parameters={"selection": "exact"} if event else None,
    )
    result = evaluate(
        spec,
        _input(
            _timed([(0, 1.25), (1, 2.5), (2, 3.75)]),
            values_unit_id=None,
            values_dimensionless=True,
            window_instance=ResolvedEventInstant(EVENT, 1) if event else None,
        ),
    )

    assert (result.outcome, result.value, result.reason) == (Outcome.VALUE, expected, None)
    assert result.origin_ids == origins
    assert result.accounting.included == included
    assert result.accounting.total == 3
    assert result.accounting.outside_window == 3 - included


@pytest.mark.parametrize("dimensionless", [False, True])
def test_output_identity_mismatch_fails_before_consuming_observations(dimensionless):
    with pytest.raises(ValueError, match="output unit identity"):
        evaluate(
            _spec(dimensionless=dimensionless),
            _input(
                _never_iterated(),
                values_unit_id=UNIT if dimensionless else None,
                values_dimensionless=not dimensionless,
            ),
        )


@pytest.mark.parametrize(
    ("unit_id", "dimensionless"),
    [
        (None, False),
        (UNIT, True),
        (Unresolved(ReasonCode.OUTPUT_UNIT_INCOMPATIBLE), True),
        (None, "true"),
        (None, 1),
    ],
)
def test_input_identity_cannot_infer_or_coerce_dimensionless_values(unit_id, dimensionless):
    with pytest.raises(ValueError, match="dimensionless"):
        _input(_never_iterated(), values_unit_id=unit_id, values_dimensionless=dimensionless)


@pytest.mark.parametrize("dimensionless", [False, True])
def test_unresolved_units_do_not_become_the_requested_dimensionless_identity(dimensionless):
    result = evaluate(
        _spec(dimensionless=dimensionless),
        _input(_never_iterated(), values_unit_id=Unresolved(ReasonCode.OUTPUT_UNIT_INCOMPATIBLE)),
    )

    assert (result.outcome, result.reason, result.value) == (
        Outcome.INCOMPATIBLE,
        ReasonCode.OUTPUT_UNIT_INCOMPATIBLE,
        None,
    )
    assert result.accounting.total == 0


@pytest.mark.parametrize(
    ("reason", "outcome"),
    [
        (ReasonCode.ACQUISITION_NONE_ELIGIBLE, Outcome.MISSING),
        (ReasonCode.ACQUISITION_AMBIGUOUS, Outcome.AMBIGUOUS),
        (ReasonCode.ACQUISITION_BINDING_MISSING, Outcome.INCOMPATIBLE),
    ],
)
def test_unresolved_acquisition_becomes_its_outcome_without_pooling(reason, outcome):
    result = evaluate(_spec("max:v1"), _input(_never_iterated(), acquisition=Unresolved(reason)))

    assert (result.outcome, result.reason, result.value) == (outcome, reason, None)


@pytest.mark.parametrize(
    ("reason", "outcome"),
    [
        (ReasonCode.PHASE_MISSING, Outcome.MISSING),
        (ReasonCode.PHASE_REPEATED, Outcome.AMBIGUOUS),
        (ReasonCode.PHASE_OPEN, Outcome.INCOMPATIBLE),
        (ReasonCode.PHASE_BINDING_MISSING, Outcome.INCOMPATIBLE),
    ],
)
def test_unresolved_phase_is_reported_not_guessed(reason, outcome):
    result = evaluate(
        _spec("max:v1", window=PHASE_WINDOW),
        _input(_never_iterated(), window_instance=Unresolved(reason)),
    )

    assert (result.outcome, result.reason) == (outcome, reason)


@pytest.mark.parametrize(
    ("reason", "outcome"),
    [
        (ReasonCode.EVENT_MISSING, Outcome.MISSING),
        (ReasonCode.EVENT_REPEATED, Outcome.AMBIGUOUS),
        (ReasonCode.EVENT_UNTIMED, Outcome.INCOMPATIBLE),
        (ReasonCode.EVENT_BINDING_MISSING, Outcome.INCOMPATIBLE),
    ],
)
def test_unresolved_event_is_reported_not_guessed(reason, outcome):
    result = evaluate(
        _event_spec("nearest", 2), _input(_never_iterated(), window_instance=Unresolved(reason))
    )

    assert (result.outcome, result.reason) == (outcome, reason)


def test_a_resolved_phase_interval_is_the_window():
    observations = _timed([(0.5, 100.0), (1.0, 10.0), (3.0, 20.0), (3.5, 200.0)])

    result = evaluate(
        _spec("max:v1", window=PHASE_WINDOW),
        _input(observations, window_instance=ResolvedInterval(PHASE, 1.0, 3.0)),
    )

    assert (result.value, result.accounting.outside_window) == (20.0, 2)


@pytest.mark.parametrize(
    ("spec", "run_input", "message"),
    [
        pytest.param(
            _spec("max:v1"),
            _input([_obs("a", 1.0, acquisition=OTHER_ACQUISITION)]),
            "belongs to acquisition",
            id="foreign-acquisition",
        ),
        pytest.param(
            _spec("max:v1"),
            _input([_obs("a", 1.0)], values_unit_id=OTHER_UNIT),
            "output unit",
            id="values-in-another-unit",
        ),
        pytest.param(
            _spec("max:v1", window=INTERVAL_1_3),
            _input([], window_instance=ResolvedInterval(PHASE, 1.0, 3.0)),
            "takes no window_instance",
            id="instance-for-interval-window",
        ),
        pytest.param(
            _spec("max:v1", window=PHASE_WINDOW),
            _input([]),
            "needs a ResolvedInterval",
            id="phase-without-instance",
        ),
        pytest.param(
            _event_spec("nearest", 2),
            _input([], window_instance=ResolvedInterval(PHASE, 1.0, 3.0)),
            "needs a ResolvedEventInstant",
            id="event-with-interval",
        ),
        pytest.param(
            _spec("max:v1"),
            _input([], acquisition=Unresolved(ReasonCode.PHASE_MISSING)),
            "not a reason for acquisition",
            id="reason-in-wrong-slot",
        ),
    ],
)
def test_input_that_contradicts_the_spec_is_a_caller_error(spec, run_input, message):
    with pytest.raises(ValueError, match=message):
        evaluate(spec, run_input)


def _explicit_case(kind, *, binding_run=RUN, resolved_id=None, observations=()):
    instance_id = {"acquisition": ACQUISITION, "phase": PHASE, "event": EVENT}[kind]
    resolved_id = instance_id if resolved_id is None else resolved_id
    selector = {
        "policy": "explicit_per_run:v1",
        "bindings": [{"run_id": str(binding_run), f"{kind}_id": str(instance_id)}],
    }
    payload = _spec().model_dump(mode="json")
    if kind == "acquisition":
        payload["input"]["acquisition_selection"] = selector
        run_input = _input(observations, acquisition=ResolvedAcquisition(resolved_id))
    else:
        payload["selection"]["window"] = {"kind": kind, kind: selector}
        if kind == "phase":
            instance = ResolvedInterval(resolved_id, 1.0, 3.0)
        else:
            payload["calculation"] = {
                "method": "event_value:v1",
                "parameters": {"selection": "exact"},
            }
            instance = ResolvedEventInstant(resolved_id, 2.0)
        run_input = _input(observations, window_instance=instance)
    return ScientificSpecV1.model_validate(payload), run_input


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("acquisition", ReasonCode.ACQUISITION_BINDING_MISSING),
        ("phase", ReasonCode.PHASE_BINDING_MISSING),
        ("event", ReasonCode.EVENT_BINDING_MISSING),
    ],
)
def test_an_explicit_selector_without_this_run_returns_no_result(kind, reason):
    spec, run_input = _explicit_case(
        kind, binding_run=UUID(int=999), observations=_never_iterated()
    )

    result = evaluate(spec, run_input)

    assert (result.outcome, result.reason, result.value) == (Outcome.INCOMPATIBLE, reason, None)


@pytest.mark.parametrize("kind", ["acquisition", "phase", "event"])
def test_an_explicit_selector_rejects_a_different_resolved_identity(kind):
    spec, run_input = _explicit_case(
        kind, resolved_id=UUID(int=999), observations=_never_iterated()
    )

    with pytest.raises(ValueError, match="contradicts the explicit binding"):
        evaluate(spec, run_input)


@pytest.mark.parametrize("kind", ["acquisition", "phase", "event"])
def test_an_explicit_selector_accepts_its_resolved_identity(kind):
    spec, run_input = _explicit_case(kind, observations=[_obs("selected", 7.0, 2.0)])

    result = evaluate(spec, run_input)

    assert (result.outcome, result.value, result.origin_ids) == (Outcome.VALUE, 7.0, ("selected",))


@pytest.mark.parametrize(
    ("build", "reason"),
    [
        pytest.param(lambda: _obs("", 1.0), "origin_id", id="empty-origin"),
        pytest.param(
            lambda: _obs("a", 1.0, quality="questionable"), "unknown.*quality", id="unknown-quality"
        ),
        pytest.param(lambda: _obs("a", 1.0, math.nan), "time_hours.*finite", id="nan-time"),
        pytest.param(lambda: _obs("a", 1.0, math.inf), "time_hours.*finite", id="infinite-time"),
        pytest.param(lambda: _obs("a", True), "value.*bool", id="bool-value"),
        pytest.param(lambda: _obs("a", 1.0, True), "time_hours.*bool", id="bool-time"),
        pytest.param(
            lambda: ResolvedInterval(PHASE, False, 1.0),
            "start_hours.*bool",
            id="bool-interval-start",
        ),
        pytest.param(
            lambda: ResolvedInterval(PHASE, 0.0, True), "end_hours.*bool", id="bool-interval-end"
        ),
        pytest.param(
            lambda: ResolvedEventInstant(EVENT, True), "time_hours.*bool", id="bool-event-time"
        ),
        pytest.param(
            lambda: ResolvedInterval(PHASE, 3.0, 1.0),
            "start_hours <= end_hours",
            id="reversed-interval",
        ),
        pytest.param(
            lambda: ResolvedInterval(PHASE, 0.0, math.inf), "finite bounds", id="open-interval"
        ),
        pytest.param(
            lambda: ResolvedEventInstant(EVENT, math.nan), "finite time_hours", id="nan-event"
        ),
    ],
)
def test_typed_inputs_reject_what_they_cannot_mean(build, reason):
    with pytest.raises(ValueError, match=reason):
        build()


def test_registry_covers_exactly_the_specified_methods():
    assert set(METHOD_REGISTRY) == set(get_args(ScalarMethodName))
    for name, definition in METHOD_REGISTRY.items():
        assert (definition.name, definition.version) == (name, 1)


@pytest.mark.parametrize("method", get_args(ScalarMethodName))
def test_registry_parameters_fixtures_and_identity_are_usable(method):
    definition = METHOD_REGISTRY[method]
    parameters = {"selection": "exact"} if method == "event_value:v1" else {}
    if method == "rate:v1":
        parameters = {"input_basis": {"unit_id": str(UNIT), "dimensionless": False}}
    effective = definition.parameter_schema.model_validate(parameters).model_dump(mode="json")
    expected = {"selection": "exact", "tolerance_hours": 0.0} if parameters else {}
    if method == "rate:v1":
        expected = {"fit": "linear", **parameters}
    assert effective == expected
    with pytest.raises(ValidationError) as error:
        definition.parameter_schema.model_validate(parameters | {"unsupported": 1})
    assert [(item["loc"], item["type"]) for item in error.value.errors()] == [
        (("unsupported",), "extra_forbidden"),
    ]

    for node in definition.fixture_nodes:
        path, function = node.split("::")
        assert Path(__file__).resolve() == (Path(__file__).parents[1] / path).resolve()
        assert callable(globals()[function])

    spec = (
        _event_spec("exact") if method == "event_value:v1" else _spec(method, parameters=parameters)
    )
    run_input = (
        _at_event(2.0, _obs("a", 3.0, 2.0))
        if method == "event_value:v1"
        else _input([_obs("a", 3.0, 2.0)])
    )
    result = evaluate(spec, run_input)
    assert result.implementation_digest == definition.implementation_digest
    assert len(bytes.fromhex(result.implementation_digest)) == 32


@pytest.mark.parametrize("spec", [_spec(window=PHASE_WINDOW), _event_spec("exact")])
def test_unmapped_physical_window_is_incompatible_before_observations(spec):
    def independent_clock():
        pytest.fail("an unrelated source clock must not enter a physical window")
        yield

    result = evaluate(
        spec,
        RunEvaluationInput(
            run_id=RUN,
            acquisition=ResolvedAcquisition(ACQUISITION),
            values_unit_id=UNIT,
            observations=independent_clock(),
            window_instance=Unresolved(ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE),
        ),
    )
    assert result.outcome == Outcome.INCOMPATIBLE
    assert result.reason == ReasonCode.NATIVE_TIME_FRAME_INCOMPATIBLE
    assert result.accounting.total == 0
    assert result.value is None


def _rate_spec(fit="linear", window=None, dimensionless=False):
    return _spec(
        "rate:v1",
        window=window,
        parameters={
            "fit": fit,
            "input_basis": {
                "unit_id": None if dimensionless else str(UNIT),
                "dimensionless": dimensionless,
            },
        },
    ).model_copy(update={"output": _spec().output.model_copy(update={"unit_id": OTHER_UNIT})})


@pytest.mark.parametrize(
    "times,values,slope,r_squared",
    [
        ([0, 1, 3], [1, 2, 2], 2 / 7, 4 / 7),
        ([0, 1, 1, 3], [0, 0, 2, 3], 1, 19 / 27),
        ([0, 1, 2], [10, 12, 14], 2, 1),
        ([0, 1, 2], [25, 29, 33], 4, 1),
    ],
)
def test_rate_independent_goldens(times, values, slope, r_squared):
    result = evaluate(_rate_spec(), _input(iter(_timed(zip(times, values, strict=True)))))
    assert (result.outcome, result.value) == (Outcome.VALUE, slope)
    assert result.fit.r_squared == r_squared
    assert result.fit.n == len(times) == result.accounting.included
    assert (result.fit.actual_start_hours, result.fit.actual_end_hours) == (min(times), max(times))
    assert result.fit.r_squared_reason is None
    assert result.accounting.nonpositive == 0


def test_rate_log_accounting_and_selected_infinity_precedence():
    spec = _rate_spec("log_linear", {"kind": "interval", "start_hours": 0, "end_hours": 3})
    observations = _timed([(0, 1), (1, 2), (3, 8)]) + [
        _obs("bad", 0, -1, "bad"),
        _obs("missing", None, 1),
        _obs("untimed", 4),
        _obs("outside", math.inf, 4),
        _obs("zero", 0, 2),
        _obs("negative", -2, 2),
    ]
    result = evaluate(spec, _input(observations))
    assert result.value == pytest.approx(0.6931471805599453, abs=1e-15)
    assert result.fit.r_squared == pytest.approx(1, abs=1e-15)
    assert asdict(result.accounting) == dict(
        quality_excluded=1,
        missing_value=1,
        untimed=1,
        outside_window=1,
        non_finite=0,
        nonpositive=2,
        included=3,
    )
    assert result.accounting.total == 9
    poisoned = evaluate(spec, _input(observations + [_obs("infinite", math.inf, 2)]))
    assert poisoned.reason == ReasonCode.NON_FINITE_VALUE
    assert poisoned.value is None and poisoned.fit.n == 3
    assert poisoned.fit.r_squared_reason == "fit_unavailable"
    assert poisoned.accounting.total == 10
    all_window = evaluate(_rate_spec(), _input(_timed([(0, 1), (1, 2), (2, 3)]) + [_obs("u", 7)]))
    assert all_window.value == 1 and all_window.accounting.untimed == 1


@pytest.mark.parametrize(
    "points,reason,value,r_squared_reason",
    [
        ([(0, 5), (1, 5), (3, 5)], None, 0, "constant_response"),
        ([(2, 1), (2, 2), (2, 3)], ReasonCode.DEGENERATE_RATE_TIME, None, "fit_unavailable"),
        ([(0, 1), (1, 2)], ReasonCode.INSUFFICIENT_RATE_OBSERVATIONS, None, "fit_unavailable"),
        ([], ReasonCode.INSUFFICIENT_RATE_OBSERVATIONS, None, "fit_unavailable"),
        (
            [(0, -1e308), (1e-308, 0), (2e-308, 1e308)],
            ReasonCode.NON_FINITE_VALUE,
            None,
            "fit_unavailable",
        ),
    ],
)
def test_rate_nonvalue_and_constant_fit_evidence(points, reason, value, r_squared_reason):
    result = evaluate(_rate_spec(), _input(_timed(points)))
    assert (result.reason, result.value) == (reason, value)
    assert result.fit.n == len(points)
    assert result.fit.r_squared is None
    assert result.fit.r_squared_reason == r_squared_reason


def test_rate_basis_is_distinct_and_legacy_serialization_stays_absent():
    from app.schemas.retained_inputs import RetainedScalarResult

    rate = evaluate(
        _rate_spec(dimensionless=True),
        _input(_timed([(0, 1), (1, 2), (2, 3)]), values_unit_id=None, values_dimensionless=True),
    )
    assert rate.value == 1
    with pytest.raises(ValueError, match="identity"):
        evaluate(_rate_spec(), _input([], values_unit_id=OTHER_UNIT))
    retained = RetainedScalarResult.from_result(rate)
    assert retained.model_dump(mode="json")["accounting"]["nonpositive"] == 0
    assert retained.fit.n == 3
    legacy = RetainedScalarResult.from_result(evaluate(_spec(), _input([_obs("a", 3)])))
    payload = legacy.model_dump_json()
    assert '"fit"' not in payload and '"nonpositive"' not in payload
    assert RetainedScalarResult.model_validate_json(payload).model_dump_json() == payload


def _published_od600(series):
    path = (
        Path(__file__).parent
        / "fixtures"
        / "published_growth_rates"
        / "lambauer_kratzer_2022_od600.csv"
    )
    with path.open(newline="", encoding="utf-8") as stream:
        return [
            (float(row["time_h"]), float(row["od600"]))
            for row in csv.DictReader(stream)
            if row["series"] == series
        ]


@pytest.mark.reference
@pytest.mark.parametrize(
    "series,start_hours,end_hours,printed_slope",
    [
        ("gas_1", 47.58333333337214, 71.98333333345363, 0.0705),
        ("gas_2", 52.41666666674428, 75.99999999994179, 0.0903),
        ("gas_3", 53.58333333337214, 70.00000000011642, 0.0849),
        ("gas_4", 42.75, 55.41666666674428, 0.1048),
        ("biomass_guided", 66.83333333325572, 102.16666666668607, 0.0551),
        ("constant_low", 86.29999999998836, 137.66666666680248, 0.0075),
    ],
)
def test_rate_log_linear_reproduces_published_growth_rates(
    series, start_hours, end_hours, printed_slope
):
    """Lambauer and Kratzer, Bioengineering 2022, 9(5), 204: Figure S6 rates on the workbook's OD600."""
    window = {"kind": "interval", "start_hours": start_hours, "end_hours": end_hours}
    result = evaluate(_rate_spec("log_linear", window), _input(_timed(_published_od600(series))))
    assert result.outcome == Outcome.VALUE
    assert result.value == pytest.approx(printed_slope, abs=0.00005)
