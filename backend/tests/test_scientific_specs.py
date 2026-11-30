"""ScientificSpecV1 accepts exactly the closed effective selection and rejects the rest."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from app.schemas.scientific_specs import ScientificSpecV1

METRIC = UUID("00000000-0000-4000-8000-000000000001")
UNIT = UUID("00000000-0000-4000-8000-000000000002")
RUN_A = UUID("00000000-0000-4000-8000-00000000000a")
RUN_B = UUID("00000000-0000-4000-8000-00000000000b")
ACQUISITION_A = UUID("00000000-0000-4000-8000-0000000000aa")
ACQUISITION_B = UUID("00000000-0000-4000-8000-0000000000bb")

EVENT_WINDOW = {
    "kind": "event",
    "event": {"policy": "unique_event_type:v1", "event_type": "induction"},
}


def _payload(**overrides):
    payload = {
        "input": {"metric_id": str(METRIC), "source_kind": "measurements"},
        "calculation": {"method": "max:v1"},
        "output": {"unit_id": str(UNIT)},
    }
    payload.update(overrides)
    return payload


def _event_payload(event_selection="nearest", tolerance_hours=2, **overrides):
    parameters = {"selection": event_selection}
    if tolerance_hours is not None:
        parameters["tolerance_hours"] = tolerance_hours
    return _payload(
        **{
            "selection": {"window": EVENT_WINDOW},
            "calculation": {"method": "event_value:v1", "parameters": parameters},
            **overrides,
        }
    )


def test_minimal_spec_dumps_every_effective_default():
    spec = ScientificSpecV1.model_validate(_payload())

    assert spec.model_dump(mode="json") == {
        "schema_version": 1,
        "input": {
            "metric_id": str(METRIC),
            "source_kind": "measurements",
            "acquisition_selection": {"policy": "unique_eligible_acquisition:v1"},
            "assay_method": None,
        },
        "selection": {
            "window": {"kind": "all"},
            "quality": ["good"],
            "missing_policy": "no_result_with_reason",
        },
        "calculation": {"method": "max:v1", "parameters": {}},
        "output": {"unit_id": str(UNIT), "dimensionless": False},
    }


def test_dimensionless_output_requires_and_retains_its_explicit_identity():
    spec = ScientificSpecV1.model_validate(
        _payload(output={"unit_id": None, "dimensionless": True})
    )

    assert spec.model_dump(mode="json")["output"] == {
        "unit_id": None,
        "dimensionless": True,
    }
    assert ScientificSpecV1.model_validate_json(spec.model_dump_json()) == spec


@pytest.mark.parametrize(
    "output",
    [
        {},
        {"dimensionless": True},
        {"unit_id": None},
        {"unit_id": None, "dimensionless": False},
        {"unit_id": str(UNIT), "dimensionless": True},
        {"unit_id": None, "dimensionless": "true"},
        {"unit_id": None, "dimensionless": 1},
    ],
)
def test_output_does_not_infer_or_coerce_dimensionless_identity(output):
    with pytest.raises(ValidationError):
        ScientificSpecV1.model_validate(_payload(output=output))


def test_exact_event_selection_persists_its_zero_tolerance():
    spec = ScientificSpecV1.model_validate(_event_payload("exact", tolerance_hours=None))

    assert spec.model_dump(mode="json")["calculation"]["parameters"] == {
        "selection": "exact",
        "tolerance_hours": 0.0,
    }


def test_effective_dump_round_trips_to_an_equal_spec():
    spec = ScientificSpecV1.model_validate(
        _payload(
            input={
                "metric_id": str(METRIC),
                "source_kind": "assay_results",
                "assay_method": " HPLC ",
                "acquisition_selection": {
                    "policy": "explicit_per_run:v1",
                    "bindings": [
                        {"run_id": str(RUN_A), "acquisition_id": str(ACQUISITION_A)},
                        {"run_id": str(RUN_B), "acquisition_id": str(ACQUISITION_B)},
                    ],
                },
            },
            selection={
                "window": {
                    "kind": "phase",
                    "phase": {"policy": "unique_phase_type:v1", "phase_type": "production"},
                },
                "quality": ["suspect", "good"],
            },
            calculation={"method": "sample_mean:v1"},
        )
    )

    dumped = spec.model_dump(mode="json")
    assert dumped["input"]["assay_method"] == "HPLC"
    assert dumped["selection"]["quality"] == ["good", "suspect"]
    assert ScientificSpecV1.model_validate(dumped) == spec
    assert hash(spec) == hash(ScientificSpecV1.model_validate(dumped))


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(_payload(comment="why"), id="top-level"),
        pytest.param(
            _payload(
                input={"metric_id": str(METRIC), "source_kind": "measurements", "unit": "g/L"}
            ),
            id="input",
        ),
        pytest.param(_payload(selection={"phase": "production"}), id="selection"),
        pytest.param(
            _payload(selection={"window": {"kind": "all", "start_hours": 0}}), id="window"
        ),
        pytest.param(_payload(output={"unit_id": str(UNIT), "symbol": "g/L"}), id="output"),
        pytest.param(
            _payload(calculation={"method": "max:v1", "parameters": {"tolerance_hours": 1}}),
            id="parameterless-method-parameter",
        ),
        pytest.param(
            _event_payload()
            | {
                "calculation": {
                    "method": "event_value:v1",
                    "parameters": {"selection": "nearest", "tolerance_hours": 2, "window": 1},
                }
            },
            id="event-value-parameter",
        ),
        pytest.param(
            _payload(
                input={
                    "metric_id": str(METRIC),
                    "source_kind": "measurements",
                    "acquisition_selection": {
                        "policy": "explicit_per_run:v1",
                        "bindings": [
                            {
                                "run_id": str(RUN_A),
                                "acquisition_id": str(ACQUISITION_A),
                                "label": "probe",
                            }
                        ],
                    },
                }
            ),
            id="binding",
        ),
    ],
)
def test_unknown_fields_and_parameters_are_rejected(payload):
    with pytest.raises(ValidationError):
        ScientificSpecV1.model_validate(payload)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        pytest.param(_payload(schema_version=2), "schema_version", id="schema-version"),
        pytest.param(_payload(calculation={"method": "growth_rate:v1"}), "method", id="method"),
        pytest.param(
            _payload(input={"metric_id": str(METRIC), "source_kind": "either"}),
            "source_kind",
            id="source-either",
        ),
        pytest.param(
            _payload(
                input={
                    "metric_id": str(METRIC),
                    "source_kind": "measurements",
                    "acquisition_selection": {"policy": "pool_all:v1"},
                }
            ),
            "policy",
            id="acquisition-policy",
        ),
        pytest.param(
            _payload(
                input={
                    "metric_id": str(METRIC),
                    "source_kind": "measurements",
                    "acquisition_selection": {"policy": "explicit_per_run:v1", "bindings": []},
                }
            ),
            "at least 1",
            id="no-bindings",
        ),
        pytest.param(
            _payload(
                input={
                    "metric_id": str(METRIC),
                    "source_kind": "measurements",
                    "acquisition_selection": {
                        "policy": "explicit_per_run:v1",
                        "bindings": [
                            {"run_id": str(RUN_A), "acquisition_id": str(ACQUISITION_A)},
                            {"run_id": str(RUN_A), "acquisition_id": str(ACQUISITION_B)},
                        ],
                    },
                }
            ),
            "bound more than once",
            id="run-bound-twice",
        ),
        pytest.param(
            _payload(
                input={
                    "metric_id": str(METRIC),
                    "source_kind": "measurements",
                    "assay_method": "HPLC",
                }
            ),
            "assay_method applies only",
            id="assay-method-on-measurements",
        ),
        pytest.param(
            _payload(
                input={
                    "metric_id": str(METRIC),
                    "source_kind": "assay_results",
                    "assay_method": "   ",
                }
            ),
            "at least 1 character",
            id="blank-assay-method",
        ),
        pytest.param(_payload(selection={"quality": ["bad"]}), "quality", id="quality-bad"),
        pytest.param(
            _payload(selection={"quality": ["suspect"]}), "include good", id="suspect-only"
        ),
        pytest.param(_payload(selection={"quality": []}), "at least one", id="quality-empty"),
        pytest.param(
            _payload(selection={"quality": ["good", "good"]}), "repeat", id="quality-repeated"
        ),
        pytest.param(
            _payload(selection={"missing_policy": "zero"}), "missing_policy", id="missing-policy"
        ),
        pytest.param(
            _payload(selection={"window": {"kind": "interval", "start_hours": 3, "end_hours": 1}}),
            "start_hours must not exceed",
            id="interval-reversed",
        ),
        pytest.param(
            _payload(
                selection={
                    "window": {"kind": "interval", "start_hours": 0, "end_hours": float("inf")}
                }
            ),
            "finite",
            id="interval-infinite",
        ),
        pytest.param(
            _payload(
                selection={
                    "window": {"kind": "interval", "start_hours": float("nan"), "end_hours": 1}
                }
            ),
            "finite",
            id="interval-nan",
        ),
        pytest.param(
            _payload(selection={"window": {"kind": "since_inoculation"}}), "kind", id="window-kind"
        ),
        pytest.param(
            _payload(
                selection={
                    "window": {
                        "kind": "phase",
                        "phase": {"policy": "first_named:v1", "phase_type": "production"},
                    }
                }
            ),
            "policy",
            id="phase-policy",
        ),
        pytest.param(
            _payload(selection={"window": EVENT_WINDOW}),
            "only for event_value:v1",
            id="event-window-without-event-value",
        ),
        pytest.param(
            _payload(
                calculation={
                    "method": "event_value:v1",
                    "parameters": {"selection": "nearest", "tolerance_hours": 2},
                }
            ),
            "needs a window of kind 'event'",
            id="event-value-without-event-window",
        ),
        pytest.param(
            _event_payload("exact", tolerance_hours=1), "tolerance_hours 0", id="exact-tolerance"
        ),
        pytest.param(
            _event_payload("nearest", tolerance_hours=None),
            "tolerance_hours",
            id="nearest-without-tolerance",
        ),
        pytest.param(
            _event_payload("prior", tolerance_hours=0), "positive", id="prior-zero-tolerance"
        ),
        pytest.param(
            _event_payload("next", tolerance_hours=-1), "positive", id="next-negative-tolerance"
        ),
        pytest.param(
            _event_payload("nearest", tolerance_hours=float("inf")), "finite", id="nearest-infinite"
        ),
        pytest.param(_event_payload("closest"), "selection", id="event-selection"),
    ],
)
def test_out_of_contract_values_are_rejected(payload, message):
    with pytest.raises(ValidationError, match=message):
        ScientificSpecV1.model_validate(payload)


def test_interval_may_be_a_single_instant():
    spec = ScientificSpecV1.model_validate(
        _payload(selection={"window": {"kind": "interval", "start_hours": 4, "end_hours": 4}})
    )

    assert spec.selection.window.start_hours == spec.selection.window.end_hours == 4


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(_payload(schema_version=True), id="bool-version"),
        pytest.param(_payload(schema_version=1.0), id="float-version"),
        pytest.param(
            _payload(
                selection={"window": {"kind": "interval", "start_hours": False, "end_hours": 1}}
            ),
            id="bool-start",
        ),
        pytest.param(
            _payload(
                selection={"window": {"kind": "interval", "start_hours": 0, "end_hours": True}}
            ),
            id="bool-end",
        ),
        pytest.param(_event_payload(tolerance_hours=True), id="bool-tolerance"),
        pytest.param(_event_payload("exact", tolerance_hours=False), id="bool-exact-tolerance"),
    ],
)
def test_numbers_are_not_coerced_from_booleans(payload):
    with pytest.raises(ValidationError):
        ScientificSpecV1.model_validate(payload)


def test_explicit_event_bindings_keep_one_instance_per_run():
    event_id = UUID("00000000-0000-4000-8000-0000000000e1")
    spec = ScientificSpecV1.model_validate(
        _event_payload(
            "exact",
            tolerance_hours=None,
            selection={
                "window": {
                    "kind": "event",
                    "event": {
                        "policy": "explicit_per_run:v1",
                        "bindings": [{"run_id": str(RUN_A), "event_id": str(event_id)}],
                    },
                }
            },
        )
    )

    (binding,) = spec.selection.window.event.bindings
    assert (binding.run_id, binding.event_id) == (RUN_A, event_id)


def test_spec_is_immutable():
    spec = ScientificSpecV1.model_validate(_payload())

    with pytest.raises(ValidationError):
        spec.selection.quality = ("good", "suspect")


def test_rate_requires_explicit_basis_and_closed_fit_with_catalogue_output():
    from app.schemas.scientific_specs import evaluator_input_basis

    payload = _payload(
        calculation={
            "method": "rate:v1",
            "parameters": {"input_basis": {"unit_id": None, "dimensionless": True}},
        }
    )
    spec = ScientificSpecV1.model_validate(payload)
    assert spec.calculation.parameters.fit == "linear"
    assert evaluator_input_basis(spec).dimensionless
    assert spec.output.unit_id == UNIT and not spec.output.dimensionless
    for calculation in [
        {"method": "rate:v1"},
        {"method": "rate:v1", "parameters": {"fit": "linear"}},
        {"method": "rate:v1", "parameters": {"input_basis": {"unit_id": None}}},
        {
            "method": "rate:v1",
            "parameters": {"input_basis": {"unit_id": str(UNIT)}, "fit": "polynomial"},
        },
        {
            "method": "rate:v1",
            "parameters": {"input_basis": {"unit_id": str(UNIT)}, "denominator": "minute"},
        },
    ]:
        with pytest.raises(ValidationError):
            ScientificSpecV1.model_validate(_payload(calculation=calculation))
    with pytest.raises(ValidationError):
        ScientificSpecV1.model_validate(
            {**payload, "output": {"unit_id": None, "dimensionless": True}}
        )
    with pytest.raises(ValidationError):
        ScientificSpecV1.model_validate({**payload, "selection": {"window": EVENT_WINDOW}})
