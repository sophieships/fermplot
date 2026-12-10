"""Stamp the effective scientific specification choices at authoring."""

from collections.abc import Sequence
from typing import Any

from pydantic import JsonValue
from sqlalchemy.orm import Session

from app.core.analysis_choice_types import FactName
from app.core.analysis_choices import ChoiceKey
from app.core.choice_records import choice_record, person_origin
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.models.domain import ExperimentChange, ExperimentResponseSpecVersion
from app.schemas.analysis_choice_records import (
    CHOICE_RECORDS,
    ChoiceFact,
    ChoiceRecord,
    DefaultOrigin,
    GuaranteeOrigin,
    PersonOrigin,
)
from app.schemas.balance_specs import ScientificSpecV2, spec_inputs


def _balance_choices(spec: dict[str, Any]) -> dict[ChoiceKey, tuple[JsonValue, bool]]:
    inputs: dict[str, JsonValue] = {}
    acquisition_policies = []
    acquisitions: dict[str, JsonValue] = {}
    for key, given in spec_inputs(ScientificSpecV2.model_validate(spec)).items():
        record: dict[str, JsonValue] = given.model_dump(mode="json")
        acquisitions[key] = record.pop("acquisition_selection")
        inputs[key] = record
        acquisition_policies.append(given.acquisition_selection.policy)
    calculation, selection = spec["calculation"], spec["selection"]
    parameters = dict(calculation["parameters"])
    direction = parameters.pop("direction", None)
    values: dict[ChoiceKey, tuple[JsonValue, bool]] = {
        "response_input": (inputs, False),
        "response_method": (calculation["method"], False),
        "response_acquisition": (
            acquisitions,
            all(policy == "unique_eligible_acquisition:v1" for policy in acquisition_policies),
        ),
        "response_qualities": (selection["quality"], selection["quality"] == ["good"]),
        "response_window": (selection["window"], selection["window"]["kind"] == "all"),
        "balance_parameters": (
            parameters
            | {key: spec[key] for key in ("species", "absent_gases", "gas") if key in spec},
            False,
        ),
    }
    if direction is not None:
        values["specific_rate_direction"] = (direction, False)
    return values


def specification_choices(
    spec: dict[str, Any],
    authored: PersonOrigin | GuaranteeOrigin,
    previous: Sequence[ChoiceRecord] = (),
    *,
    metric_code: str | None = None,
) -> list[ChoiceRecord]:
    """Stamp changed choices and preserve origins of unchanged choices."""
    if spec["schema_version"] == 2:
        prior = {choice.key: choice for choice in previous}
        return [
            prior[key]
            if key in prior and prior[key].value == value
            else choice_record(key, value, None if default else authored)
            for key, (value, default) in _balance_choices(spec).items()
        ]
    inputs, selection = spec["input"], spec["selection"]
    acquisition, window = inputs["acquisition_selection"], selection["window"]
    method, parameters = spec["calculation"]["method"], spec["calculation"]["parameters"]
    values: dict[ChoiceKey, tuple[JsonValue, bool]] = {
        "response_input": (
            {
                key: inputs[key]
                for key in (
                    "metric_id",
                    "source_kind",
                    "assay_method",
                    "titer_basis",
                    "density_kg_per_l",
                )
                if key in inputs
            },
            False,
        ),
        "response_method": (method, False),
        "response_output_unit": (spec["output"], False),
        "response_acquisition": (
            acquisition,
            acquisition["policy"] == "unique_eligible_acquisition:v1",
        ),
        "response_qualities": (selection["quality"], selection["quality"] == ["good"]),
        "response_window": (window, window["kind"] == "all"),
    }
    if method == "rate:v1":
        values["rate_fit"] = (parameters["fit"], parameters["fit"] == "linear")
        values["rate_input_basis"] = (parameters["input_basis"], False)
    if method == "event_value:v1":
        values["event_value_matching"] = (parameters["selection"], False)
        values["event_value_tolerance"] = (
            parameters["tolerance_hours"],
            parameters.get("tolerance_rule") is not None,
        )
    prior = {choice.key: choice for choice in previous}
    facts: dict[FactName, JsonValue] = {
        "event_selection": parameters.get("selection"),
        "reading_source_kind": inputs["source_kind"],
        "metric_code": metric_code,
    }
    if method == "event_value:v1" and parameters["selection"] == "exact":
        prior["event_value_tolerance"] = choice_record(
            "event_value_tolerance",
            0,
            DefaultOrigin(
                kind="default",
                rule_id="exact_event_zero_tolerance",
                rule_version=1,
                facts=[ChoiceFact(name="event_selection", value="exact")],
            ),
        )
    return [
        prior[key]
        if key in prior
        and prior[key].value == value
        and (
            key != "event_value_tolerance"
            or (
                parameters["selection"] == "exact"
                or (not default and isinstance(prior[key].origin, PersonOrigin))
            )
        )
        else choice_record(
            key,
            value,
            None if default else authored,
            facts=facts,
        )
        for key, (value, default) in values.items()
    ]


def version_choices(db: Session, version: ExperimentResponseSpecVersion) -> list[ChoiceRecord]:
    """Read stamps or recover authorship from a legacy specification's immutable change."""
    if version.choices is not None:
        return CHOICE_RECORDS.validate_json(canonical_bytes(version.choices, ASCII_COMPACT_FINITE))
    change = db.get_one(ExperimentChange, version.change_id)
    principal = change.actor_principal_id
    authored = (
        person_origin(change.actor_name, principal, change.created_at, "response")
        if principal is not None
        else GuaranteeOrigin(kind="guarantee")
    )
    return specification_choices(version.spec, authored)
