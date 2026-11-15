"""Unit tests for configurable quality rules."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.models.domain import MeasurementNormalized, MeasurementType
from app.services.quality_rules import RuleEngine, validate_rule_configs


def _metric(**kwargs) -> MeasurementType:
    return MeasurementType(
        id=uuid4(),
        code=kwargs.pop("code", "test_metric"),
        name=kwargs.pop("name", "Test Metric"),
        **kwargs,
    )


def _rows(values: list[float]) -> list[MeasurementNormalized]:
    measurement_type_id = uuid4()
    data_source_id = uuid4()
    job_id = uuid4()
    return [
        MeasurementNormalized(
            id=uuid4(),
            raw_measurement_id=uuid4(),
            job_id=job_id,
            data_source_id=data_source_id,
            measurement_type_id=measurement_type_id,
            time_hours=float(index),
            value_numeric=value,
            quality="good",
        )
        for index, value in enumerate(values)
    ]


def _flagged_values(
    values: list[float],
    metric: MeasurementType,
    configs: list[dict],
) -> list[float]:
    rows = _rows(values)
    evaluations = RuleEngine().evaluate(rows, metric, configs)
    return [evaluation["row"].value_numeric for evaluation in evaluations]


def test_range_rule_preserves_existing_above_range_shape():
    metric = _metric(valid_range_min=0.0, valid_range_max=10.0)
    rows = _rows([5.0, 11.0])

    evaluations = RuleEngine().evaluate(rows, metric, [])

    assert len(evaluations) == 1
    assert evaluations[0]["row"].value_numeric == 11.0
    assert evaluations[0]["flag"]["rule"] == "above_range"
    assert evaluations[0]["flag"]["severity"] == "warn"


def test_range_rule_flags_below_range_values():
    metric = _metric(valid_range_min=0.0, valid_range_max=10.0)
    rows = _rows([5.0, -2.0])

    evaluations = RuleEngine().evaluate(rows, metric, [])

    assert len(evaluations) == 1
    assert evaluations[0]["row"].value_numeric == -2.0
    assert evaluations[0]["flag"]["rule"] == "below_range"
    assert evaluations[0]["flag"]["severity"] == "warn"
    assert evaluations[0]["flag"]["params"] == {"value": -2.0, "min": 0.0}


def test_range_rule_flags_both_below_and_above_range():
    metric = _metric(valid_range_min=0.0, valid_range_max=10.0)
    rows = _rows([-1.0, 5.0, 11.0])

    evaluations = RuleEngine().evaluate(rows, metric, [])

    flagged = {
        (evaluation["row"].value_numeric, evaluation["flag"]["rule"]) for evaluation in evaluations
    }
    assert flagged == {(-1.0, "below_range"), (11.0, "above_range")}


def test_spike_rule_flags_single_outlier():
    metric = _metric()

    assert _flagged_values(
        [10.0, 10.1, 9.9, 10.0, 10.1, 25.0, 10.2],
        metric,
        [{"rule": "spike", "params": {"window": 5, "threshold_sigma": 4.0}}],
    ) == [25.0]


def test_spike_rule_min_delta_ignores_small_jumps_on_a_smooth_trace():
    metric = _metric()

    assert _flagged_values(
        [50.0, 50.1, 49.9, 50.0, 50.1, 52.0, 50.0, 50.1, 49.9, 50.0, 50.1, 80.0],
        metric,
        [{"rule": "spike", "params": {"window": 5, "threshold_sigma": 4.0, "min_delta": 15.0}}],
    ) == [80.0]


def test_spike_rule_require_return_ignores_a_level_shift():
    metric = _metric()
    configs = [
        {"rule": "spike", "params": {"window": 5, "threshold_sigma": 4.0, "require_return": True}}
    ]

    assert (
        _flagged_values([10.0, 10.1, 9.9, 10.0, 10.1, 40.0, 40.1, 39.9, 40.0], metric, configs)
        == []
    )
    assert _flagged_values(
        [10.0, 10.1, 9.9, 10.0, 10.1, 40.0, 10.1, 9.9, 10.0], metric, configs
    ) == [40.0]


def test_spike_rule_flags_an_excursion_from_a_constant_baseline():
    metric = _metric()

    assert _flagged_values(
        [10.0, 10.0, 10.0, 10.0, 10.0, 100.0, 10.0],
        metric,
        [{"rule": "spike", "params": {"window": 5, "threshold_sigma": 4.0}}],
    ) == [100.0]


def test_spike_rule_ignores_a_constant_trace():
    metric = _metric()

    assert (
        _flagged_values(
            [10.0] * 12,
            metric,
            [{"rule": "spike", "params": {"window": 5, "threshold_sigma": 4.0}}],
        )
        == []
    )


def test_spike_rule_min_delta_ignores_a_small_step_off_a_constant_baseline():
    metric = _metric()

    assert _flagged_values(
        [50.0, 50.0, 50.0, 50.0, 50.0, 50.1, 50.0, 50.0, 50.0, 50.0, 50.0, 80.0],
        metric,
        [{"rule": "spike", "params": {"window": 5, "threshold_sigma": 4.0, "min_delta": 15.0}}],
    ) == [80.0]


def test_spike_rule_require_return_on_a_constant_baseline():
    metric = _metric()
    configs = [
        {"rule": "spike", "params": {"window": 5, "threshold_sigma": 4.0, "require_return": True}}
    ]

    assert _flagged_values([10.0] * 5 + [40.0] * 4, metric, configs) == []
    assert _flagged_values([10.0] * 5 + [40.0] + [10.0] * 3, metric, configs) == [40.0]


def test_flatline_rule_flags_consecutive_span():
    metric = _metric()

    flagged = _flagged_values(
        [7.0, 7.001, 7.002, 7.001, 7.0, 7.2],
        metric,
        [
            {
                "rule": "flatline",
                "params": {"min_consecutive": 5, "epsilon": 0.01},
            }
        ],
    )

    assert flagged == [7.0, 7.001, 7.002, 7.001, 7.0]


def _flatline_spans(values: list[float], params: dict) -> list[tuple[float, float, float]]:
    evaluations = RuleEngine().evaluate(
        _rows(values), _metric(), [{"rule": "flatline", "params": params}]
    )
    return [
        (
            evaluation["row"].time_hours,
            evaluation["flag"]["params"]["span_start_time_hours"],
            evaluation["flag"]["params"]["span_end_time_hours"],
        )
        for evaluation in evaluations
    ]


def test_flatline_rule_ignores_a_slow_ramp():
    ramp = [index * 0.009 for index in range(101)]

    assert _flatline_spans(ramp, {"min_consecutive": 10, "epsilon": 0.01}) == []


def test_flatline_rule_flags_only_the_plateau_after_a_ramp():
    ramp = [index * 0.009 for index in range(100)]
    values = [*ramp, *([0.9] * 12)]

    spans = _flatline_spans(values, {"min_consecutive": 10, "epsilon": 0.01})

    assert spans == [(float(index), 99.0, 111.0) for index in range(99, 112)]


def test_flatline_rule_exact_equality_needs_identical_values():
    values = [7.0, 7.0, 7.0, 7.0, 7.0000001, 7.0, 7.0, 7.0, 7.0, 7.0, 7.1]

    spans = _flatline_spans(values, {"min_consecutive": 4, "epsilon": 0.0})

    assert spans == [
        *[(float(index), 0.0, 3.0) for index in range(4)],
        *[(float(index), 5.0, 9.0) for index in range(5, 10)],
    ]


def test_flatline_rule_reports_two_spans_across_a_jump():
    values = [*([5.0] * 6), *([9.0] * 7)]

    spans = _flatline_spans(values, {"min_consecutive": 5, "epsilon": 0.01})

    assert spans == [
        *[(float(index), 0.0, 5.0) for index in range(6)],
        *[(float(index), 6.0, 12.0) for index in range(6, 13)],
    ]


def test_warmup_rule_flags_initial_window():
    metric = _metric()

    flagged = _flagged_values(
        [20.0, 30.0, 37.0],
        metric,
        [{"rule": "warmup", "params": {"duration_hours": 1.0}}],
    )

    assert flagged == [20.0, 30.0]


def test_warmup_rule_min_deviation_flags_only_points_away_from_the_settled_value():
    metric = _metric()
    configs = [{"rule": "warmup", "params": {"duration_hours": 1.0, "min_deviation": 2.0}}]

    assert _flagged_values([20.0, 36.5, 37.0, 37.1], metric, configs) == [20.0]
    assert _flagged_values([37.0, 37.2, 37.0, 37.1], metric, configs) == []


def test_impossible_rule_flags_hard_bounds():
    metric = _metric()

    flagged = _flagged_values(
        [1.0, -0.5, 2.0],
        metric,
        [{"rule": "impossible", "params": {"hard_min": 0.0}}],
    )

    assert flagged == [-0.5]


def test_rule_config_validation_rejects_unknown_rules():
    with pytest.raises(ValueError, match="Unknown quality rule"):
        validate_rule_configs([{"rule": "mystery", "params": {}, "severity": "warn"}])


@pytest.mark.parametrize(
    "config",
    [
        {"rule": "impossible", "params": {"hard_min": 0, "windwo": 5}, "severity": "warn"},
        {"rule": "spike", "params": {"window": 5, "thresold": 4}, "severity": "warn"},
        {"rule": "flatline", "params": {"min_consecutive": 5, "extra": 1}, "severity": "warn"},
        {"rule": "warmup", "params": {"duration_hours": 1, "extra": 1}, "severity": "warn"},
        {"rule": "range", "params": {"window": 5}, "severity": "warn"},
    ],
)
def test_rule_config_validation_rejects_unknown_params(config):
    with pytest.raises(ValueError, match="does not accept params"):
        validate_rule_configs([config])


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (
            {"rule": "impossible", "params": {"hard_min": float("nan")}, "severity": "warn"},
            "impossible hard_min must be a finite number",
        ),
        (
            {"rule": "impossible", "params": {"hard_max": float("inf")}, "severity": "warn"},
            "impossible hard_max must be a finite number",
        ),
        (
            {
                "rule": "spike",
                "params": {"threshold_sigma": float("nan")},
                "severity": "warn",
            },
            "spike.threshold_sigma must be positive",
        ),
        (
            {"rule": "spike", "params": {"window": float("inf")}, "severity": "warn"},
            "spike.window must be a positive integer",
        ),
        (
            {
                "rule": "flatline",
                "params": {"min_consecutive": float("inf")},
                "severity": "warn",
            },
            "flatline.min_consecutive must be a positive integer",
        ),
        (
            {"rule": "flatline", "params": {"epsilon": float("inf")}, "severity": "warn"},
            "flatline.epsilon must be >= 0",
        ),
        (
            {"rule": "warmup", "params": {"duration_hours": float("nan")}, "severity": "warn"},
            "warmup.duration_hours must be >= 0",
        ),
    ],
)
def test_rule_config_validation_rejects_non_finite_params(config, message):
    with pytest.raises(ValueError, match=message):
        validate_rule_configs([config])


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"rule": "impossible", "params": {}, "severity": "warn"}, "requires hard_min"),
        (
            {
                "rule": "impossible",
                "params": {"hard_min": 10, "hard_max": 1},
                "severity": "warn",
            },
            "hard_min must be <= hard_max",
        ),
        (
            {"rule": "spike", "params": {"window": 0}, "severity": "warn"},
            "spike.window must be a positive integer",
        ),
        (
            {"rule": "spike", "params": {"threshold_sigma": 0}, "severity": "warn"},
            "spike.threshold_sigma must be positive",
        ),
        (
            {"rule": "flatline", "params": {"min_consecutive": 0}, "severity": "warn"},
            "flatline.min_consecutive must be a positive integer",
        ),
        (
            {"rule": "flatline", "params": {"epsilon": -0.01}, "severity": "warn"},
            "flatline.epsilon must be >= 0",
        ),
        (
            {"rule": "warmup", "params": {"duration_hours": -0.1}, "severity": "warn"},
            "warmup.duration_hours must be >= 0",
        ),
        (
            {"rule": "spike", "params": {"min_delta": -1}, "severity": "warn"},
            "spike.min_delta must be >= 0",
        ),
        (
            {"rule": "spike", "params": {"require_return": "yes"}, "severity": "warn"},
            "spike.require_return must be true or false",
        ),
        (
            {"rule": "warmup", "params": {"min_deviation": float("nan")}, "severity": "warn"},
            "warmup.min_deviation must be >= 0",
        ),
        (
            {"rule": "range", "params": {"window": 5}, "severity": "warn"},
            "range rule does not accept params",
        ),
    ],
)
def test_rule_config_validation_rejects_invalid_semantics(config, message):
    with pytest.raises(ValueError, match=message):
        validate_rule_configs([config])


@pytest.mark.parametrize(
    "config",
    [
        {"rule": "impossible", "params": {"hard_min": 0}, "severity": "warn"},
        {"rule": "impossible", "params": {"hard_max": 100}, "severity": "warn"},
        {"rule": "warmup", "params": {"duration_hours": 0}, "severity": "warn"},
        {
            "rule": "flatline",
            "params": {"min_consecutive": 1, "epsilon": 0},
            "severity": "warn",
        },
    ],
)
def test_rule_config_validation_accepts_semantic_edges(config):
    assert validate_rule_configs([config]) == [config]
